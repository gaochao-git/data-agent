"""工作区运行时执行链路测试：路径校验、本地 bash 边界、路径映射与 rg 解析。"""

import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

from apps.agent_app.agent_core.tools import bash_run
from apps.agent_app.agent_core.workspace import (
    workspace_sandbox_api as we_api,
)
from apps.agent_app.agent_core.workspace.runtime import (
    ConversationWorkspaceRuntime,
    _absolute_command_path_tokens,
)
from apps.agent_app.agent_core.workspace.runtime_skill_snapshot import runtime_skills_snapshot_dir_from_workspace
from apps.agent_app.agent_core.workspace.workspace_change_tracking import (
    _mutable_application_manifest,
)
from apps.agent_app.agent_core.workspace.workspace_path_policy import (
    USER_DATA_VIRTUAL_ROOT,
)
from apps.agent_app.agent_service.workspace.conversation_workspace import (
    WorkspacePathMapping,
)


def _workspace_root(tmp_path: Path) -> Path:
    # 本用例直接手工搭目录传 workspace_root，不经 ensure_conversation_workspace，日期层不参与。
    # 下方的 runtime-skills 是夹具自建的模拟快照目录（显式传入 runtime_skills_dir），
    # 不是生产路径；生产快照按用户共享于 threads/<uid>/runtime/skills。
    root = tmp_path / "chat-data" / "threads" / "user_a" / "conv_a" / "user-data"
    for name in ("workspace", "outputs", "uploads"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root.parent / "runtime-skills").mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture(autouse=True)
def _disable_bash_kill_switch(monkeypatch):
    """bash_run_in_sandbox 的总闸（CHAT_DATA_BASH_ENABLE 默认 false 禁用）默认拒绝一切执行；
    本文件测的是执行/路径校验机制本身，统一绕过总闸（总闸行为在 test_bash_run.py 覆盖）。"""
    monkeypatch.setattr(bash_run, "BASH_RUN_ENABLED", True)


def test_validate_workspace_backend_requires_absolute_chat_data_home(tmp_path, monkeypatch):
    workspace_root = tmp_path / "threads" / "user_a" / "conv_a" / "user-data"
    workspace_root.mkdir(parents=True)
    monkeypatch.setattr(we_api, "CHAT_DATA_HOME", "uploads/chat_data")
    with pytest.raises(ValueError, match="绝对路径"):
        we_api._validate_workspace_backend_config(str(workspace_root))

    monkeypatch.setattr(we_api, "CHAT_DATA_HOME", str(tmp_path))
    we_api._validate_workspace_backend_config(str(workspace_root))


def test_bash_path_validation_allows_officecli_dom_selectors():
    command = "officecli get '/mnt/user-data/workspace/报告.docx' /body/p[1] --depth 2 --json"
    assert _absolute_command_path_tokens(command) == ["/mnt/user-data/workspace/报告.docx"]
    assert _absolute_command_path_tokens(
        "officecli get '/mnt/user-data/workspace/销售.xlsx' '/Sheet1/A1:D20' --json"
    ) == ["/mnt/user-data/workspace/销售.xlsx"]
    assert _absolute_command_path_tokens(
        "officecli add '/mnt/user-data/workspace/报告.docx' /body --type paragraph"
    ) == ["/mnt/user-data/workspace/报告.docx"]


def test_bash_path_validation_still_rejects_real_absolute_paths():
    assert _absolute_command_path_tokens("cat /etc/passwd") == ["/etc/passwd"]


def test_local_bash_is_disabled_for_loaded_skill_path(tmp_path, monkeypatch):
    # 运行域技能直接来自本会话快照目录，不再经 register_runtime_skill 逐条登记。
    monkeypatch.setattr("utils.storage_paths.THREADS_DIR", tmp_path / "threads")
    workspace_root = _workspace_root(tmp_path)
    skill_dir = runtime_skills_snapshot_dir_from_workspace(str(workspace_root)) / "data-analyzing"
    references = skill_dir / "references"
    references.mkdir(parents=True)
    (references / "guide.md").write_text("guide text\n", encoding="utf-8")
    runtime = ConversationWorkspaceRuntime(
        workspace_root=str(workspace_root),
        user_id="user_a",
        backend="local",
    )
    assert (runtime.runtime_skills_dir / "data-analyzing").is_dir()

    result = asyncio.run(
        bash_run.run_bash_command(
            command="cat /mnt/skills/data-analyzing/references/guide.md",
            cwd="/mnt/user-data/workspace",
            workspace_runtime=runtime,
        )
    )

    assert result["success"] is False
    assert result["disabled"] is True
    assert "sandbox" in result["message"]
    assert result["stdout"] == ""


def test_local_bash_is_disabled_for_hidden_tool_result(tmp_path):
    workspace_root = _workspace_root(tmp_path)
    result_file = workspace_root / "workspace" / ".system" / "tool-result" / "result_1.json"
    result_file.parent.mkdir(parents=True)
    result_file.write_text('{"rows":[1]}', encoding="utf-8")
    runtime = ConversationWorkspaceRuntime(
        workspace_root=str(workspace_root),
        user_id="user_a",
        backend="local",
    )

    result = asyncio.run(
        bash_run.run_bash_command(
            command="cat /mnt/user-data/workspace/.system/tool-result/result_1.json",
            workspace_runtime=runtime,
        )
    )

    assert result["success"] is False
    assert result["disabled"] is True
    assert "sandbox" in result["message"]
    assert result["stdout"] == ""


def test_mutable_application_manifest_excludes_hidden_results_and_semantic_models(tmp_path):
    workspace_root = _workspace_root(tmp_path)
    (workspace_root / "workspace" / "report.txt").write_text("report", encoding="utf-8")
    (workspace_root / "workspace" / ".system" / "semantic").mkdir(parents=True)
    (workspace_root / "workspace" / ".system" / "semantic" / "model.yaml").write_text("model", encoding="utf-8")
    (workspace_root / "workspace" / ".system" / "tool-result").mkdir(parents=True)
    (workspace_root / "workspace" / ".system" / "tool-result" / "result.json").write_text("result", encoding="utf-8")

    manifest = _mutable_application_manifest(workspace_root)

    assert set(manifest) == {"workspace/report.txt"}


def test_workspace_change_tracking_outputs_visible_paths():
    from apps.agent_app.agent_core.workspace.workspace_change_tracking import (
        diff_mutable_manifests,
    )

    assert diff_mutable_manifests(None, {}) == {
        "created": [],
        "updated": [],
        "deleted": [],
        "truncated": False,
    }
    diff = diff_mutable_manifests(
        {"workspace/a.txt": (1, 1, "a"), "workspace/gone.txt": (1, 1, "b")},
        {"workspace/a.txt": (1, 2, "c"), "workspace/new.txt": (1, 1, "d")},
    )
    assert diff == {
        "created": [f"{USER_DATA_VIRTUAL_ROOT}/workspace/new.txt"],
        "updated": [f"{USER_DATA_VIRTUAL_ROOT}/workspace/a.txt"],
        "deleted": [f"{USER_DATA_VIRTUAL_ROOT}/workspace/gone.txt"],
        "truncated": False,
    }


def test_workspace_change_tracking_skips_invalid_roots_and_caps_lists(tmp_path):
    from apps.agent_app.agent_core.workspace.workspace_change_tracking import (
        OBSERVED_CHANGES_LIST_LIMIT,
        _iter_application_files,
        diff_mutable_manifests,
    )

    assert _iter_application_files(tmp_path / "missing") == []
    symlink_root = tmp_path / "linked"
    symlink_root.symlink_to(tmp_path, target_is_directory=True)
    assert _iter_application_files(symlink_root) == []

    created = {f"workspace/f{index:03d}.txt": (1, 1, "x") for index in range(OBSERVED_CHANGES_LIST_LIMIT + 2)}
    diff = diff_mutable_manifests({}, created)
    assert diff["truncated"] is True
    assert len(diff["created"]) == OBSERVED_CHANGES_LIST_LIMIT
    assert all(path.startswith(f"{USER_DATA_VIRTUAL_ROOT}/workspace/") for path in diff["created"])


# ---------------------------------------------------------------------------
# WorkspacePathMapping 回归测试
# 历史 bug：裸别名 /uploads 会误匹配物理根内部的 server/uploads 段，导致路径
# 自引用反复展开（指数膨胀）；且正则里 [\w] 写成双反斜杠使 \w 失效，导致
# user-data/workspace 也被别名误改。以下用例钉死 translate 正确行为，并覆盖
# 反向 mask（输出遮蔽）与技能路径翻译。
# ---------------------------------------------------------------------------

_CLEAN_ROOT = "/tmp/fxcjg_test_data/threads/u1/conv_a/user-data"  # 不含 /mnt/user-data/
_BAD_ROOT = "/tmp/fxcjg_test_data/mnt/user-data/uploads/threads/u1/conv_a/user-data"


def _translate(cmd: str) -> str:
    return WorkspacePathMapping(workspace_root=_CLEAN_ROOT).translate(cmd)


def test_path_mapping_clean_config_no_explosion():
    out = _translate("ls -la /mnt/user-data/workspace")
    assert out == f"ls -la {_CLEAN_ROOT}/workspace"
    assert "/mnt/user-data/" not in out
    assert len(out) < 400


def test_path_mapping_bare_alias_translated():
    assert _translate("cd /workspace && ls -la") == f"cd {_CLEAN_ROOT}/workspace && ls -la"


def test_path_mapping_mid_command_translated():
    assert _translate("cd /workspace && pwd") == f"cd {_CLEAN_ROOT}/workspace && pwd"


def test_path_mapping_subdir_preserved():
    assert _translate("cat /workspace/sub/x.py") == f"cat {_CLEAN_ROOT}/workspace/sub/x.py"


def test_path_mapping_outputs_and_uploads():
    assert _translate("ls /mnt/user-data/outputs") == f"ls {_CLEAN_ROOT}/outputs"
    assert _translate("ls /mnt/user-data/uploads") == f"ls {_CLEAN_ROOT}/uploads"


def test_path_mapping_plain_command_untouched():
    assert _translate("echo hello && pwd") == "echo hello && pwd"


def test_path_mapping_no_partial_match():
    # /workspaceX 不应被当成 /workspace 别名误吞
    assert _translate("ls /mnt/user-data/workspaceX") == "ls /mnt/user-data/workspaceX"


def test_path_mapping_bad_root_raises():
    with pytest.raises(ValueError, match="配置异常"):
        WorkspacePathMapping(workspace_root=_BAD_ROOT)


def test_path_mapping_mask_restores_virtual_paths():
    mapping = WorkspacePathMapping(workspace_root=_CLEAN_ROOT)
    assert mapping.mask(f"pwd -> {_CLEAN_ROOT}/workspace/sub/x.py") == "pwd -> /mnt/user-data/workspace/sub/x.py"
    assert mapping.mask(f"ls {_CLEAN_ROOT}/outputs") == "ls /mnt/user-data/outputs"
    assert mapping.mask(f"ls {_CLEAN_ROOT}/uploads") == "ls /mnt/user-data/uploads"


def test_path_mapping_skill_translate_and_mask_roundtrip(tmp_path):
    # 运行域技能：本会话快照目录/<name> <-> 扁平虚拟 /mnt/skills/<name>。
    snapshot_dir = tmp_path / "skills-snapshot" / "data-analyzing"
    snapshot_dir.mkdir(parents=True)
    mapping = WorkspacePathMapping(workspace_root=_CLEAN_ROOT, runtime_skills_dir=snapshot_dir.parent)
    cmd = "cat /mnt/skills/data-analyzing/references/guide.md"
    translated = mapping.translate(cmd)
    assert translated == f"cat {snapshot_dir}/references/guide.md"
    # 反向遮蔽后应还原为原始虚拟路径
    assert mapping.mask(translated) == cmd


def _rg_match_line(file_path: str, text: str, line_no: int) -> str:
    """Build a single rg --json match line for testing."""
    import json

    return json.dumps(
        {
            "type": "match",
            "data": {
                "path": {"text": file_path},
                "lines": {"text": text + "\n"},
                "line_number": line_no,
                "absolute_offset": 0,
                "submatches": [{"match": {"text": "keyword"}}],
            },
        }
    )


def test_parse_rg_output_single_file_target():
    """file_grep on a single file must not discard matches.

    Regression: parse_rg_output stripped a ``target + '/'`` prefix from
    each match path.  When target was a file (not a directory) the prefix
    had a trailing slash that rg's path.text never includes, so every
    match was silently filtered out.
    """
    from apps.agent_app.agent_core.workspace.workspace_search import parse_rg_output

    target = "/mnt/user-data/outputs/dashboard.dashboard.json"
    stdout = _rg_match_line(target, '{"metric": "订单数量"}', 1)
    matches, has_more = parse_rg_output(stdout, target, max_results=200, max_chars=50000)
    assert len(matches) == 1
    assert matches[0]["file"] == ""
    assert matches[0]["line_number"] == 1
    assert "订单数量" in matches[0]["content"]
    assert not has_more


def test_parse_rg_output_directory_target():
    """file_grep on a directory still strips the prefix correctly."""
    from apps.agent_app.agent_core.workspace.workspace_search import parse_rg_output

    target = "/mnt/user-data/outputs"
    file_path = f"{target}/dashboard.dashboard.json"
    stdout = _rg_match_line(file_path, '{"metric": "销售额"}', 3)
    matches, has_more = parse_rg_output(stdout, target, max_results=200, max_chars=50000)
    assert len(matches) == 1
    assert matches[0]["file"] == "dashboard.dashboard.json"
    assert matches[0]["line_number"] == 3
    assert "销售额" in matches[0]["content"]
