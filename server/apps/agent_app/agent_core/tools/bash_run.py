"""ChatData Bash tool for OpenSandbox workspaces; local backend is always refused."""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from apps.agent_app.agent_core.runtime_config import read_bool_env
from apps.agent_app.agent_core.workspace.runtime import ConversationWorkspaceRuntime
from apps.agent_app.agent_core.workspace.workspace_sandbox_api import truncate_output

from .common import tool_result_payload

DEFAULT_TIMEOUT_SECONDS = 20
MAX_TIMEOUT_SECONDS = 120

# ============================================================================
# Bash 执行总闸（由环境变量 CHAT_DATA_BASH_ENABLE 控制，默认 false 禁用）。
# 产品决定生产环境不开放 bash：只有总闸开启且当前会话为 sandbox 后端时才支持。
# 装配阶段会据此把 bash_run_in_sandbox 从模型工具面隐藏（不支持就看不到）；执行入口
# 仍保留同口径硬闸，防止直接构造或历史消息绕过装配过滤。
# 恢复执行须显式配置 CHAT_DATA_BASH_ENABLE=true 并仅使用 sandbox 后端；
# 非法取值由 read_bool_env 启动即报错。
# ============================================================================
BASH_RUN_ENABLED = read_bool_env("CHAT_DATA_BASH_ENABLE", False)


def _is_sandbox_backend(workspace_runtime: object | None) -> bool:
    backend_name = str(getattr(workspace_runtime, "backend_name", "") or "").strip().lower()
    return backend_name == "sandbox"


def bash_run_available(workspace_runtime: object | None) -> bool:
    """当前环境与会话后端是否支持 bash_run_in_sandbox（装配期动态隐藏与执行入口共用口径）。"""
    return bool(BASH_RUN_ENABLED and _is_sandbox_backend(workspace_runtime))


BASH_RUN_DISABLED_MESSAGE = (
    "bash 执行功能已在服务端禁用，本次未执行任何命令。"
    "请直接告知用户该功能当前不可用；不要重试，也不要尝试用其他工具间接执行命令。"
)

BASH_RUN_SANDBOX_ONLY_MESSAGE = (
    "bash 执行仅在 sandbox 工作区后端可用，当前会话处于非 sandbox 后端，本次未执行任何命令。"
    "请直接告知用户该功能当前不可用；不要重试，也不要尝试用其他工具间接执行命令。"
)


def _disabled_payload(
    command: str,
    *,
    message: str = BASH_RUN_DISABLED_MESSAGE,
    next_required_action: str = "告知用户 bash 执行功能已被禁用；不要重试，也不要寻找替代执行途径。",
) -> dict:
    """禁用态（总闸未开启或非 sandbox 后端）的统一返回结构：主体字段与执行结果同形，但没有 execution_note。"""
    return {
        "success": False,
        "disabled": True,
        "backend": "disabled",
        "sandbox_id": None,
        "cwd": None,
        "command": str(command or ""),
        "exit_code": None,
        "timed_out": False,
        "timeout_seconds": 0,
        "stdout": "",
        "stderr": "",
        "stdout_truncated": False,
        "stderr_truncated": False,
        "message": message,
        "next_required_action": next_required_action,
    }


def _validate_command(command: str) -> str:
    value = str(command or "").strip()
    if not value:
        raise ValueError("command is required")
    if "\x00" in value:
        raise ValueError("command 不能包含空字节")
    lowered = value.lower()
    blocked_tokens = (" nohup ", " setsid ", " disown", " systemctl ", " service ", " sudo ", " su ")
    padded = f" {lowered} "
    if any(token in padded for token in blocked_tokens) or lowered.endswith("&"):
        raise ValueError("bash_run_in_sandbox 不支持后台进程、提权命令或服务管理命令")
    return value


async def run_bash_command(
    *,
    command: str,
    cwd: str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    workspace_runtime: ConversationWorkspaceRuntime,
) -> dict:
    """在当前工作区执行受限 Bash 命令。"""
    # 总闸（默认关闭禁用）：未显式启用时优先于一切运行选项，命中时不做任何校验、不触达命令
    if not bash_run_available(workspace_runtime):
        if not BASH_RUN_ENABLED:
            return _disabled_payload(command)
        # 后端绑定硬闸：local 后端下 bash 就是应用宿主进程，命令字符串校验可被脚本、相对路径、
        # 解释执行等方式绕过，无法真正限制读写范围。因此仅 sandbox 后端允许执行：项目、技能、
        # uploads、project、tool-results 均为只读 bind mount，写入由内核拒绝。
        return _disabled_payload(
            command,
            message=BASH_RUN_SANDBOX_ONLY_MESSAGE,
            next_required_action="告知用户 bash 仅在 sandbox 工作区后端可用；本次未执行任何命令，不要重试。",
        )
    safe_command = _validate_command(command)
    try:
        requested_timeout = int(timeout_seconds)
    except (TypeError, ValueError):
        requested_timeout = DEFAULT_TIMEOUT_SECONDS
    # 0/负数按非法输入 clamp 到下限 1，而不是被 or 当成"未提供"落到默认值。
    timeout = max(1, min(requested_timeout, MAX_TIMEOUT_SECONDS))
    execution = await workspace_runtime.run_bash(command=safe_command, cwd=cwd, timeout_seconds=timeout)
    stdout, stdout_truncated = truncate_output(str(execution["stdout"]))
    stderr, stderr_truncated = truncate_output(str(execution["stderr"]))
    success = (int(execution["exit_code"]) == 0) and not bool(execution["timed_out"])
    return {
        "success": success,
        "backend": execution["backend"],
        "sandbox_id": execution["sandbox_id"],
        "execution_note": "本次命令在沙箱中执行，未在应用宿主机执行。",
        "cwd": execution["cwd"],
        "command": safe_command,
        "exit_code": execution["exit_code"],
        "timed_out": execution["timed_out"],
        "timeout_seconds": timeout,
        "stdout": stdout,
        "stderr": stderr,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
        # 间接写入变更归因（manifest 前后对比）：created/updated/deleted + truncated。
        # 让模型与前端都能看到命令实际落盘了哪些文件，不再只靠手动刷新兜底。
        "changed_files": execution.get("changed_files"),
        "next_required_action": (
            "如果命令生成了 workspace 中间产物，请校验后复制或写入 outputs，并使用 .chart.json / .dashboard.json 等产物后缀。"
            if success
            else "修复命令、脚本或输入文件后重新执行。"
        ),
    }


def create_bash_run_tool(workspace_runtime: ConversationWorkspaceRuntime) -> BaseTool:
    @tool("bash_run_in_sandbox", parse_docstring=True)
    async def bash_run_in_sandbox(
        command: str,
        cwd: str = "/mnt/user-data/workspace",
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        intent: str = "",
    ) -> str:
        """在一次性沙箱的当前会话工作区执行非交互命令，可用于 ls/find/python3/node/bash 等。

        command 必须是短生命周期非交互命令：不支持后台进程、服务管理或提权命令。

        Args:
            command: 要执行的非交互命令字符串。
            cwd: 工作目录，必须是规范形式路径：/mnt/user-data/workspace、/mnt/user-data/outputs、/mnt/user-data/uploads 或已加载的只读 /mnt/skills/<技能名>/...；默认 /mnt/user-data/workspace。
            timeout_seconds: 命令超时秒数。
            intent: 一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示。
        """
        payload = await run_bash_command(
            command=command,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            workspace_runtime=workspace_runtime,
        )
        return tool_result_payload("bash_run_in_sandbox", payload)

    return bash_run_in_sandbox
