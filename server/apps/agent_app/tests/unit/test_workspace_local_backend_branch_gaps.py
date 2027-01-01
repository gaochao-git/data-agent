"""workspace_local_backend.py 覆盖率补充测试。

覆盖文本分页读取、写入/替换/删除/移动/拷贝、工具结果与产物载荷、
目录遍历边界、技能路径委派、bash cwd 校验与 officecli 超时收口。
全部使用 tmp_path 与 monkeypatch，不依赖真实 officecli/数据库。
"""

from __future__ import annotations

import asyncio
import os
import shutil
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

from apps.agent_app.agent_core.workspace import runtime as cw_runtime_module
from apps.agent_app.agent_core.workspace import workspace_local_backend as lb
from apps.agent_app.agent_core.workspace.workspace_project_mount import prepare_project_mount
from apps.agent_app.agent_service.workspace.conversation_workspace import (
    ConversationWorkspaceRuntime,
    ensure_conversation_workspace,
)


@pytest.fixture(autouse=True)
def _chat_data_home(tmp_path, monkeypatch):
    monkeypatch.setattr(cw_runtime_module, "CHAT_DATA_HOME", str(tmp_path))
    monkeypatch.setattr("utils.storage_paths.THREADS_DIR", tmp_path / "threads")


def _runtime(tmp_path: Path, name: str = "conv_local") -> tuple[ConversationWorkspaceRuntime, Path]:
    root = ensure_conversation_workspace(name, "user_a")
    workspace_root = Path(root["root"])
    runtime = ConversationWorkspaceRuntime(
        workspace_root=str(workspace_root),
        user_id="user_a",
        backend="local",
    )
    return runtime, workspace_root


def _runtime_with_skill(tmp_path: Path) -> tuple[ConversationWorkspaceRuntime, Path]:
    runtime, root = _runtime(tmp_path, "conv_skill")
    skill_dir = runtime.runtime_skills_dir / "demo-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: demo-skill\n---\n# Demo\n", encoding="utf-8")
    return runtime, root


# ---------------------------------------------------------------------------
# 文本分页读取
# ---------------------------------------------------------------------------


def test_read_text_page_from_path_reports_missing_dir_and_binary(tmp_path):
    text_file = tmp_path / "a.txt"
    text_file.write_bytes(b"a\x00b")

    assert lb._read_text_page_from_path(tmp_path / "missing.txt", "/v", offset=0, limit=10, max_chars=100) == {
        "exists": False,
        "path": "/v",
    }
    assert lb._read_text_page_from_path(tmp_path, "/v", offset=0, limit=10, max_chars=100) == {
        "exists": True,
        "is_dir": True,
        "path": "/v",
    }
    assert lb._read_text_page_from_path(text_file, "/v", offset=0, limit=10, max_chars=100) == {
        "exists": True,
        "is_binary": True,
        "path": "/v",
    }


def test_read_text_page_from_path_returns_lines_and_pagination(tmp_path):
    target = tmp_path / "notes.txt"
    target.write_text("a\nbb\nccc\n", encoding="utf-8")

    page = lb._read_text_page_from_path(target, "/notes.txt", offset=0, limit=10, max_chars=1000)
    assert page["lines"] == ["a", "bb", "ccc"]
    assert (page["start_line"], page["end_line"]) == (1, 3)
    assert page["has_more"] is False and page["next_offset"] is None
    assert page["truncated_lines"] == []

    limited = lb._read_text_page_from_path(target, "/notes.txt", offset=1, limit=1, max_chars=1000)
    assert limited["lines"] == ["bb"]
    assert limited["start_line"] == 2 and limited["end_line"] == 2
    assert limited["has_more_lines"] is True
    assert limited["next_offset"] == 2


def test_read_text_page_from_path_handles_empty_and_out_of_range(tmp_path):
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    page = lb._read_text_page_from_path(empty, "/empty.txt", offset=0, limit=10, max_chars=100)
    assert page["empty"] is True
    assert page["offset_out_of_range"] is False

    target = tmp_path / "a.txt"
    target.write_text("only\n", encoding="utf-8")
    out = lb._read_text_page_from_path(target, "/a.txt", offset=5, limit=10, max_chars=100)
    assert out["empty"] is False
    assert out["offset_out_of_range"] is True


def test_read_text_page_from_path_truncates_long_lines(tmp_path):
    target = tmp_path / "long.txt"
    target.write_text("aaaa\nb\n", encoding="utf-8")

    page = lb._read_text_page_from_path(target, "/long.txt", offset=0, limit=10, max_chars=2)
    assert page["lines"] == ["aa"]
    assert page["truncated_lines"] == [{"line_number": 1, "original_chars": 4, "returned_chars": 2}]
    assert page["has_more"] is True


def test_read_text_page_from_path_handles_last_line_without_newline(tmp_path):
    target = tmp_path / "tail.txt"
    target.write_text("a\nb", encoding="utf-8")

    page = lb._read_text_page_from_path(target, "/tail.txt", offset=0, limit=10, max_chars=1000)
    assert page["lines"] == ["a", "b"]
    assert page["has_more"] is False


def test_read_text_page_from_path_reports_more_for_trailing_unterminated_line(tmp_path):
    target = tmp_path / "tail.txt"
    target.write_text("a\nb", encoding="utf-8")

    page = lb._read_text_page_from_path(target, "/tail.txt", offset=0, limit=1, max_chars=1000)
    assert page["lines"] == ["a"]
    assert page["has_more_lines"] is True


def test_read_text_page_from_path_returns_empty_when_budget_exhausted(tmp_path):
    target = tmp_path / "zero.txt"
    target.write_text("abc\n", encoding="utf-8")
    page = lb._read_text_page_from_path(target, "/zero.txt", offset=0, limit=10, max_chars=0)
    assert page["empty"] is True
    assert "lines" not in page


def test_read_text_page_from_path_keeps_empty_line_with_zero_budget(tmp_path):
    target = tmp_path / "blank.txt"
    target.write_text("\nsecond\n", encoding="utf-8")
    page = lb._read_text_page_from_path(target, "/blank.txt", offset=0, limit=10, max_chars=0)
    assert page["lines"] == [""]
    assert page["has_more"] is True


def test_read_text_page_from_path_survives_line_count_failure(tmp_path, monkeypatch):
    target = tmp_path / "a.txt"
    target.write_text("a\nb\n", encoding="utf-8")

    def boom(_target):
        raise OSError("awk missing")

    monkeypatch.setattr(lb, "_count_local_text_lines", boom)
    page = lb._read_text_page_from_path(target, "/a.txt", offset=0, limit=10, max_chars=100)
    assert page["lines"] == ["a", "b"]
    assert page["total_lines"] is None


# ---------------------------------------------------------------------------
# 文件写入 / 替换 / 工具结果 / 产物载荷
# ---------------------------------------------------------------------------


def test_write_local_text_and_binary_files(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)

    written = lb._write_local_text_file(root, "/mnt/user-data/workspace/a.txt", "你好", "overwrite")
    assert written["bytes"] == len("你好".encode())
    assert written["file_bytes"] == (root / "workspace" / "a.txt").stat().st_size
    assert (root / "workspace" / "a.txt").read_text(encoding="utf-8") == "你好"

    binary = lb._write_local_binary_file(root, "/mnt/user-data/workspace/a.bin", b"\x00\x01\x02")
    assert binary["bytes"] == 3
    assert (root / "workspace" / "a.bin").read_bytes() == b"\x00\x01\x02"

    with pytest.raises(ValueError, match="只支持 overwrite"):
        lb._write_local_text_file(root, "/mnt/user-data/workspace/a.txt", "x", "append")


def test_write_failures_remove_temporary_files(tmp_path, monkeypatch):
    _runtime_obj, root = _runtime(tmp_path)

    def boom(_src, _dst):
        raise OSError("replace failed")

    monkeypatch.setattr(lb.os, "replace", boom)

    with pytest.raises(OSError, match="replace failed"):
        lb._write_local_text_file(root, "/mnt/user-data/workspace/a.txt", "x", "overwrite")
    with pytest.raises(OSError, match="replace failed"):
        lb._write_local_binary_file(root, "/mnt/user-data/workspace/a.bin", b"x")

    leftovers = [item.name for item in (root / "workspace").iterdir() if item.name.endswith(".tmp")]
    assert leftovers == []


def test_delete_and_move_reject_symlink_resolved_target(tmp_path, monkeypatch):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "real.txt"
    target.write_text("x", encoding="utf-8")
    link = root / "workspace" / "link.txt"
    link.symlink_to(target)

    monkeypatch.setattr(lb, "_resolve_local_mutable_path", lambda *_args, **_kwargs: link)
    with pytest.raises(ValueError, match="不允许操作符号链接"):
        lb._delete_local_path(str(root), "/mnt/user-data/workspace/link.txt", False, "file")
    with pytest.raises(ValueError, match="不允许操作符号链接"):
        lb._move_local_path(str(root), "/mnt/user-data/workspace/link.txt", "/mnt/user-data/workspace/b.txt")


def test_write_local_workspace_text_file_branches(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "edit.txt"
    target.write_text("old", encoding="utf-8")

    result = lb.write_local_workspace_text_file(root, "/mnt/user-data/workspace/edit.txt", "new")
    assert result["mode"] == "overwrite"
    assert target.read_text(encoding="utf-8") == "new"
    assert "mtime" in result

    with pytest.raises(FileNotFoundError, match="文件不存在"):
        lb.write_local_workspace_text_file(root, "/mnt/user-data/workspace/missing.txt", "x")
    with pytest.raises(ValueError, match="目标是目录"):
        lb.write_local_workspace_text_file(root, "/mnt/user-data/workspace", "x")

    binary = root / "workspace" / "raw.bin"
    binary.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="二进制"):
        lb.write_local_workspace_text_file(root, "/mnt/user-data/workspace/raw.bin", "x")


def test_replace_local_text_file_branches(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "replace.txt"
    target.write_text("hello world", encoding="utf-8")

    result = lb._replace_local_text_file(
        root,
        "/mnt/user-data/workspace/replace.txt",
        "world",
        "there",
    )
    assert result["operation"] == "edit"
    assert target.read_text(encoding="utf-8") == "hello there"

    with pytest.raises(ValueError, match="文件不存在"):
        lb._replace_local_text_file(root, "/mnt/user-data/workspace/none.txt", "a", "b")
    with pytest.raises(ValueError, match="目标是目录"):
        lb._replace_local_text_file(root, "/mnt/user-data/workspace", "a", "b")
    with pytest.raises(ValueError, match="未在文件中找到"):
        lb._replace_local_text_file(root, "/mnt/user-data/workspace/replace.txt", "absent", "b")

    target.write_text("x x", encoding="utf-8")
    with pytest.raises(ValueError, match="匹配多处"):
        lb._replace_local_text_file(root, "/mnt/user-data/workspace/replace.txt", "x", "y")

    binary = root / "workspace" / "raw.bin"
    binary.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="二进制"):
        lb._replace_local_text_file(root, "/mnt/user-data/workspace/raw.bin", "a", "b")


def test_replace_local_text_file_preserves_crlf(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "crlf.txt"
    target.write_bytes(b"line1\r\nline2\r\nline3\r\n")

    result = lb._replace_local_text_file(
        root,
        "/mnt/user-data/workspace/crlf.txt",
        "line1\nline2",
        "line1\nLINE2",
    )

    assert target.read_bytes() == b"line1\r\nLINE2\r\nline3\r\n"
    assert result["operation"] == "edit"
    assert result["bytes"] == len(b"line1\nLINE2")
    assert result["file_bytes"] == len(target.read_bytes())


def test_replace_local_text_file_keeps_mixed_line_endings(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "mixed.txt"
    target.write_bytes(b"a\r\nb\nc\r\n")

    lb._replace_local_text_file(root, "/mnt/user-data/workspace/mixed.txt", "b", "B")

    assert target.read_bytes() == b"a\r\nB\nc\r\n"


def test_replace_local_text_file_matches_content_cr_from_file_read(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "content-cr.txt"
    target.write_bytes(b"x\r\r\ny\r\n")

    lb._replace_local_text_file(
        root,
        "/mnt/user-data/workspace/content-cr.txt",
        "x\r\ny",
        "X\ny",
    )

    assert target.read_bytes() == b"X\r\ny\r\n"


def test_replace_local_text_file_rejects_overlapping_matches(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "overlap.txt"
    target.write_text("xyzxyzxyza", encoding="utf-8")

    with pytest.raises(ValueError, match="匹配多处"):
        lb._replace_local_text_file(
            root,
            "/mnt/user-data/workspace/overlap.txt",
            "yzxyz",
            "X",
        )
    assert target.read_text(encoding="utf-8") == "xyzxyzxyza"


def test_replace_local_text_file_keeps_original_when_atomic_write_fails(tmp_path, monkeypatch):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "keep.txt"
    target.write_text("original", encoding="utf-8")

    def fail(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(lb, "_write_local_text_file", fail)
    with pytest.raises(OSError):
        lb._replace_local_text_file(
            root,
            "/mnt/user-data/workspace/keep.txt",
            "original",
            "changed",
        )
    assert target.read_text(encoding="utf-8") == "original"


@pytest.mark.skipif(os.name == "nt", reason="POSIX 文件权限语义")
def test_replace_local_text_file_preserves_existing_mode(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "mode.txt"
    target.write_text("old", encoding="utf-8")
    target.chmod(0o644)

    lb._replace_local_text_file(root, "/mnt/user-data/workspace/mode.txt", "old", "new")

    assert stat.S_IMODE(target.stat().st_mode) == 0o644


@pytest.mark.skipif(os.name == "nt", reason="POSIX 文件权限语义")
def test_write_local_binary_file_preserves_existing_mode(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    target = root / "workspace" / "mode.bin"
    target.write_bytes(b"old")
    target.chmod(0o640)

    lb._write_local_binary_file(root, "/mnt/user-data/workspace/mode.bin", b"new")

    assert stat.S_IMODE(target.stat().st_mode) == 0o640


@pytest.mark.asyncio
async def test_local_workspace_mutations_serialize(tmp_path, monkeypatch):
    runtime, root = _runtime(tmp_path)
    original_replace = runtime.backend.replace_text_file
    active = 0
    peak = 0

    async def slow_replace(runtime_arg, *, file_path, old_content, new_content):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.02)
            return await original_replace(
                runtime_arg,
                file_path=file_path,
                old_content=old_content,
                new_content=new_content,
            )
        finally:
            active -= 1

    monkeypatch.setattr(runtime.backend, "replace_text_file", slow_replace)
    target = root / "workspace" / "race.txt"
    target.write_text("AAA\nBBB\n", encoding="utf-8")

    await asyncio.gather(
        runtime.replace_text_file(
            file_path="/mnt/user-data/workspace/race.txt",
            old_content="AAA",
            new_content="AAA1",
        ),
        runtime.replace_text_file(
            file_path="/mnt/user-data/workspace/race.txt",
            old_content="BBB",
            new_content="BBB1",
        ),
    )

    assert peak == 1
    assert target.read_text(encoding="utf-8") == "AAA1\nBBB1\n"


def test_write_local_tool_result_only_allows_system_result_dir(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)

    result = lb._write_local_tool_result(
        root,
        "/mnt/user-data/tool-results/r.json",
        "{}",
    )
    assert result["bytes"] == 2
    assert (root / "tool-results" / "r.json").read_text(encoding="utf-8") == "{}"

    with pytest.raises(ValueError, match="系统结果目录"):
        lb._write_local_tool_result(root, "/mnt/user-data/workspace/r.json", "{}")


def test_load_local_artifact_payload_branches(tmp_path, monkeypatch):
    _runtime_obj, root = _runtime(tmp_path)
    (root / "outputs" / "report.md").write_text("# 标题", encoding="utf-8")

    assert lb._load_local_artifact_payload(root, "/etc/passwd") == {}
    assert lb._load_local_artifact_payload(root, "/mnt/user-data/tool-results/r.json") == {}
    assert lb._load_local_artifact_payload(root, "/mnt/user-data/workspace/local.md") == {}
    assert lb._load_local_artifact_payload(root, "/mnt/user-data/outputs/missing.md") == {}

    payload = lb._load_local_artifact_payload(root, "/mnt/user-data/outputs/report.md")
    assert payload["artifact_type"] == "markdown"

    def boom(**_kwargs):
        raise OSError("read failed")

    monkeypatch.setattr(lb, "parse_output_artifact", boom)
    assert lb._load_local_artifact_payload(root, "/mnt/user-data/outputs/report.md") == {}


# ---------------------------------------------------------------------------
# 目录遍历边界
# ---------------------------------------------------------------------------


def test_sorted_local_children_returns_none_on_os_error(tmp_path, monkeypatch):
    def boom(_self):
        raise OSError("unreadable")

    monkeypatch.setattr(Path, "iterdir", boom)
    assert lb._sorted_local_children(tmp_path) is None


def test_local_dir_entry_returns_none_when_visible_path_unavailable(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    stat = outside.stat()

    assert lb._local_entry_visible_path(outside, is_skill=False, visible_dir="", root=root) is None
    assert lb._local_dir_entry(outside, stat, False, is_skill=False, visible_dir="", root=root) is None
    assert lb._local_entry_visible_path(outside, is_skill=True, visible_dir="/mnt/skills/x", root=root) == (
        "/mnt/skills/x/outside.txt"
    )


def test_list_local_workspace_dir_rejects_missing_and_file(tmp_path):
    runtime, root = _runtime(tmp_path)
    with pytest.raises(FileNotFoundError, match="目录不存在"):
        lb._list_local_workspace_dir(runtime, "/mnt/user-data/workspace/missing", 1)
    (root / "workspace" / "a.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="目标不是目录"):
        lb._list_local_workspace_dir(runtime, "/mnt/user-data/workspace/a.txt", 1)


def test_list_local_workspace_dir_stops_at_entry_limit(tmp_path, monkeypatch):
    runtime, root = _runtime(tmp_path)
    workspace = root / "workspace"
    for index in range(3):
        (workspace / f"f{index}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(lb, "_MAX_LIST_ENTRIES", 1)

    entries = lb._list_local_workspace_dir(runtime, "/mnt/user-data/workspace", 2)
    assert len(entries) == 1


def test_visit_local_dir_skips_unreadable_and_null_entries(tmp_path, monkeypatch):
    runtime, root = _runtime(tmp_path)
    workspace = root / "workspace"
    good = workspace / "good.txt"
    good.write_text("x", encoding="utf-8")

    class _UnreadableChild:
        name = "bad.txt"

        def is_symlink(self):
            return False

        def stat(self):
            raise OSError("stat failed")

    monkeypatch.setattr(lb, "_sorted_local_children", lambda _directory: [good, _UnreadableChild()])
    entries = lb._list_local_workspace_dir(runtime, "/mnt/user-data/workspace", 2)
    assert [item["path"] for item in entries] == ["/mnt/user-data/workspace/good.txt"]

    monkeypatch.setattr(lb, "_sorted_local_children", lambda _directory: [good])
    real_entry = lb._local_dir_entry
    monkeypatch.setattr(lb, "_local_dir_entry", lambda child, *args, **kwargs: None)
    assert lb._list_local_workspace_dir(runtime, "/mnt/user-data/workspace", 2) == []

    monkeypatch.setattr(lb, "_local_dir_entry", real_entry)
    monkeypatch.setattr(lb, "_sorted_local_children", lambda _directory: None)
    assert lb._list_local_workspace_dir(runtime, "/mnt/user-data/workspace", 2) == []


# ---------------------------------------------------------------------------
# 可变路径 / 删除 / 移动
# ---------------------------------------------------------------------------


def test_resolve_local_mutable_path_allows_upload_files(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    upload = root / "uploads" / "a.txt"
    upload.write_text("x", encoding="utf-8")

    assert (
        lb._resolve_local_mutable_path(str(root), "/mnt/user-data/uploads/a.txt", allow_uploads=True)
        == upload.resolve()
    )
    with pytest.raises(ValueError, match="不允许操作工作区根目录"):
        lb._resolve_local_mutable_path(str(root), "/mnt/user-data/uploads", allow_uploads=True)


def test_delete_local_workspace_file_and_move_missing_parent(tmp_path):
    _runtime_obj, root = _runtime(tmp_path)
    workspace = root / "workspace"
    (workspace / "a.txt").write_text("a", encoding="utf-8")

    assert lb.delete_local_workspace_file(str(root), "/mnt/user-data/workspace/a.txt") == {
        "path": "/mnt/user-data/workspace/a.txt",
        "type": "file",
    }
    assert not (workspace / "a.txt").exists()

    (workspace / "b.txt").write_text("b", encoding="utf-8")
    with pytest.raises(ValueError, match="目标父目录不存在"):
        lb._move_local_path(
            str(root),
            "/mnt/user-data/workspace/b.txt",
            "/mnt/user-data/workspace/nope/b.txt",
        )


def test_stale_legacy_semantic_search_is_skipped(tmp_path):
    runtime, root = _runtime(tmp_path)
    workspace = root / "workspace"
    legacy = workspace / "semantic" / "cache.txt"
    legacy.parent.mkdir()
    legacy.write_text("legacy", encoding="utf-8")
    (workspace / "fresh.txt").write_text("fresh", encoding="utf-8")

    assert lb._is_stale_legacy_semantic(runtime, workspace, legacy) is True
    assert lb._is_stale_legacy_semantic(runtime, root / "outputs", legacy) is False

    matches = lb._search_local_workspace_files(runtime, "/mnt/user-data/workspace", "*.txt", 10)
    assert [item["path"] for item in matches] == ["/mnt/user-data/workspace/fresh.txt"]


def test_check_rg_available_success_is_cached(monkeypatch):
    monkeypatch.setattr(lb, "_rg_available", None)
    monkeypatch.setattr(lb.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))
    assert lb._check_rg_available() is True
    assert lb._check_rg_available() is True
    monkeypatch.setattr(lb, "_rg_available", None)


# ---------------------------------------------------------------------------
# 异步后端委派 / bash 校验 / officecli
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_backend_text_and_result_delegations(tmp_path):
    runtime, root = _runtime(tmp_path)
    backend = runtime.backend
    (root / "workspace" / "a.txt").write_text("hello\nworld\n", encoding="utf-8")

    read = await backend.read_text_file(
        runtime,
        file_path="/mnt/user-data/workspace/a.txt",
        offset=0,
        limit=10,
        max_chars=1000,
    )
    assert read["lines"] == ["hello", "world"]

    written = await backend.write_text_file(
        runtime,
        file_path="/mnt/user-data/workspace/b.txt",
        content="b",
        mode="overwrite",
    )
    assert written["bytes"] == 1

    binary = await backend.write_binary_file(
        runtime,
        file_path="/mnt/user-data/workspace/b.bin",
        data=b"x",
    )
    assert binary["bytes"] == 1

    tool = await backend.write_tool_result(
        runtime,
        file_path="/mnt/user-data/tool-results/t.json",
        content="{}",
    )
    assert tool["bytes"] == 2

    replaced = await backend.replace_text_file(
        runtime,
        file_path="/mnt/user-data/workspace/b.txt",
        old_content="b",
        new_content="c",
    )
    assert replaced["replaced_count"] == 1

    (root / "outputs" / "report.md").write_text("# 报告", encoding="utf-8")
    artifact = await backend.artifact_payload(
        runtime,
        file_path="/mnt/user-data/outputs/report.md",
    )
    assert artifact["artifact_type"] == "markdown"


@pytest.mark.asyncio
async def test_backend_reads_skill_snapshot_text(tmp_path):
    runtime, _root = _runtime_with_skill(tmp_path)
    page = await runtime.backend.read_text_file(
        runtime,
        file_path="/mnt/skills/demo-skill/SKILL.md",
        offset=0,
        limit=10,
        max_chars=1000,
    )
    assert any("Demo" in line for line in page["lines"])


@pytest.mark.asyncio
async def test_backend_list_search_copy_and_grep_non_skill_paths(tmp_path, monkeypatch):
    runtime, root = _runtime_with_skill(tmp_path)
    workspace = root / "workspace"
    (workspace / "a.md").write_text("hello\n", encoding="utf-8")

    listed = await runtime.backend.list_dir(runtime, path="/mnt/user-data/workspace", max_depth=1)
    listed_paths = {item["path"] for item in listed}
    assert "/mnt/user-data/workspace/a.md" in listed_paths

    found = await runtime.backend.search_files(
        runtime,
        path="/mnt/user-data/workspace",
        pattern="*.md",
        max_results=5,
    )
    assert [item["path"] for item in found] == ["/mnt/user-data/workspace/a.md"]

    copied = await runtime.backend.copy_path(
        runtime,
        source_path="/mnt/user-data/workspace/a.md",
        destination_path="/mnt/user-data/workspace/copy.md",
    )
    assert copied["type"] == "file"

    monkeypatch.setattr(lb, "_rg_available", True)
    monkeypatch.setattr(
        lb.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
    )
    result = await runtime.backend.grep_text(
        runtime,
        path="/mnt/skills/demo-skill",
        patterns=["x"],
        glob="**/*",
        max_results=5,
        max_chars=100,
    )
    assert result["matches"] == []

    workspace_result = await runtime.backend.grep_text(
        runtime,
        path="/mnt/user-data/workspace",
        patterns=["x"],
        glob="**/*",
        max_results=5,
        max_chars=100,
    )
    assert workspace_result["matches"] == []


@pytest.mark.asyncio
async def test_bash_cwd_allows_project_mount(tmp_path):
    runtime, root = _runtime(tmp_path)
    source = tmp_path / "projects" / "proj-a"
    source.mkdir(parents=True)
    (source / "AGENTS.md").write_text("rules", encoding="utf-8")
    prepare_project_mount(root, source, "proj-a")
    project_virtual = "/mnt/user-data/project"

    result = await runtime.run_bash(
        command=f"cat {project_virtual}/AGENTS.md",
        cwd=project_virtual,
        timeout_seconds=5,
    )
    assert result["cwd"] == project_virtual
    assert result["exit_code"] == 0
    assert result["stdout"].strip() == "rules"
    assert str(source) not in result["stdout"]


@pytest.mark.asyncio
async def test_run_officecli_rejects_skill_and_escape_paths(tmp_path, monkeypatch):
    runtime, _root = _runtime_with_skill(tmp_path)
    monkeypatch.setattr(lb.shutil, "which", lambda _name: "/usr/bin/officecli")

    with pytest.raises(ValueError, match="不支持技能路径"):
        await runtime.run_officecli(
            args=["view", "/mnt/skills/demo-skill/SKILL.md"],
            cwd="/mnt/user-data/workspace",
            timeout_seconds=10,
        )
    with pytest.raises(ValueError, match="路径校验失败"):
        await runtime.run_officecli(
            args=["view", "/etc/passwd"],
            cwd="/mnt/user-data/workspace",
            timeout_seconds=10,
        )


@pytest.mark.asyncio
async def test_run_officecli_timeout_and_readonly_success(tmp_path, monkeypatch):
    runtime, _root = _runtime(tmp_path)

    sleeper = tmp_path / "slow-officecli.sh"
    sleeper.write_text("#!/bin/bash\nsleep 5\n")
    sleeper.chmod(0o755)
    monkeypatch.setattr(lb.shutil, "which", lambda _name: str(sleeper))

    timed_out = await runtime.run_officecli(
        args=["view", "/mnt/user-data/workspace/a.docx"],
        cwd="/mnt/user-data/workspace",
        timeout_seconds=1,
    )
    assert timed_out["timed_out"] is True
    assert timed_out["exit_code"] == 124
    assert timed_out["stderr"] == "officecli 执行超时"
    assert "changed_files" not in timed_out

    ok = tmp_path / "ok-officecli.sh"
    ok.write_text("#!/bin/bash\necho done\n")
    ok.chmod(0o755)
    monkeypatch.setattr(lb.shutil, "which", lambda _name: str(ok))

    readonly = await runtime.run_officecli(
        args=["view", "/mnt/user-data/workspace/a.docx"],
        cwd="/mnt/user-data/workspace",
        timeout_seconds=30,
    )
    assert readonly["exit_code"] == 0
    assert readonly["stdout"].strip() == "done"
    assert "changed_files" not in readonly
    assert shutil.which("bash") is not None
