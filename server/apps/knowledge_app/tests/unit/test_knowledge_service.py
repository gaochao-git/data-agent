from __future__ import annotations

import fcntl
import json

import pytest

from apps.knowledge_app.services import knowledge_service
from apps.knowledge_app.services.knowledge_service import (
    KnowledgeBaseService,
    KnowledgeBusyError,
    KnowledgeNotFoundError,
    KnowledgeService,
    KnowledgeStoreError,
    KnowledgeValidationError,
    build_knowledge_graph,
)


def _service(tmp_path, monkeypatch, name: str = "demo") -> tuple[KnowledgeService, dict]:
    monkeypatch.setenv("CHAT_DATA_HOME", str(tmp_path))
    base = KnowledgeBaseService().create_base(name=name)
    return KnowledgeService(base["id"]), base


def test_create_raw_from_file_rejects_unsupported_extension(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    with pytest.raises(KnowledgeValidationError, match="暂不支持该文件类型"):
        service.create_raw_from_file(filename="归档.zip", mime_type="application/zip", content=b"PK")
    assert service.get_state()["raw"] == []


def test_build_knowledge_graph_derives_citations_and_wikilinks() -> None:
    raw = [{"id": "raw-1", "title": "原始资料 A"}]
    wiki = [
        {
            "id": "wiki-1",
            "title": "概念一",
            "content": "关联 [[概念二]]",
            "status": "reviewed",
            "source_ids": ["raw-1"],
        },
        {"id": "wiki-2", "title": "概念二", "content": "", "status": "draft", "source_ids": []},
    ]
    graph = build_knowledge_graph(raw, wiki)
    assert {node["id"] for node in graph["nodes"]} == {"raw:raw-1", "wiki:wiki-1", "wiki:wiki-2"}
    assert {edge["label"] for edge in graph["edges"]} == {"引用", "关联"}


def test_build_knowledge_graph_includes_raw_directory() -> None:
    raw = [
        {"id": "root", "title": "root.sql", "source_path": "root.sql"},
        {"id": "nested", "title": "nested.sql", "source_path": "ER示例/子目录/nested.sql"},
        {"id": "windows", "title": "win.sql", "source_path": "资料\\Windows\\win.sql"},
    ]
    graph = build_knowledge_graph(raw, [])
    by_id = {node["id"]: node for node in graph["nodes"]}
    assert by_id["raw:root"]["directory"] == ""
    assert by_id["raw:nested"]["directory"] == "ER示例/子目录"
    assert by_id["raw:windows"]["directory"] == "资料/Windows"


def test_knowledge_base_creation_requires_name_and_supports_multiple(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_DATA_HOME", str(tmp_path))
    registry = KnowledgeBaseService()
    with pytest.raises(KnowledgeValidationError):
        registry.create_base(name="  ")
    first = registry.create_base(name="知识库 A")
    second = registry.create_base(name="知识库 B")
    assert {item["name"] for item in registry.list_bases()} == {"知识库 A", "知识库 B"}
    with pytest.raises(KnowledgeValidationError):
        registry.create_base(name="知识库 A")
    assert registry.get_base(first["id"])["name"] == "知识库 A"
    assert (knowledge_service.knowledge_base_dir(second["id"]) / "wiki").is_dir()


def test_knowledge_service_persists_markdown_wiki_in_knowledge_base_directory(tmp_path, monkeypatch) -> None:
    service, base = _service(tmp_path, monkeypatch)
    raw = service.create_raw_from_file(
        filename="资料A.md", mime_type="text/markdown", content=b"# \u539f\u6587", relative_path="资料A.md"
    )
    wiki = service.create_wiki(title="概念 A", content="参见 [[概念 B]]", source_ids=[raw["id"]], status="draft")
    wiki_path = knowledge_service.knowledge_base_dir(base["id"]) / "wiki" / f"{wiki['id']}.md"
    assert wiki_path.exists()
    text = wiki_path.read_text(encoding="utf-8")
    assert "title: 概念 A" in text
    assert text.split("---", 2)[2].strip() == "参见 [[概念 B]]"
    state = service.get_state()
    assert state["stats"]["raw_count"] == 1
    assert state["stats"]["draft_count"] == 1
    assert state["graph"]["edges"][0]["label"] == "引用"
    assert service.get_state()["wiki"][0]["content"] == "参见 [[概念 B]]"
    reviewed = service.review_wiki(wiki["id"])
    assert reviewed["status"] == "reviewed"
    assert service.get_state()["stats"]["reviewed_count"] == 1
    with pytest.raises(KnowledgeNotFoundError):
        service.update_wiki("missing", title="x", content=None, source_ids=None, status=None)


def test_knowledge_service_is_scoped_by_knowledge_base(tmp_path, monkeypatch) -> None:
    first, _ = _service(tmp_path, monkeypatch, "知识库 A")
    second, _ = _service(tmp_path, monkeypatch, "知识库 B")
    first.create_raw_from_file(filename="A.txt", mime_type="text/plain", content=b"A")
    assert second.get_state()["raw"] == []


def test_knowledge_service_stores_uploaded_raw_file_in_knowledge_base(tmp_path, monkeypatch) -> None:
    service, base = _service(tmp_path, monkeypatch)
    record = service.create_raw_from_file(
        filename="../规范.pdf", mime_type="application/pdf", content=b"%PDF", relative_path="docs/regulation/规范.pdf"
    )
    stored = knowledge_service.knowledge_base_dir(base["id"]) / "raw" / "files" / record["id"] / "规范.pdf"
    assert stored.read_bytes() == b"%PDF"
    assert record["source_path"] == "docs/regulation/规范.pdf"
    assert service.get_state()["raw"][0]["id"] == record["id"]


def test_generate_wiki_is_locked_per_knowledge_base(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_raw_from_file(filename="A.txt", mime_type="text/plain", content=b"text")
    handle = service._acquire_generation_lock()
    try:
        with pytest.raises(KnowledgeBusyError):
            service.generate_wiki()
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def test_wiki_group_is_inferred_from_community_marker(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_wiki(
        title="指标", content="**Community:** [Community 0](Community_0.md)\n正文", source_ids=[], status="draft"
    )
    assert service.get_state()["wiki"][0]["group"] == "Community 0"


def _write_generated_pages(service, pages: dict[str, str]) -> None:
    directory = service.root / "graphify-out" / "wiki"
    directory.mkdir(parents=True, exist_ok=True)
    for filename, text in pages.items():
        (directory / filename).write_text(text, encoding="utf-8")


def _generated_text(title: str, body: str) -> str:
    return f"# {title}\n\n> source.md\n\n**Community:** [Community 0](Community_0.md)\n\n{body}\n"


def test_incremental_generation_preserves_manual_and_reviewed_pages(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_raw_from_file(filename="source.md", mime_type="text/markdown", content=b"# source")
    monkeypatch.setattr(service, "_run_graphify", lambda args: None)
    _write_generated_pages(
        service,
        {
            "A.md": _generated_text("A", "A v1"),
            "B.md": _generated_text("B", "B v1"),
            "C.md": _generated_text("C", "C v1"),
            "E.md": _generated_text("E", "E v1"),
        },
    )
    first = service.generate_wiki()
    assert first["created"] == 4 and first["updated"] == 0
    state = service.get_state()
    by_title = {item["title"]: item for item in state["wiki"]}
    manual_id, reviewed_id = by_title["A"]["id"], by_title["B"]["id"]
    service.update_wiki(manual_id, title=None, content="人工修改 A", source_ids=None, status=None)
    service.review_wiki(reviewed_id)

    _write_generated_pages(
        service,
        {
            "A.md": _generated_text("A", "A v2"),
            "B.md": _generated_text("B", "B v2"),
            "C.md": _generated_text("C", "C v2"),
            "D.md": _generated_text("D", "D new"),
            "E.md": _generated_text("E", "E v1"),
        },
    )
    second = service.generate_wiki()
    assert {key: second[key] for key in ("created", "updated", "unchanged", "skipped")} == {
        "created": 1,
        "updated": 1,
        "unchanged": 1,
        "skipped": 2,
    }
    state = service.get_state()
    by_title = {item["title"]: item for item in state["wiki"]}
    assert by_title["A"]["content"] == "人工修改 A"
    assert by_title["A"]["manually_edited"] is True
    assert by_title["A"]["has_pending_update"] is True
    assert by_title["B"]["content"].endswith("B v1\n")
    assert by_title["B"]["status"] == "reviewed"
    assert by_title["B"]["has_pending_update"] is True
    assert by_title["C"]["content"].endswith("C v2\n")
    assert by_title["C"]["has_pending_update"] is False
    assert by_title["D"]["title"] == "D"
    assert state["stats"]["pending_update_count"] == 2

    applied = service.apply_generated_update(manual_id)
    assert applied["content"].endswith("A v2\n")
    assert applied["status"] == "draft"
    assert applied["manually_edited"] is False
    state = service.get_state()
    assert state["stats"]["pending_update_count"] == 1
    assert next(item for item in state["wiki"] if item["id"] == manual_id)["has_pending_update"] is False


def test_repeat_generation_without_source_change_is_all_unchanged(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_raw_from_file(filename="source.md", mime_type="text/markdown", content=b"# source")
    monkeypatch.setattr(service, "_run_graphify", lambda args: None)
    _write_generated_pages(service, {"Only.md": _generated_text("Only", "same")})
    service.generate_wiki()
    result = service.generate_wiki()
    assert {key: result[key] for key in ("created", "updated", "unchanged", "skipped")} == {
        "created": 0,
        "updated": 0,
        "unchanged": 1,
        "skipped": 0,
    }


def test_legacy_wiki_without_provenance_is_protected_before_next_merge(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_raw_from_file(filename="source.md", mime_type="text/markdown", content=b"# source")
    monkeypatch.setattr(service, "_run_graphify", lambda args: None)
    _write_generated_pages(service, {"Legacy.md": _generated_text("Legacy", "v1")})
    service.generate_wiki()
    wiki = service.get_state()["wiki"][0]
    for field in ("origin", "manually_edited", "generated_hash", "generated_file"):
        wiki.pop(field, None)
    wiki["content"] = "旧版本人工正文"
    service._write_wiki(wiki)

    calls: list[list[str]] = []

    def fake_run_graphify(args):
        if not calls:
            _write_generated_pages(service, {"Legacy.md": _generated_text("Legacy", "v2")})
        calls.append(args)

    monkeypatch.setattr(service, "_run_graphify", fake_run_graphify)
    result = service.generate_wiki()
    assert result["skipped"] == 1 and result["updated"] == 0
    state = service.get_state()["wiki"][0]
    assert state["content"] == "旧版本人工正文"
    assert state["manually_edited"] is True
    assert state["has_pending_update"] is True


def test_raw_file_is_resolved_inside_its_knowledge_base(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    record = service.create_raw_from_file(filename="预览.txt", mime_type="text/plain", content="应显示原文".encode())
    path, mime_type = service.raw_file(record["id"])
    assert path.read_text(encoding="utf-8") == "应显示原文"
    assert mime_type == "text/plain"
    with pytest.raises(KnowledgeNotFoundError):
        service.raw_file("missing")


def test_build_knowledge_graph_parses_markdown_links_and_dedupes() -> None:
    wiki = [
        {
            "id": "a",
            "title": "A",
            "generated_file": "A.md",
            "content": "[B](B.md) [首页](index.md) [[B]] ![B](B.png) [外链](https://example.com/B.md) [坏链](Missing.md)",
        },
        {"id": "b", "title": "B", "generated_file": "B.md", "content": "[[A]]"},
        {"id": "index", "title": "首页", "generated_file": "index.md", "content": ""},
    ]
    graph = build_knowledge_graph([], wiki)
    links = [(edge["source"], edge["target"], edge["label"]) for edge in graph["edges"] if edge["label"] == "关联"]
    assert sorted(links) == [
        ("wiki:a", "wiki:b", "关联"),
        ("wiki:a", "wiki:index", "关联"),
        ("wiki:b", "wiki:a", "关联"),
    ]


def test_knowledge_base_rename_and_delete(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_DATA_HOME", str(tmp_path))
    registry = KnowledgeBaseService()
    base = registry.create_base(name="知识库 A")
    registry.rename_base(base["id"], "知识库 B")
    assert registry.get_base(base["id"])["name"] == "知识库 B"
    other = registry.create_base(name="知识库 C")
    with pytest.raises(KnowledgeValidationError):
        registry.rename_base(base["id"], "知识库 C")
    registry.delete_base(other["id"])
    with pytest.raises(KnowledgeNotFoundError):
        registry.get_base(other["id"])
    assert not knowledge_service.knowledge_base_dir(other["id"]).exists()


def test_raw_file_and_directory_rename_delete(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    first = service.create_raw_from_file(
        filename="a.txt", mime_type="text/plain", content=b"a", relative_path="docs/sub/a.txt"
    )
    second = service.create_raw_from_file(
        filename="b.txt", mime_type="text/plain", content=b"b", relative_path="docs/sub/b.txt"
    )
    other = service.create_raw_from_file(
        filename="c.txt", mime_type="text/plain", content=b"c", relative_path="docs/other/c.txt"
    )
    service.rename_raw(first["id"], "renamed.txt")
    state = service.get_state()
    assert next(item for item in state["raw"] if item["id"] == first["id"])["source_path"] == "docs/sub/renamed.txt"
    service.rename_raw_directory("docs/sub", "new")
    state = service.get_state()
    paths = {item["id"]: item["source_path"] for item in state["raw"]}
    assert paths[first["id"]] == "docs/new/renamed.txt"
    assert paths[second["id"]] == "docs/new/b.txt"
    assert paths[other["id"]] == "docs/other/c.txt"
    service.delete_raw_directory("docs/new")
    assert [item["id"] for item in service.get_state()["raw"]] == [other["id"]]
    assert not (service.root / "raw" / "files" / first["id"]).exists()
    service.delete_raw(other["id"])
    assert service.get_state()["raw"] == []


def test_raw_directories_support_empty_folders_and_move(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_raw_directory("法规")
    service.create_raw_directory("法规/原文")
    with pytest.raises(KnowledgeValidationError, match="上级原始资料目录不存在"):
        service.create_raw_directory("缺失父级/子级")
    service.create_raw_directory("空目录")
    service.rename_raw_directory("空目录", "空目录改")
    assert "空目录改" in service.get_state()["raw_directories"]
    service.delete_raw_directory("空目录改")

    raw = service.create_raw_from_file(
        filename="规范.txt", mime_type="text/plain", content=b"rule", relative_path="法规/规范.txt"
    )
    service.move_raw(raw["id"], "法规/原文")
    assert (
        next(item for item in service.get_state()["raw"] if item["id"] == raw["id"])["source_path"]
        == "法规/原文/规范.txt"
    )
    service.move_raw_directory("法规/原文", "")
    assert (
        next(item for item in service.get_state()["raw"] if item["id"] == raw["id"])["source_path"] == "原文/规范.txt"
    )
    service.move_raw_directory("原文", "法规")
    assert (
        next(item for item in service.get_state()["raw"] if item["id"] == raw["id"])["source_path"]
        == "法规/原文/规范.txt"
    )
    service.create_raw_directory("法规/原文/子")
    with pytest.raises(KnowledgeValidationError, match="自身或自身子目录"):
        service.move_raw_directory("法规/原文", "法规/原文/子")
    with pytest.raises(KnowledgeValidationError, match="目标原始资料目录不存在"):
        service.move_raw(raw["id"], "缺失目录")
    service.delete_raw_directory("法规/原文")
    state = service.get_state()
    assert state["raw"] == []
    assert "法规/原文" not in state["raw_directories"] and "法规/原文/子" not in state["raw_directories"]
    assert "法规" in state["raw_directories"]


def test_wiki_delete_and_group_management(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    first = service.create_wiki(title="甲", content="甲", source_ids=[], status="draft")
    first["group"] = "主题簇 A"
    service._write_wiki(first)
    second = service.create_wiki(title="乙", content="乙", source_ids=[], status="draft")
    service.rename_wiki_group("主题簇 A", "主题簇 B")
    state = service.get_state()
    assert next(item for item in state["wiki"] if item["id"] == first["id"])["group"] == "主题簇 B"
    service.delete_wiki(second["id"])
    assert [item["id"] for item in service.get_state()["wiki"]] == [first["id"]]
    service.delete_wiki_group("主题簇 B")
    assert service.get_state()["wiki"] == []
    with pytest.raises(KnowledgeNotFoundError):
        service.delete_wiki("missing")


def test_wiki_directories_are_persisted_and_group_aware(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_wiki_directory("业务规则")
    assert service.get_state()["wiki_directories"] == ["业务规则"]
    with pytest.raises(KnowledgeValidationError):
        service.create_wiki_directory("业务规则")
    wiki = service.create_wiki(title="规则一", content="内容", source_ids=[], status="draft", group="业务规则")
    assert wiki["group"] == "业务规则"
    assert service.get_state()["wiki_directories"] == ["业务规则"]
    service.rename_wiki_group("业务规则", "规则库")
    assert service.get_state()["wiki_directories"] == ["规则库"]
    assert service.get_state()["wiki"][0]["group"] == "规则库"
    service.delete_wiki(wiki["id"])
    assert service.get_state()["wiki_directories"] == ["规则库"]
    service.delete_wiki_group("规则库")
    assert service.get_state()["wiki_directories"] == []


def test_wiki_directories_support_nested_scenario_paths(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_wiki_directory("安全场景")
    with pytest.raises(KnowledgeValidationError, match="上级 Wiki 目录不存在"):
        service.create_wiki_directory("不存在的父目录/子目录")
    service.create_wiki_directory("安全场景/权限")
    service.create_wiki_directory("安全场景/权限/审计")
    with pytest.raises(KnowledgeValidationError, match="保留名称"):
        service.create_wiki_directory("安全场景/权限/未分组")

    parent_wiki = service.create_wiki(
        title="权限说明", content="父目录", source_ids=[], status="draft", group="安全场景/权限"
    )
    child_wiki = service.create_wiki(
        title="审计说明", content="子目录", source_ids=[], status="draft", group="安全场景/权限/审计"
    )
    other_wiki = service.create_wiki(title="其他", content="其他", source_ids=[], status="draft", group="安全场景/其他")
    assert "安全场景/权限/审计" in service.get_state()["wiki_directories"]

    service.rename_wiki_group("安全场景/权限", "授权")
    state = service.get_state()
    groups = {item["id"]: item["group"] for item in state["wiki"]}
    assert groups[parent_wiki["id"]] == "安全场景/授权"
    assert groups[child_wiki["id"]] == "安全场景/授权/审计"
    assert groups[other_wiki["id"]] == "安全场景/其他"
    assert "安全场景/授权" in state["wiki_directories"] and "安全场景/授权/审计" in state["wiki_directories"]
    assert "安全场景/权限" not in state["wiki_directories"]

    with pytest.raises(KnowledgeValidationError, match="同名 Wiki 目录已存在"):
        service.rename_wiki_group("安全场景/授权", "其他")
    service.delete_wiki_group("安全场景/授权")
    state = service.get_state()
    assert [item["id"] for item in state["wiki"]] == [other_wiki["id"]]
    assert "安全场景/授权" not in state["wiki_directories"]
    assert "安全场景" in state["wiki_directories"] and "安全场景/其他" in state["wiki_directories"]


def test_move_wiki_and_wiki_group_updates_nested_paths(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_wiki_directory("安全场景")
    service.create_wiki_directory("安全场景/权限")
    service.create_wiki_directory("安全场景/权限/审计")
    service.create_wiki_directory("其他场景")
    wiki = service.create_wiki(title="规则", content="内容", source_ids=[], status="draft", group="安全场景/权限")
    child = service.create_wiki(
        title="审计规则", content="内容", source_ids=[], status="draft", group="安全场景/权限/审计"
    )

    moved = service.move_wiki(wiki["id"], "其他场景")
    assert moved["group"] == "其他场景"
    with pytest.raises(KnowledgeValidationError, match="目标 Wiki 文件夹不存在"):
        service.move_wiki(wiki["id"], "不存在/目录")
    service.move_wiki(wiki["id"], "未分组")
    assert next(item for item in service.get_state()["wiki"] if item["id"] == wiki["id"])["group"] == ""

    service.move_wiki_group("安全场景/权限", "其他场景")
    groups = {item["id"]: item["group"] for item in service.get_state()["wiki"]}
    assert groups[child["id"]] == "其他场景/权限/审计"
    assert "安全场景/权限" not in service.get_state()["wiki_directories"]
    assert "其他场景/权限" in service.get_state()["wiki_directories"]

    with pytest.raises(KnowledgeValidationError, match="自身或自身子目录"):
        service.move_wiki_group("其他场景/权限", "其他场景/权限/审计")
    service.create_wiki_directory("其他场景/权限/同名")
    service.create_wiki_directory("其他场景/权限/审计/同名")
    with pytest.raises(KnowledgeValidationError, match="同名 Wiki 文件夹"):
        service.move_wiki_group("其他场景/权限/审计/同名", "其他场景/权限")

    service.move_wiki_group("其他场景/权限", "")
    state = service.get_state()
    assert next(item for item in state["wiki"] if item["id"] == child["id"])["group"] == "权限/审计"
    assert "权限" in state["wiki_directories"]


def test_manual_wiki_keeps_generated_community_group(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    wiki = service.create_wiki(title="主题内新词条", content="正文", source_ids=[], status="draft", group="Community 1")
    assert wiki["group"] == "Community 1"
    state = service.get_state()
    assert next(item for item in state["wiki"] if item["id"] == wiki["id"])["group"] == "Community 1"


def test_creator_name_is_kept_for_raw_and_wiki(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    raw = service.create_raw_from_file(
        filename="来源.md", mime_type="text/markdown", content=b"source", relative_path="来源.md", created_by="张三"
    )
    wiki = service.create_wiki(title="手册", content="内容", source_ids=[raw["id"]], status="draft", created_by="张三")
    state = service.get_state()
    assert next(item for item in state["raw"] if item["id"] == raw["id"])["created_by"] == "张三"
    assert next(item for item in state["wiki"] if item["id"] == wiki["id"])["created_by"] == "张三"


def test_generate_wiki_reports_stage_progress(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    service.create_raw_from_file(filename="source.md", mime_type="text/markdown", content=b"# source")
    seen: list[tuple[str, str]] = []

    def fake_run_graphify(args):
        seen.append((args[0], service.generation_progress()["stage"]))
        if args[0] == "extract":
            _write_generated_pages(service, {"A.md": _generated_text("A", "body")})

    monkeypatch.setattr(service, "_run_graphify", fake_run_graphify)
    assert service.generation_progress()["status"] == "idle"
    service.generate_wiki()
    assert "抽取" in seen[0][1]
    assert "生成 Wiki" in seen[1][1]
    progress = service.generation_progress()
    assert progress["status"] == "completed"
    assert "正在抽取知识" in progress["logs"]

    def fail_run_graphify(args):
        raise KnowledgeStoreError("boom")

    monkeypatch.setattr(service, "_run_graphify", fail_run_graphify)
    with pytest.raises(KnowledgeStoreError):
        service.generate_wiki()
    assert service.generation_progress()["status"] == "failed"


def test_concept_graph_payload_cleans_links_degrees_and_truncates(monkeypatch) -> None:
    payload = knowledge_service._concept_graph_payload(
        {
            "nodes": [
                {
                    "id": "n1",
                    "label": "概念 A",
                    "file_type": "document",
                    "community_name": "主题一",
                    "source_file": "a.md",
                },
                {
                    "id": "n2",
                    "label": "概念 B",
                    "file_type": "concept",
                    "community_name": "主题一",
                    "source_file": "b.md",
                },
                {"id": "n3", "label": "孤立", "file_type": "image"},
            ],
            "links": [
                {"source": "n1", "target": "n2", "relation": "cites", "confidence": "EXTRACTED", "confidence_score": 1},
                {"source": "n1", "target": "missing", "relation": "references", "confidence": "INFERRED"},
                {
                    "source": "n2",
                    "target": "n1",
                    "relation": "semantically_similar_to",
                    "confidence": "AMBIGUOUS",
                    "confidence_score": 0.4,
                },
            ],
        }
    )
    assert payload["available"] is True
    assert payload["stats"]["node_count"] == 3 and payload["stats"]["edge_count"] == 2
    assert {node["id"]: node["degree"] for node in payload["nodes"]} == {"n1": 2, "n2": 2, "n3": 0}
    assert payload["edges"][0]["confidence"] == "EXTRACTED"

    monkeypatch.setattr(knowledge_service, "CONCEPT_GRAPH_NODE_LIMIT", 2)
    truncated = knowledge_service._concept_graph_payload(
        {
            "nodes": [{"id": "n1", "label": "概念 A"}, {"id": "n2", "label": "概念 B"}, {"id": "n3", "label": "孤立"}],
            "links": [{"source": "n1", "target": "n2", "relation": "cites"}],
        }
    )
    assert truncated["stats"]["truncated"] is True
    assert truncated["stats"]["total_node_count"] == 3 and truncated["stats"]["node_count"] == 2
    assert {node["id"] for node in truncated["nodes"]} == {"n1", "n2"}


def test_graphify_concept_graph_is_unavailable_before_generation_and_available_after(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    assert service.graphify_concept_graph()["available"] is False
    graph_dir = service.root / "graphify-out"
    graph_dir.mkdir(parents=True, exist_ok=True)
    (graph_dir / "graph.json").write_text(
        json.dumps({"nodes": [{"id": "n1", "label": "概念 A"}], "links": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    payload = service.graphify_concept_graph()
    assert payload["available"] is True and payload["nodes"][0]["label"] == "概念 A"


def test_run_graphify_streams_stdout_and_stderr_to_generation_log(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    script = tmp_path / "fake-graphify"
    script.write_text("#!/bin/sh\necho 'stdout line'\necho 'stderr line' >&2\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("GRAPHIFY_CLI", str(script))
    service._reset_generation_log()
    service._run_graphify(["extract"])
    logs = service.generation_progress()["logs"]
    assert "stdout line" in logs
    assert "stderr line" in logs


@pytest.mark.asyncio
async def test_compile_raw_to_llm_wiki_creates_drafts_and_validates_quotes(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from apps.knowledge_app.services import knowledge_wiki_compiler

    service, _ = _service(tmp_path, monkeypatch)
    raw = service.create_raw_from_file(
        filename="资料.txt",
        mime_type="text/plain",
        content="高超负责数据库内核赋能工作。跨团队攻关小组由高超负责。".encode(),
    )
    plan = {
        "document": {
            "summary": "一份摘要",
            "content": "## 概述\n\n高超负责数据库内核赋能工作。",
            "evidence": ["高超负责数据库内核赋能工作", "这是一个资料里不存在的引用句子"],
            "warnings": ["资料未提及时间"],
        },
    }
    captured: dict = {}

    class FakeLLM:
        async def ainvoke(self, messages):
            captured["messages"] = messages
            return SimpleNamespace(content=json.dumps(plan, ensure_ascii=False))

    monkeypatch.setattr(knowledge_wiki_compiler.model_runtime, "get_model_config", lambda: {"vlm": True})
    monkeypatch.setattr(knowledge_wiki_compiler.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    result = await service.compile_wiki_from_raw(raw["id"], created_by="测试用户")

    wiki = service.get_state()["wiki"]
    assert result["created"] == 1
    assert {item["title"] for item in wiki} == {"资料"}
    assert all(item["origin"] == "llm_wiki" and item["status"] == "draft" for item in wiki)
    assert all(item["source_ids"] == [raw["id"]] for item in wiki)
    assert all(item.get("summary") for item in wiki)
    assert wiki[0].get("wiki_type") == "document"
    assert wiki[0].get("group") == "知识文档"
    assert "## 来源证据" in wiki[0]["content"]
    assert "高超负责数据库内核赋能工作" in wiki[0]["content"]
    assert "这是一个资料里不存在的引用句子" not in wiki[0]["content"]
    assert captured["messages"][0].type == "system"
    assert "资料未提及时间" in result["warnings"]

    index_text = (service.root / "wiki" / "index.md").read_text(encoding="utf-8")
    log_text = (service.root / "wiki" / "log.md").read_text(encoding="utf-8")
    assert "资料" in index_text
    assert "compile | 资料.txt" in log_text
    assert len(wiki) == 1  # 一份 raw 只产出一篇主文档；index.md / log.md 不进 Wiki 列表


@pytest.mark.asyncio
async def test_extract_scenario_wiki_creates_drafts_in_target_directory(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from apps.knowledge_app.services import knowledge_scenario_extractor

    service, _ = _service(tmp_path, monkeypatch)
    service.create_wiki_directory("安全场景")
    raw = service.create_raw_from_file(
        filename="安全规范.txt",
        mime_type="text/plain",
        content="数据库权限按最小权限原则审批。敏感操作必须双人复核。".encode(),
    )
    irrelevant = service.create_raw_from_file(
        filename="无关资料.txt", mime_type="text/plain", content="这是一份无关的天气记录。".encode()
    )
    payloads = [
        {"source_ids": [raw["id"], "raw-not-exist"]},
        {
            "pages": [
                {
                    "title": "权限治理要点",
                    "summary": "权限审批与复核",
                    "content": "## 审批要求\n\n按最小权限原则审批。",
                    "source_ids": [raw["id"]],
                    "evidence": ["敏感操作必须双人复核。", "这是一句并不存在的引用"],
                    "warnings": ["资料未提频次"],
                }
            ],
            "warnings": ["整体提示"],
        },
    ]
    captured: list = []

    class FakeLLM:
        async def ainvoke(self, messages):
            captured.append(messages)
            return SimpleNamespace(content=json.dumps(payloads.pop(0), ensure_ascii=False))

    monkeypatch.setattr(knowledge_scenario_extractor.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    result = await service.extract_wiki_directory("安全场景", "抽取权限审批与复核相关材料", created_by="测试用户")

    assert result["created"] == 1
    assert result["selected_source_ids"] == [raw["id"]]
    assert len(captured) == 2
    assert "抽取权限审批与复核相关材料" in str(captured[0][1].content)
    assert irrelevant["id"] not in result["selected_source_ids"]
    wiki = next(item for item in service.get_state()["wiki"] if item["id"] == result["pages"][0]["id"])
    assert wiki["group"] == "安全场景"
    assert wiki["origin"] == "llm_wiki" and wiki["status"] == "draft"
    assert wiki["source_ids"] == [raw["id"]]
    assert "敏感操作必须双人复核。" in wiki["content"]
    assert "这一句并不存在的引用" not in wiki["content"]
    assert any("资料未提频次" in warning for warning in result["warnings"]) and "整体提示" in result["warnings"]
    assert "安全场景" in service.get_state()["wiki_directories"] and "安全场景" in wiki["group"]


@pytest.mark.asyncio
async def test_extract_scenario_wiki_validates_directory_and_selection(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from apps.knowledge_app.services import knowledge_scenario_extractor
    from apps.knowledge_app.services.knowledge_wiki_compiler import WikiCompileError

    service, _ = _service(tmp_path, monkeypatch)
    raw = service.create_raw_from_file(filename="资料.txt", mime_type="text/plain", content="一些内容".encode())
    with pytest.raises(WikiCompileError, match="场景目录不存在"):
        await service.extract_wiki_directory("不存在", "抽取资料")

    service.create_wiki_directory("场景")

    class FakeLLM:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps({"source_ids": []}, ensure_ascii=False))

    monkeypatch.setattr(knowledge_scenario_extractor.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    with pytest.raises(WikiCompileError, match="没有找到与提示词相关"):
        await service.extract_wiki_directory("场景", "找不存在主题")
    assert raw["id"]


def test_parse_compiler_json_closes_missing_outer_brace() -> None:
    from apps.knowledge_app.services.knowledge_wiki_compiler import _parse_compiler_json

    parsed = _parse_compiler_json(
        '{"document":{"summary":"摘要","content":"正文","evidence":[],"warnings":["资料未提及时间"]}'
    )
    assert parsed["document"]["warnings"] == ["资料未提及时间"]


@pytest.mark.asyncio
async def test_compile_raw_to_llm_wiki_disambiguates_duplicate_file_stem(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from apps.knowledge_app.services import knowledge_wiki_compiler

    service, _ = _service(tmp_path, monkeypatch)
    service.create_llm_wiki(
        title="材料",
        content="已有正文",
        summary="已有摘要",
        source_ids=[],
        group="知识文档",
        wiki_type="document",
    )
    raw = service.create_raw_from_file(
        filename="材料.txt",
        mime_type="text/plain",
        content="原资料正文".encode(),
        relative_path="gaochao/晋升/材料.txt",
    )
    plan = {"document": {"summary": "摘要", "content": "## 概述\n\n正文", "evidence": [], "warnings": []}}

    class FakeLLM:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps(plan, ensure_ascii=False))

    monkeypatch.setattr(knowledge_wiki_compiler.model_runtime, "get_model_config", lambda: {"vlm": True})
    monkeypatch.setattr(knowledge_wiki_compiler.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    result = await service.compile_wiki_from_raw(raw["id"], created_by="测试用户")

    titles = [item["title"] for item in service.get_state()["wiki"]]
    assert "材料" in titles
    assert "材料（晋升）" in titles
    assert result["created"] == 1


def test_source_prompt_preserves_long_source_details() -> None:
    from apps.knowledge_app.services import knowledge_wiki_compiler

    evidence = knowledge_wiki_compiler.SourceEvidence(text="第一条 法规正文。" * 500, kind="document")
    prompt = knowledge_wiki_compiler._source_prompt({"title": "法规.pdf"}, evidence, [])
    assert "1200 字以内" not in prompt
    assert "不要压缩成摘要" in prompt
    assert "12000 字" in prompt


@pytest.mark.asyncio
async def test_extract_source_evidence_handles_image_and_rejects_video(tmp_path) -> None:
    from PIL import Image

    from apps.knowledge_app.services import knowledge_wiki_compiler

    image_path = tmp_path / "照片.png"
    Image.new("RGB", (20, 20), "white").save(image_path)
    evidence = await knowledge_wiki_compiler.extract_source_evidence(image_path)
    assert evidence.kind == "image"
    assert evidence.image_data_url.startswith("data:image/jpeg;base64,")
    assert evidence.can_verify_quotes is False

    video_path = tmp_path / "视频.mp4"
    video_path.write_bytes(b"not a real video")
    with pytest.raises(knowledge_wiki_compiler.WikiCompileError, match="第一版暂不支持视频"):
        await knowledge_wiki_compiler.extract_source_evidence(video_path)


def test_parse_compiler_json_repairs_unescaped_quotes_inside_markdown() -> None:
    from apps.knowledge_app.services import knowledge_wiki_compiler

    text = '{"content": "将执行"审核执行一致"链路闭环", "title": "测试"}'
    parsed = knowledge_wiki_compiler._parse_compiler_json(text)
    assert parsed["content"] == '将执行"审核执行一致"链路闭环'


def test_extract_flows_from_response_only_accepts_evidence_backed_relations() -> None:
    from apps.knowledge_app.services.knowledge_flow_relations import extract_flows_from_response

    wiki = [
        {"id": "wiki-a", "title": "申请", "summary": "", "content": "申请提交后进入审批环节。"},
        {"id": "wiki-b", "title": "审批", "summary": "", "content": "审批通过后执行。"},
    ]
    edges, skipped = extract_flows_from_response(
        {
            "relations": [
                {"source": "申请", "target": "审批", "relation": "next", "evidence": "申请提交后进入审批环节"},
                {"source": "申请", "target": "不存在的标题", "relation": "next", "evidence": "申请提交后进入审批环节"},
                {"source": "申请", "target": "审批", "relation": "next", "evidence": "这句不在原文里"},
                {"source": "申请", "target": "审批", "relation": "unknown", "evidence": "申请提交后进入审批环节"},
            ],
        },
        wiki,
    )
    assert len(edges) == 1
    assert edges[0]["relation"] == "next" and edges[0]["label"] == "下一步"
    assert edges[0]["source"] == "wiki:wiki-a" and edges[0]["target"] == "wiki:wiki-b"
    assert skipped == 3


@pytest.mark.asyncio
async def test_extract_flow_relations_persists_into_state_graph(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from apps.knowledge_app.services import knowledge_flow_relations

    service, _ = _service(tmp_path, monkeypatch)
    first = service.create_wiki(title="申请", content="申请提交后进入审批环节。", source_ids=[], status="draft")
    second = service.create_wiki(title="审批", content="审批通过后执行。", source_ids=[], status="draft")
    plan = {
        "relations": [
            {
                "source": "申请",
                "target": "审批",
                "relation": "next",
                "evidence": "申请提交后进入审批环节",
            }
        ],
    }

    class FakeLLM:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps(plan, ensure_ascii=False))

    monkeypatch.setattr(knowledge_flow_relations.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    result = await service.extract_flow_relations()
    assert result["created"] == 1
    flow_edges = [edge for edge in service.get_state()["graph"]["edges"] if edge.get("origin") == "llm"]
    assert len(flow_edges) == 1
    assert flow_edges[0]["relation"] == "next"
    assert flow_edges[0]["source"] == f"wiki:{first['id']}"
    assert flow_edges[0]["target"] == f"wiki:{second['id']}"
    assert "申请提交后进入审批环节" in flow_edges[0]["evidence"]
    saved = json.loads((service.root / "wiki" / "graph-relations.json").read_text(encoding="utf-8"))
    assert len(saved) == 1


def test_flow_candidates_include_wiki_section_steps_and_graph_creates_step_nodes() -> None:
    from apps.knowledge_app.services.knowledge_flow_relations import extract_flows_from_response

    wiki = [
        {
            "id": "wiki-a",
            "title": "智能底座",
            "summary": "",
            "content": "## 建设历程\n### 探索阶段\n先探索。\n### 底座搭建\n从探索阶段进入底座搭建。",
        },
    ]
    edges, skipped = extract_flows_from_response(
        {
            "relations": [
                {
                    "source": "探索阶段",
                    "target": "底座搭建",
                    "relation": "next",
                    "evidence": "从探索阶段进入底座搭建",
                }
            ],
        },
        wiki,
    )
    assert skipped == 0
    assert edges[0]["source"].startswith("step:wiki-a:")
    assert edges[0]["target"].startswith("step:wiki-a:")
    graph = build_knowledge_graph([], wiki, edges)
    step_nodes = [node for node in graph["nodes"] if node["type"] == "step"]
    assert len(step_nodes) == 2
    assert all(node["wiki_id"] == "wiki-a" and node["wiki_type"] == "flow_step" for node in step_nodes)
    assert any(edge["relation"] == "next" for edge in graph["edges"])


def test_wiki_view_type_persists_in_frontmatter_and_update(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    wiki = service.create_wiki(
        title="流程页", content="## 步骤\n### 开始\n### 结束", source_ids=[], status="draft", view_type="mindmap"
    )
    assert wiki["view_type"] == "mindmap"
    assert service.get_state()["wiki"][0]["view_type"] == "mindmap"
    raw_text = next((service.root / "wiki").glob(f"{wiki['id']}.md")).read_text(encoding="utf-8")
    assert "view_type: mindmap" in raw_text
    updated = service.update_wiki(
        wiki["id"], title=None, content=None, source_ids=None, status=None, view_type="knowledge"
    )
    assert updated["view_type"] == "knowledge"
    for invalid in ("flow", "bad"):
        with pytest.raises(KnowledgeValidationError):
            service.update_wiki(wiki["id"], title=None, content=None, source_ids=None, status=None, view_type=invalid)


@pytest.mark.asyncio
async def test_generate_multiple_wiki_views_stores_independent_records(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from apps.knowledge_app.services import knowledge_views

    service, _ = _service(tmp_path, monkeypatch)
    wiki = service.create_wiki(
        title="审批流程", content="申请提交后进入审批环节。审批通过后执行。", source_ids=[], status="draft"
    )
    responses = [
        {
            "kind": "knowledge",
            "title": "申请知识关系",
            "summary": "申请到审批",
            "nodes": [{"id": "n1", "label": "申请"}, {"id": "n2", "label": "审批"}],
            "edges": [
                {
                    "source": "n1",
                    "target": "n2",
                    "relation": "related_to",
                    "label": "关联",
                    "evidence": "申请提交后进入审批环节",
                }
            ],
        },
        {
            "kind": "mindmap",
            "title": "审批层级",
            "summary": "层级",
            "nodes": [{"id": "root", "label": "审批"}, {"id": "child", "label": "审批环节"}],
            "edges": [{"source": "root", "target": "child", "relation": "parent_of"}],
        },
    ]

    class FakeLLM:
        async def ainvoke(self, messages):
            assert messages[0].type == "system" and messages[-1].type == "human"
            return SimpleNamespace(content=json.dumps(responses.pop(0), ensure_ascii=False))

    monkeypatch.setattr(knowledge_views.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    first = await service.generate_view(wiki["id"], "根据这篇文章生成知识图谱", kind="knowledge")
    second = await service.generate_view(wiki["id"], "再生成一个脑图", kind="mindmap")

    assert first["id"] != second["id"]
    assert first["origin"] == "llm" and first["status"] == "draft"
    assert first["data"]["edges"][0]["label"] == "关联"
    assert second["data"]["edges"][0]["relation"] == "parent_of"
    views = service.get_state()["views"]
    assert {view["id"] for view in views} == {first["id"], second["id"]}
    assert len(list((service.root / "views").glob("*.json"))) == 2

    service.delete_wiki(wiki["id"])
    assert service.get_state()["views"] == []


@pytest.mark.asyncio
async def test_generate_view_rejects_invalid_flow_relation(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from apps.knowledge_app.services import knowledge_views

    service, _ = _service(tmp_path, monkeypatch)
    wiki = service.create_wiki(title="甲", content="甲到乙。", source_ids=[], status="draft")
    payload = {
        "kind": "flow",
        "nodes": [{"id": "a", "label": "甲"}, {"id": "b", "label": "乙"}],
        "edges": [{"source": "a", "target": "b", "relation": "links"}],
    }

    class FakeLLM:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))

    monkeypatch.setattr(knowledge_views.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    with pytest.raises(KnowledgeValidationError):
        await service.generate_view(wiki["id"], "画流程图", kind="flow")


def test_html_view_rejects_unsafe_tags_and_external_resources() -> None:
    from apps.knowledge_app.services.knowledge_views import KnowledgeViewError, normalize_view_payload

    wiki = {"title": "法规", "summary": "", "content": "支付业务准入条件。"}
    valid = normalize_view_payload(
        {
            "kind": "html",
            "title": "准入清单",
            "summary": "条件表",
            "html": "<section><h2>准入</h2><table><tr><td>注册资本</td></tr></table></section>",
        },
        wiki=wiki,
        instruction="生成 HTML 视图",
        requested_kind="html",
    )
    assert valid["kind"] == "html"
    assert valid["data"]["nodes"] == [] and valid["data"]["edges"] == []
    assert "<table>" in valid["data"]["html"]

    unsafe = [
        "<script>alert(1)</script>",
        '<div onclick="alert(1)">x</div>',
        '<iframe src="https://example.com"></iframe>',
        '<img src="https://example.com/x.png">',
    ]
    for html in unsafe:
        with pytest.raises(KnowledgeViewError):
            normalize_view_payload(
                {"kind": "html", "title": "x", "html": html},
                wiki=wiki,
                instruction="生成 HTML 视图",
                requested_kind="html",
            )


@pytest.mark.asyncio
async def test_generate_html_view_returns_html_data(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from apps.knowledge_app.services import knowledge_views

    service, _ = _service(tmp_path, monkeypatch)
    wiki = service.create_wiki(
        title="支付准入", content="支付机构需要满足注册资本条件。", source_ids=[], status="draft"
    )
    payload = {
        "kind": "html",
        "title": "支付准入清单",
        "summary": "条件表",
        "html": "<section><h2>支付准入</h2><table><tr><td>注册资本</td><td>1亿元</td></tr></table></section>",
    }

    class FakeLLM:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))

    monkeypatch.setattr(knowledge_views.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    view = await service.generate_view(wiki["id"], "根据正文生成 HTML 视图", kind="html")

    assert view["kind"] == "html"
    assert view["data"]["nodes"] == []
    assert "支付准入" in view["data"]["html"]
    assert service.get_state()["views"][0]["kind"] == "html"


def test_view_prompt_is_scoped_to_current_wiki() -> None:
    from apps.knowledge_app.services.knowledge_views import _view_prompt

    prompt = _view_prompt(
        {"title": "当前唯一文档", "summary": "摘要", "content": "当前文档独有正文 BLOCK-ONLY-HERE"},
        "生成本页知识图谱",
        None,
    )
    assert "只允许使用下面这一篇 Wiki" in prompt
    html_prompt = _view_prompt(
        {"title": "当前唯一文档", "summary": "摘要", "content": "当前文档独有正文"},
        "把正文生成 HTML 视图",
        "html",
    )
    assert '"kind": "mindmap|knowledge|er|html|architecture|workflow"' in html_prompt
    assert "如果 kind=architecture" in html_prompt
    assert "如果 kind=workflow" in html_prompt
    assert "如果 kind=html" in html_prompt
    assert "禁止引用其他文档" in prompt
    assert "当前文档独有正文 BLOCK-ONLY-HERE" in prompt


@pytest.mark.asyncio
async def test_raw_office_preview_uses_existing_officecli_renderer(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    raw = service.create_raw_from_file(
        filename="述职报告.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        content=b"PK fake office bytes",
        relative_path="述职报告.docx",
    )
    seen_path = ""
    seen_max_bytes = 0

    async def fake_render(path, *, max_bytes):
        nonlocal seen_path, seen_max_bytes
        seen_path, seen_max_bytes = str(path), max_bytes
        return {"available": True, "renderer": "officecli-html", "html": "<html><body>述职内容</body></html>"}

    monkeypatch.setattr(knowledge_service, "render_office_preview", fake_render)
    result = await service.raw_office_preview(raw["id"])

    assert result["available"] is True and "述职内容" in result["html"]
    assert seen_path.endswith("述职报告.docx")
    assert seen_max_bytes > 0


@pytest.mark.asyncio
async def test_raw_office_preview_rejects_non_office_file(tmp_path, monkeypatch) -> None:
    service, _ = _service(tmp_path, monkeypatch)
    raw = service.create_raw_from_file(filename="说明.txt", mime_type="text/plain", content=b"hello")
    with pytest.raises(KnowledgeValidationError):
        await service.raw_office_preview(raw["id"])


def test_er_view_keeps_table_columns_foreign_keys_and_many_tables() -> None:
    from apps.knowledge_app.services.knowledge_views import build_view_record

    wiki = {"id": "wiki-er", "title": "订单库", "summary": "", "content": "orders.user_id REFERENCES users.id"}
    payload = {
        "kind": "er",
        "title": "订单库 ER 图",
        "nodes": [
            {
                "id": "orders",
                "label": "orders",
                "summary": "订单表",
                "columns": [
                    {"name": "id", "type": "bigint", "primary_key": True, "nullable": False},
                    {"name": "user_id", "type": "bigint", "nullable": False, "comment": "下单用户"},
                ],
            },
            {
                "id": "users",
                "label": "users",
                "columns": [{"name": "id", "type": "bigint", "primary_key": True}],
            },
        ],
        "edges": [
            {
                "source": "orders",
                "target": "users",
                "relation": "many_to_one",
                "label": "下单用户",
                "source_columns": ["user_id"],
                "target_columns": ["id"],
            }
        ],
    }
    record = build_view_record(wiki, payload, instruction="根据表结构生成 ER 图")
    assert record["kind"] == "er"
    orders = next(node for node in record["data"]["nodes"] if node["id"] == "orders")
    assert orders["columns"][0] == {"name": "id", "type": "bigint", "primary_key": True, "nullable": False}
    assert record["data"]["edges"][0]["source_columns"] == ["user_id"]
    assert record["data"]["edges"][0]["target_columns"] == ["id"]

    no_edges = build_view_record(wiki, {"kind": "er", "nodes": payload["nodes"], "edges": []}, instruction="ER 图")
    assert no_edges["data"]["edges"] == []

    many = {"kind": "er", "nodes": [{"id": f"t{i}", "label": f"table_{i}"} for i in range(70)], "edges": []}
    many_record = build_view_record(wiki, many, instruction="ER 图")
    assert len(many_record["data"]["nodes"]) == 70
