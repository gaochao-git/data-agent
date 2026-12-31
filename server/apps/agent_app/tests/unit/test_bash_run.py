"""bash_run_in_sandbox 工具测试——覆盖命令校验分支、超时钳制与工具包装的成功/异常路径。"""

from __future__ import annotations

import importlib
import json

import pytest

from apps.agent_app.agent_core.tools import bash_run as bash_run_module
from apps.agent_app.agent_core.tools.bash_run import (
    MAX_TIMEOUT_SECONDS,
    _validate_command,
    create_bash_run_tool,
    run_bash_command,
)


class _FakeRuntime:
    """只实现 bash_run_in_sandbox 依赖的运行时接口，避免起真实子进程。"""

    backend_name = "sandbox"

    def __init__(self, execution: dict):
        self._execution = execution
        self.calls: list[tuple] = []

    async def run_bash(self, *, command: str, cwd, timeout_seconds: int) -> dict:
        self.calls.append(("run", command, cwd, timeout_seconds))
        return dict(self._execution)


@pytest.fixture(autouse=True)
def _disable_bash_kill_switch(monkeypatch):
    """bash_run_in_sandbox 的总闸（CHAT_DATA_BASH_ENABLE 默认 false 禁用）默认拒绝一切执行；
    本文件的机制类测试统一绕过总闸，总闸自身行为由末尾的专门用例覆盖。"""
    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", True)


def _execution(**overrides) -> dict:
    payload = {
        "backend": "local",
        "sandbox_id": None,
        "cwd": "/mnt/user-data/workspace",
        "exit_code": 0,
        "timed_out": False,
        "stdout": "hi",
        "stderr": "",
    }
    payload.update(overrides)
    return payload


def test_validate_command_strips_whitespace():
    assert _validate_command("  echo hi  ") == "echo hi"


def test_validate_command_rejects_empty():
    with pytest.raises(ValueError, match="required"):
        _validate_command("")
    with pytest.raises(ValueError, match="required"):
        _validate_command(None)


def test_validate_command_rejects_null_byte():
    with pytest.raises(ValueError, match="空字节"):
        _validate_command("echo \x00 hi")


@pytest.mark.parametrize(
    "command",
    [
        "sudo ls",
        "systemctl start nginx",
        "service nginx start",
        "su root",
        "nohup run.sh",
        "setsid run.sh",
        "run.sh disown",
    ],
)
def test_validate_command_rejects_privileged_and_service_commands(command):
    with pytest.raises(ValueError):
        _validate_command(command)


def test_validate_command_rejects_background_ampersand():
    with pytest.raises(ValueError):
        _validate_command("python3 train.py &")


@pytest.mark.asyncio
async def test_run_bash_command_success_and_timeout_clamp():
    runtime = _FakeRuntime(_execution())
    result = await run_bash_command(
        command="echo hi",
        cwd="/mnt/user-data/workspace",
        timeout_seconds=0,
        workspace_runtime=runtime,
    )
    assert result["success"] is True
    assert result["timeout_seconds"] == 1
    assert result["next_required_action"].startswith("如果命令生成了 workspace 中间产物")
    assert result["execution_note"] == "本次命令在沙箱中执行，未在应用宿主机执行。"

    runtime2 = _FakeRuntime(_execution())
    result2 = await run_bash_command(command="echo hi", timeout_seconds=9999, workspace_runtime=runtime2)
    assert result2["timeout_seconds"] == MAX_TIMEOUT_SECONDS


@pytest.mark.asyncio
async def test_run_bash_command_failure_hints_retry():
    runtime = _FakeRuntime(_execution(exit_code=1, stderr="boom"))
    result = await run_bash_command(command="false", workspace_runtime=runtime)
    assert result["success"] is False
    assert result["next_required_action"] == "修复命令、脚本或输入文件后重新执行。"

    timed_out = _FakeRuntime(_execution(exit_code=0, timed_out=True))
    result2 = await run_bash_command(command="sleep 100", workspace_runtime=timed_out)
    assert result2["success"] is False


@pytest.mark.asyncio
async def test_bash_run_tool_success(monkeypatch):
    async def _fake_run(*, command, cwd, timeout_seconds, workspace_runtime):
        return {
            "success": True,
            "backend": "local",
            "sandbox_id": None,
            "cwd": "/mnt/user-data/workspace",
            "command": command,
            "exit_code": 0,
            "timed_out": False,
            "timeout_seconds": timeout_seconds,
            "stdout": "hi",
            "stderr": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
            "next_required_action": "ok",
        }

    monkeypatch.setattr(bash_run_module, "run_bash_command", _fake_run)
    tool = create_bash_run_tool(_FakeRuntime(_execution()))
    result = await tool.ainvoke({"command": "echo hi"})
    assert result.startswith("[bash_run_in_sandbox]\n")
    payload = json.loads(result.split("\n", 1)[1])
    assert payload["success"] is True
    assert payload["exit_code"] == 0


@pytest.mark.asyncio
async def test_bash_run_tool_failure_wrapped(monkeypatch):
    async def _fake_run(*, command, cwd, timeout_seconds, workspace_runtime):
        raise RuntimeError("boom")

    monkeypatch.setattr(bash_run_module, "run_bash_command", _fake_run)
    tool = create_bash_run_tool(_FakeRuntime(_execution()))
    # 失败显式化：异常穿透由 ToolErrorMiddleware 转 status="error" 的 ToolMessage
    with pytest.raises(RuntimeError, match="boom"):
        await tool.ainvoke({"command": "echo hi"})


# ============ 环境变量总闸（CHAT_DATA_BASH_ENABLE，默认禁用） ============


def test_bash_run_disabled_reads_env_flag(monkeypatch):
    """总闸由 CHAT_DATA_BASH_ENABLE 控制：未配置默认禁用，显式 true 才放行，非法值启动即报错。"""
    monkeypatch.delenv("CHAT_DATA_BASH_ENABLE", raising=False)
    importlib.reload(bash_run_module)
    assert bash_run_module.BASH_RUN_ENABLED is False

    monkeypatch.setenv("CHAT_DATA_BASH_ENABLE", "true")
    importlib.reload(bash_run_module)
    assert bash_run_module.BASH_RUN_ENABLED is True

    monkeypatch.setenv("CHAT_DATA_BASH_ENABLE", "maybe")
    with pytest.raises(ValueError):
        importlib.reload(bash_run_module)


@pytest.mark.asyncio
async def test_kill_switch_refuses_execution_without_touching_runtime(monkeypatch):
    """总闸未开启时直接拒绝：不做命令校验、不触达命令，返回统一的禁用结构。"""
    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", False)
    runtime = _FakeRuntime(_execution())

    result = await run_bash_command(command="echo hi", workspace_runtime=runtime)

    assert result["success"] is False
    assert result["disabled"] is True
    assert "已在服务端禁用" in result["message"]
    assert result["exit_code"] is None
    assert "execution_note" not in result
    assert runtime.calls == []


@pytest.mark.asyncio
async def test_kill_switch_takes_precedence_over_command_validation(monkeypatch):
    """总闸未开启时优先于命令校验：禁用态下连违规命令也不进入校验分支（校验行为不泄露）。"""
    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", False)
    runtime = _FakeRuntime(_execution())

    result = await run_bash_command(command="sudo rm -rf /", workspace_runtime=runtime)

    assert result["disabled"] is True
    assert runtime.calls == []


@pytest.mark.asyncio
async def test_bash_run_tool_reports_disabled(monkeypatch):
    """总闸未开启时工具包装层正常返回（不抛错）：模型拿到明确结论并转告用户。"""
    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", False)
    tool = create_bash_run_tool(_FakeRuntime(_execution()))

    result = await tool.ainvoke({"command": "echo hi"})

    assert result.startswith("[bash_run_in_sandbox]\n")
    payload = json.loads(result.split("\n", 1)[1])
    assert payload["disabled"] is True
    assert "已在服务端禁用" in payload["message"]
    assert "不要重试" in payload["next_required_action"]


# ============ 后端绑定硬闸（仅 sandbox 后端允许执行） ============


@pytest.mark.parametrize("backend_name", ["local", "", None])
@pytest.mark.asyncio
async def test_non_sandbox_backend_refuses_execution_without_touching_runtime(monkeypatch, backend_name):
    """总闸开启但后端不是 sandbox 时仍拒绝：词法校验挡不住脚本，执行边界只认 sandbox。"""
    monkeypatch.setattr(bash_run_module, "BASH_RUN_ENABLED", True)
    runtime = _FakeRuntime(_execution())
    runtime.backend_name = backend_name

    result = await run_bash_command(command="echo hi", workspace_runtime=runtime)

    assert result["success"] is False
    assert result["disabled"] is True
    assert "sandbox" in result["message"]
    assert result["exit_code"] is None
    assert "execution_note" not in result
    assert runtime.calls == []


# ---------------------------------------------------------------------------
# 间接写入变更归因透传
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_bash_command_passes_through_changed_files():
    """后端产出的间接写入归因原样透传进工具 payload；后端缺省时为 None。"""
    changes = {"created": ["/mnt/user-data/outputs/x.csv"], "updated": [], "deleted": [], "truncated": False}
    runtime = _FakeRuntime(_execution(changed_files=changes))
    result = await run_bash_command(command="ls", workspace_runtime=runtime)
    assert result["changed_files"] == changes

    plain = await run_bash_command(command="ls", workspace_runtime=_FakeRuntime(_execution()))
    assert plain["changed_files"] is None
