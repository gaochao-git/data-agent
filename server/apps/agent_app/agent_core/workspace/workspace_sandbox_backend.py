"""ChatData 会话工作区 sandbox 后端：共享存储 + 一次性 OpenSandbox 执行器。

标准用法（与 local 后端同一份文件真源）：
- 文件读写/列目录/搜索/产物加载直接走 ``LocalWorkspaceBackend``：文件真源在
  应用侧共享存储 ``CHAT_DATA_HOME``，不再是远端沙箱文件系统副本。
- 只有 ``bash_run_in_sandbox`` 通过 ``execution_sandbox`` 创建一次性沙箱执行：Host 卷直接挂载
  当前会话 ``user-data`` 及只读上下文，执行结束即销毁；不缓存沙箱、不续期、不做两端同步。
- ``officecli_run`` 与 Office HTML 预览继承本地实现，在应用节点用宿主机 ``officecli``
  执行，不再为单次结构化文件操作创建沙箱。
"""

from __future__ import annotations

import asyncio
import shlex
from dataclasses import dataclass
from typing import Any

from utils.skill_paths import SKILLS_VIRTUAL_ROOT

from .runtime import ConversationWorkspaceRuntime, resolve_workspace_path
from .workspace_change_tracking import capture_mutable_manifest
from .workspace_local_backend import LocalWorkspaceBackend
from .workspace_path_policy import WORKSPACE_PATH_POLICY
from .workspace_project_mount import current_project_mount
from .workspace_sandbox_api import OPENSANDBOX_BACKEND, execution_sandbox


def _timed_out(stderr: str) -> bool:
    lowered = str(stderr or "").lower()
    return "timeout" in lowered or "timed out" in lowered


def _is_under(path: str, root: str) -> bool:
    return path == root or path.startswith(f"{root}/")


async def _resolve_sandbox_cwd(
    runtime: ConversationWorkspaceRuntime,
    raw_cwd: str | None,
) -> str:
    """把模型 cwd 解析为沙箱内可见路径，并校验宿主侧真实边界。"""
    value = str(raw_cwd or "/mnt/user-data/workspace").strip()
    # 目录尾斜杠是 bash 常见写法，先归一化再交给严格规范路径策略。
    if value != "/":
        value = value.rstrip("/") or "/"
    if value.startswith(f"{SKILLS_VIRTUAL_ROOT}/"):
        await runtime.resolve_readonly_skill_path_async(value)
        return WORKSPACE_PATH_POLICY.to_sandbox_path(WORKSPACE_PATH_POLICY.parse(value))
    project = current_project_mount(runtime.workspace_root)
    if project is not None and _is_under(value, project.virtual_root):
        # 项目目录在沙箱里是只读 bind mount，可读不可写，允许作为 bash 的 cwd。
        WORKSPACE_PATH_POLICY.parse(value)
        return value
    resolve_workspace_path(runtime.workspace_root, value)
    return WORKSPACE_PATH_POLICY.to_sandbox_path(WORKSPACE_PATH_POLICY.parse(value))


@dataclass
class SandboxWorkspaceBackend(LocalWorkspaceBackend):
    """共享存储真源 + bash 一次性沙箱执行；其余能力沿用 local 实现。"""

    name: str = "sandbox"

    async def run_bash(
        self,
        runtime: ConversationWorkspaceRuntime,
        *,
        command: str,
        cwd: str | None,
        timeout_seconds: int,
    ) -> dict[str, Any]:
        visible_cwd = await _resolve_sandbox_cwd(runtime, cwd)
        inner = f"cd {shlex.quote(visible_cwd)} && {command}"
        manifest_before = await asyncio.to_thread(capture_mutable_manifest, runtime.workspace_root)
        async with execution_sandbox(runtime) as sandbox:
            exit_code, stdout, stderr = await sandbox.run_command(
                command=f"bash -o pipefail -lc {shlex.quote(inner)}",
                timeout_seconds=timeout_seconds,
            )
            sandbox_id = sandbox.sandbox_id
        return {
            "backend": OPENSANDBOX_BACKEND,
            "sandbox_id": sandbox_id,
            "cwd": visible_cwd,
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "timed_out": _timed_out(stderr),
            "changed_files": await self._observed_changes(runtime, manifest_before),
        }


__all__ = ["SandboxWorkspaceBackend"]
