"""一级只读根（project / tool-results）迁移脚本与运行期集成测试。

覆盖：
- ``scripts.migrate_workspace_readonly_roots`` 的 dry-run / forward / rollback / 幂等 / 冲突不覆盖；
- 新目录运行期只读权限矩阵、旧虚拟路径字符串归一化回读已迁移文件；
- 人侧列表、下载、禁删禁打包及 WorkspacePathMapping 路径映射。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from apps.agent_app.agent_core.tools.officecli_run import _guard_uploads_readonly
from apps.agent_app.agent_core.workspace.officecli_adapter import parse_officecli_args
from apps.agent_app.agent_core.workspace.runtime import (
    ConversationWorkspaceRuntime,
    WorkspacePathMapping,
    ensure_conversation_workspace,
    resolve_workspace_path,
)
from apps.agent_app.agent_core.workspace.workspace_project_mount import (
    current_project_mount,
    prepare_project_mount,
)
from apps.agent_app.agent_service.conversation.agent_stream import _validate_workspace_file_selections
from apps.agent_app.agent_service.workspace import conversation_workspace as cw_service

_SCRIPT_PATH = Path(__file__).resolve().parents[4] / "scripts" / "migrate_workspace_readonly_roots.py"
_SPEC = importlib.util.spec_from_file_location("_migrate_workspace_readonly_roots_test", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
mig = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = mig
_SPEC.loader.exec_module(mig)


def _make_legacy_session(home: Path, *, user_id: str = "u1", conv_id: str = "c1") -> tuple[Path, Path, Path]:
    """在 fake CHAT_DATA_HOME 下造一个旧布局会话，返回 (user_data, source_root, legacy_system)。"""
    source_root = home / "projects" / "监管项目A"
    (source_root / "ontology").mkdir(parents=True)
    (source_root / "AGENTS.md").write_text("rules", encoding="utf-8")
    (source_root / "ontology" / "a.yaml").write_text("name: a", encoding="utf-8")

    user_data = home / "threads" / user_id / "2027-01-01" / conv_id / "user-data"
    legacy_system = user_data / "workspace" / ".system"
    legacy_results = legacy_system / "tool-result"
    legacy_results.mkdir(parents=True)
    (legacy_results / "r1.json").write_text('{"rows":[1]}', encoding="utf-8")
    (legacy_results / "o1.txt").write_text("big-output", encoding="utf-8")
    (legacy_system / "监管项目A").symlink_to(source_root, target_is_directory=True)
    # runtime 目录形似线程但非日期层级，迁移脚本不得进入
    runtime_dir = home / "threads" / user_id / "runtime"
    runtime_dir.mkdir(parents=True)
    return user_data, source_root.resolve(), legacy_system


def test_migration_forward_dry_run_apply_and_idempotent(tmp_path):
    home = tmp_path / "chat_data_home"
    user_data, source_root, legacy_system = _make_legacy_session(home)

    dry = mig.run_migration(home, direction="forward", apply=False)
    assert dry.errors == []
    assert dry.user_data_affected == 1
    assert dry.result_files_moved == 2
    assert dry.project_links_moved == 1
    assert (legacy_system / "tool-result" / "r1.json").is_file()
    assert not (user_data / "project").exists()

    applied = mig.run_migration(home, direction="forward", apply=True, prune_empty=True)
    assert applied.errors == []
    assert applied.conflicts == []
    assert applied.result_files_moved == 2
    assert applied.project_links_moved == 1
    assert (user_data / "tool-results" / "r1.json").read_text(encoding="utf-8") == '{"rows":[1]}'
    assert (user_data / "tool-results" / "o1.txt").read_text(encoding="utf-8") == "big-output"
    assert (user_data / "project").is_symlink()
    assert (user_data / "project").resolve() == source_root
    assert not legacy_system.exists()
    # runtime 目录未被误当作会话目录处理
    assert (home / "threads" / "u1" / "runtime").is_dir()

    again = mig.run_migration(home, direction="forward", apply=True)
    assert again.errors == []
    assert again.result_files_moved == 0
    assert again.project_links_moved == 0
    assert (user_data / "tool-results" / "r1.json").is_file()


def test_migration_conflict_does_not_overwrite_existing_target(tmp_path):
    home = tmp_path / "chat_data_home"
    user_data, _source, legacy_system = _make_legacy_session(home)
    (user_data / "tool-results").mkdir()
    (user_data / "tool-results" / "r1.json").write_text("keep-new", encoding="utf-8")

    stats = mig.run_migration(home, direction="forward", apply=True)
    assert stats.errors == []
    assert any("r1.json" in item for item in stats.conflicts)
    assert (user_data / "tool-results" / "r1.json").read_text(encoding="utf-8") == "keep-new"
    assert (legacy_system / "tool-result" / "r1.json").is_file()


def test_migration_skips_broken_project_link(tmp_path):
    home = tmp_path / "chat_data_home"
    user_data, _source, legacy_system = _make_legacy_session(home)
    broken = legacy_system / "broken-proj"
    broken.symlink_to(tmp_path / "not-exists", target_is_directory=True)
    (legacy_system / "监管项目A").unlink()

    stats = mig.run_migration(home, direction="forward", apply=True)
    assert stats.errors == []
    assert any("broken-proj" in item for item in stats.skipped_links)
    assert not (user_data / "project").exists()


def test_migration_rollback_restores_legacy_layout(tmp_path):
    home = tmp_path / "chat_data_home"
    user_data, source_root, legacy_system = _make_legacy_session(home)
    assert mig.run_migration(home, direction="forward", apply=True).errors == []

    rb = mig.run_migration(home, direction="rollback", apply=True)
    assert rb.errors == []
    assert rb.result_files_moved == 2
    assert rb.project_links_moved == 1
    assert (legacy_system / "tool-result" / "r1.json").is_file()
    assert not (user_data / "project").is_symlink()
    legacy_link = legacy_system / source_root.name
    assert legacy_link.is_symlink()
    assert legacy_link.resolve() == source_root

    rb_again = mig.run_migration(home, direction="rollback", apply=True)
    assert rb_again.errors == []
    assert rb_again.result_files_moved == 0


def test_migration_date_dir_validation_and_legacy_system_write_guard():
    assert mig._is_valid_date_dir("2027-01-01") is True
    for invalid in ("runtime", "2027-ab-cd", "2027-13-01", "2027-02-30", "2027-1-01"):
        assert mig._is_valid_date_dir(invalid) is False
    from apps.agent_app.agent_core.workspace.workspace_path_policy import WORKSPACE_PATH_POLICY

    for legacy in ("/mnt/user-data/workspace/.system", "/mnt/user-data/workspace/.system/.project"):
        logical = WORKSPACE_PATH_POLICY.parse(legacy)
        assert logical.is_system_root is True
        with pytest.raises(ValueError, match="系统只读目录"):
            WORKSPACE_PATH_POLICY.assert_writable(logical)


def test_migration_cli_argument_guards_and_report(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mig, "load_runtime_env", lambda _server_dir: None)
    empty_home = tmp_path / "no_threads"
    empty_home.mkdir()
    report = tmp_path / "out" / "report.json"

    def run_cli(argv: list[str]) -> int:
        return mig.main(argv)

    assert run_cli(["--chat-data-home", str(empty_home), "--apply"]) == 2
    assert run_cli(["--chat-data-home", str(empty_home), "--direction", "rollback", "--prune-empty-system"]) == 2

    home = tmp_path / "home_with_threads"
    (home / "threads").mkdir(parents=True)
    assert run_cli(["--chat-data-home", str(home), "--report", str(report)]) == 0
    capsys.readouterr()
    assert json.loads(report.read_text(encoding="utf-8"))["apply"] is False


@pytest.mark.asyncio
async def test_new_readonly_roots_runtime_and_human_side_access(tmp_path, monkeypatch):
    from apps.agent_app.agent_core.workspace import runtime as workspace_runtime_module

    monkeypatch.setattr(workspace_runtime_module, "CHAT_DATA_HOME", str(tmp_path))
    monkeypatch.setattr("utils.storage_paths.THREADS_DIR", tmp_path / "threads")
    paths = ensure_conversation_workspace("conv_flat_roots", "u1", created_date="2027-01-01")
    root = Path(paths["root"])
    assert (root / "tool-results").is_dir()
    assert not (root / "workspace" / ".system").exists()
    assert paths["tool_results"] == str(root / "tool-results")

    # 后端内部通道写入 tool-results，人侧与模型侧只读消费
    (root / "tool-results" / "q1.json").write_text('{"rows":[42]}', encoding="utf-8")
    source_root = tmp_path / "projects" / "本体项目"
    (source_root / "ontology").mkdir(parents=True)
    (source_root / "ontology" / "m.yaml").write_text("version: '1'", encoding="utf-8")
    prepare_project_mount(root, source_root, "本体项目")

    runtime = ConversationWorkspaceRuntime(workspace_root=str(root), user_id="u1", backend="local")
    read_new = await runtime.read_text_file(
        file_path="/mnt/user-data/tool-results/q1.json", offset=0, limit=10, max_chars=100
    )
    assert read_new["lines"] == ['{"rows":[42]}']
    # 历史消息里的旧 result_path 字符串无需刷库即可读取到迁移后的新物理文件
    read_legacy = await runtime.read_text_file(
        file_path="/mnt/user-data/workspace/.system/tool-result/q1.json", offset=0, limit=10, max_chars=100
    )
    assert read_legacy["lines"] == ['{"rows":[42]}']
    read_project = await runtime.read_text_file(
        file_path="/mnt/user-data/project/ontology/m.yaml", offset=0, limit=10, max_chars=100
    )
    assert read_project["lines"] == ["version: '1'"]

    # 写侧一律拒绝
    for protected in ("/mnt/user-data/tool-results/q1.json", "/mnt/user-data/project/ontology/m.yaml"):
        with pytest.raises(ValueError, match="只允许写入"):
            resolve_workspace_path(str(root), protected, writable=True)
        with pytest.raises(ValueError, match="系统数据目录只读"):
            cw_service.delete_workspace_file("conv_flat_roots", protected, user_id="u1")
        with pytest.raises(ValueError, match="只允许写入"):
            cw_service.save_workspace_text_file("conv_flat_roots", protected, "x", 0.0, 1024, user_id="u1")

    # 人侧可见、可下载、不可打包
    tree = cw_service.list_workspace_entries("conv_flat_roots", "u1", created_date="2027-01-01")
    project_items = [f for f in tree.files if f["directory"] == "project"]
    result_items = [f for f in tree.files if f["directory"] == "tool-results"]
    assert {f["relative_path"] for f in project_items} == {"project/ontology/m.yaml"}
    assert all(f["source"] == "project" for f in project_items)
    assert {f["relative_path"] for f in result_items} == {"tool-results/q1.json"}
    assert (
        cw_service.read_workspace_raw_file("conv_flat_roots", "/mnt/user-data/project/ontology/m.yaml", user_id="u1")[
            "data"
        ]
        == b"version: '1'"
    )
    assert (
        cw_service.read_workspace_raw_file("conv_flat_roots", "/mnt/user-data/tool-results/q1.json", user_id="u1")[
            "data"
        ]
        == b'{"rows":[42]}'
    )
    for readonly_dir in ("project", "tool-results", "project/ontology"):
        with pytest.raises(ValueError):
            cw_service.normalize_archive_directory(readonly_dir)

    # @ 引用白名单：project 可引用，tool-results 不可引用
    assert _validate_workspace_file_selections(["project/ontology/m.yaml"], str(root)) == ["project/ontology/m.yaml"]
    assert _validate_workspace_file_selections(["tool-results/q1.json"], str(root)) == []
    assert _validate_workspace_file_selections(["workspace/.system/tool-result/q1.json"], str(root)) == []


def test_workspace_path_mapping_covers_new_roots_and_memory(tmp_path):
    root = tmp_path / "user-data"
    source_root = tmp_path / "projects" / "p1"
    (source_root / "sub").mkdir(parents=True)
    (root / "memory").mkdir(parents=True)
    (root / "tool-results").mkdir(parents=True)
    prepare_project_mount(root, source_root, "p1")
    assert current_project_mount(root) is not None

    mapping = WorkspacePathMapping(workspace_root=str(root), runtime_skills_dir=None)
    physical_project_file = str(source_root / "sub" / "a.yaml")
    assert mapping.mask(physical_project_file) == "/mnt/user-data/project/sub/a.yaml"
    assert mapping.translate("/mnt/user-data/project/sub/a.yaml") == str(
        (root / "project" / "sub" / "a.yaml").resolve()
    )

    physical_result_file = str(root / "tool-results" / "x.json")
    assert mapping.mask(physical_result_file) == "/mnt/user-data/tool-results/x.json"
    assert mapping.translate("/mnt/user-data/tool-results/x.json") == str(root / "tool-results" / "x.json")

    physical_memory_file = str(root / "memory" / "note.md")
    assert mapping.mask(physical_memory_file) == "/mnt/user-data/memory/note.md"
    assert mapping.translate("/mnt/user-data/memory/note.md") == str(root / "memory" / "note.md")


@pytest.mark.parametrize(
    "command_args,cwd,expect_blocked",
    [
        (["set", "制度.docx", "/body"], "/mnt/user-data/project", True),
        (["set", "/mnt/user-data/project/制度.docx", "/body"], "/mnt/user-data/workspace", True),
        (["set", "a.docx", "/body"], "/mnt/user-data/tool-results", True),
        (["set", "/mnt/user-data/tool-results/a.docx", "/body"], "/mnt/user-data/workspace", True),
        (["view", "/mnt/user-data/project/制度.docx"], "/mnt/user-data/workspace", False),
        (["set", "/mnt/user-data/workspace/副本.docx", "/body"], "/mnt/user-data/workspace", False),
    ],
)
def test_officecli_readonly_guard_covers_project_and_tool_results(command_args, cwd, expect_blocked):
    command = parse_officecli_args(command_args)
    if expect_blocked:
        with pytest.raises(ValueError, match="只读|项目只读"):
            _guard_uploads_readonly(command, cwd)
    else:
        _guard_uploads_readonly(command, cwd)
