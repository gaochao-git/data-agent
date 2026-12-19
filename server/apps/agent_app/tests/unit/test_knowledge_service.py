from __future__ import annotations

import fcntl
import json

import pytest

from apps.agent_app.agent_admin.services import knowledge_service
from apps.agent_app.agent_admin.services.knowledge_service import (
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
