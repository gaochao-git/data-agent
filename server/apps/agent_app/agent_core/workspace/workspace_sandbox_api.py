"""OpenSandbox 一次性执行器：配置、Host 卷挂载、命令执行与清理。

标准用法约定：
- 文件唯一真源在应用侧共享存储（``CHAT_DATA_HOME``），沙箱不再通过 Files API
  上传/下载整棵工作区；创建时用 Host 卷挂载当前会话的 ``user-data``（ro 根）、
  ``workspace`` / ``outputs`` / ``memory``（rw）、``workspace/.system``（ro）、
  ``uploads``（ro）、项目源目录（ro）与技能快照（ro）。
- 沙箱是一次性执行环境：每次操作创建、执行、销毁，不缓存会话、不续期、不做
  两端文件同步；命令写入直接从共享存储对宿主可见。
- 控制面与数据面：SDK 直连沙箱数据面，不再启用已弃用的 server proxy 通道。
"""

from __future__ import annotations

import asyncio
import os
import shutil
import stat
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx

from utils.crypto import decrypt_env_value
from utils.logger import get_logger
from utils.skill_paths import SKILLS_VIRTUAL_ROOT
from utils.storage_paths import CHAT_DATA_HOME, assert_workspace_root
from utils.upload_storage_crypto import encryption_enabled, is_encrypted_file, read_plaintext_bytes
from utils.workspace_system_paths import TOOL_RESULT_DIR_NAME, project_virtual_root

from ..tool_execution_timing import mark_tool_execution_started
from .officecli_adapter import OFFICECLI_NO_AUTO_RESIDENT_ENV
from .workspace_project_mount import current_project_mount

logger = get_logger(__name__)

OPENSANDBOX_BACKEND = "opensandbox"
MAX_OUTPUT_CHARS = 12000
_DEFAULT_SANDBOX_LIFETIME_SECONDS = 900


def _import_opensandbox_sdk() -> tuple[Any, Any, Any, Any]:
    try:
        from opensandbox import Sandbox
        from opensandbox.config import ConnectionConfig
        from opensandbox.models.execd import RunCommandOpts
        from opensandbox.models.sandboxes import NetworkPolicy, NetworkRule
    except ImportError as exc:
        raise ValueError("OpenSandbox Python SDK 未安装或版本过旧，请升级 `opensandbox`") from exc
    return Sandbox, ConnectionConfig, RunCommandOpts, (NetworkPolicy, NetworkRule)


def _import_sandbox_mount_models() -> tuple[Any, Any]:
    try:
        from opensandbox.models.sandboxes import Host, Volume
    except ImportError as exc:
        raise ValueError("当前 OpenSandbox SDK 不支持 Host Volume 挂载，请升级 `opensandbox`") from exc
    return Host, Volume


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = str(os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        logger.warning("OpenSandbox 配置不是合法整数: %s=%r，使用默认值 %s", name, raw, default)
        return default


def read_sandbox_lifetime_seconds() -> int:
    """单个沙箱实例存活时间上限（秒）。一次性执行器创建后即用即毁。"""
    return _env_int("OPENSANDBOX_TIMEOUT_SECONDS", _DEFAULT_SANDBOX_LIFETIME_SECONDS)


def _command_identity() -> tuple[int, int]:
    """命令进程 uid/gid：默认跟随应用进程，使共享存储写入属主与应用一致。"""
    return (
        _env_int("OPENSANDBOX_COMMAND_UID", os.getuid(), minimum=0),
        _env_int("OPENSANDBOX_COMMAND_GID", os.getgid(), minimum=0),
    )


def _connection_config(request_timeout_seconds: int) -> Any:
    _, ConnectionConfig, _, _ = _import_opensandbox_sdk()
    sandbox_url = str(os.getenv("OPENSANDBOX_URL") or "").strip()
    if not sandbox_url:
        raise ValueError("未配置 OPENSANDBOX_URL，无法创建 OpenSandbox")
    return ConnectionConfig(
        domain=sandbox_url,
        api_key=decrypt_env_value("OPENSANDBOX_API_KEY") or None,
        request_timeout=timedelta(seconds=max(1, request_timeout_seconds)),
    )


def _network_default_action() -> str | None:
    raw = str(os.getenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION") or "deny").strip().lower()
    if raw in {"allow", "deny"}:
        return raw
    logger.warning("OpenSandbox 网络默认策略配置非法: OPENSANDBOX_NETWORK_DEFAULT_ACTION=%r，使用 deny", raw)
    return "deny"


def _network_allow_targets() -> list[str]:
    raw = str(os.getenv("OPENSANDBOX_NETWORK_ALLOW_TARGETS") or "")
    targets: list[str] = []
    seen: set[str] = set()
    for part in raw.replace("\n", ",").split(","):
        target = part.strip()
        if not target or target in seen:
            continue
        seen.add(target)
        targets.append(target)
    return targets


def _build_network_policy() -> Any | None:
    action = _network_default_action()
    if action == "allow":
        return None
    _, _, _, models = _import_opensandbox_sdk()
    NetworkPolicy, NetworkRule = models
    allow_targets = _network_allow_targets()
    egress_rules = [NetworkRule(action="allow", target=target) for target in allow_targets] or None
    return NetworkPolicy(defaultAction=action, egress=egress_rules)


def _validate_workspace_backend_config(workspace_root: str) -> Path:
    raw_home = str(CHAT_DATA_HOME or "").strip()
    if not Path(raw_home).expanduser().is_absolute():
        raise ValueError("sandbox 模式下 CHAT_DATA_HOME 必须为绝对路径")
    return assert_workspace_root(
        workspace_root,
        chat_data_home=raw_home,
        require_user_data_name=True,
    )


def _host_volume(
    *,
    name: str,
    host_path: Path,
    mount_path: str,
    read_only: bool,
) -> Any:
    Host, Volume = _import_sandbox_mount_models()
    return Volume(
        name=name,
        host=Host(path=str(host_path)),
        mountPath=mount_path,
        readOnly=read_only,
    )


def _has_encrypted_upload(uploads_root: Path) -> bool:
    """uploads 内是否存在密文上传（跳过符号链接与非常规文件）。"""
    for current, dirs, names in os.walk(uploads_root, followlinks=False):
        current_path = Path(current)
        dirs[:] = [name for name in dirs if not (current_path / name).is_symlink()]
        for name in names:
            source = current_path / name
            if not source.is_symlink() and source.is_file() and is_encrypted_file(source):
                return True
    return False


def _copy_uploads_as_plaintext(uploads_root: Path, view: Path) -> None:
    """把 uploads 按原目录结构复制到明文视图（保留空目录与文件 mode）。"""
    for current, dirs, names in os.walk(uploads_root, followlinks=False):
        current_path = Path(current)
        dirs[:] = [name for name in dirs if not (current_path / name).is_symlink()]
        target_dir = view / current_path.relative_to(uploads_root)
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in names:
            source = current_path / name
            if source.is_symlink() or not source.is_file():
                continue
            target = target_dir / name
            target.write_bytes(read_plaintext_bytes(source))
            target.chmod(stat.S_IMODE(source.stat().st_mode))


def _build_plaintext_uploads_view(workspace_root: Path) -> Path | None:
    """启用上传加密时，为沙箱生成只读明文的 uploads 临时视图。

    加密文件的唯一持久真源仍是原 uploads 目录；这里只是让 bash 的路径语义与
    file_read 一致（读取明文），视图在本次沙箱关闭后删除。未启用加密或
    没有任何密文时返回 None，保持原目录直接只读挂载。
    """
    if not encryption_enabled():
        return None
    uploads_root = workspace_root / "uploads"
    if not uploads_root.is_dir() or not _has_encrypted_upload(uploads_root):
        return None
    view = Path(tempfile.mkdtemp(prefix=".sandbox-uploads-", dir=str(workspace_root.parent)))
    try:
        _copy_uploads_as_plaintext(uploads_root, view)
    except BaseException:
        shutil.rmtree(view, ignore_errors=True)
        raise
    return view


def _cleanup_sandbox_temp_paths(paths: list[Path]) -> None:
    for path in paths:
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            continue
        except OSError as exc:
            logger.warning("清理沙箱临时目录失败: path=%s error=%s", path, exc)


def _build_system_view(workspace_root: Path) -> Path:
    """创建空白的 ``.system`` 只读视图目录。

    宿主 ``workspace/.system`` 里包含指向项目源的符号链接（供本地文件工具使用），
    直接把它挂进沙箱后，嵌套的项目 bind mount 目标会被 Docker 解析成宿主机绝对路径，
    导致容器根目录泄漏 ``/Users/...`` 路径。这里用临时空目录作为只读视图，内部只
    创建 ``tool-result`` 与当前项目目录两个真实挂载点，项目源以独立只读卷挂入。
    """
    view = Path(tempfile.mkdtemp(prefix=".sandbox-system-", dir=str(workspace_root.parent)))
    view.chmod(0o755)
    return view


def _execution_volumes(
    runtime: Any,
    *,
    uploads_source: Path | None = None,
    system_view: Path | None = None,
) -> list[Any]:
    """构建当前会话的一次性 Host 卷集合（只暴露本会话目录与只读上下文）。"""
    workspace_root = _validate_workspace_backend_config(runtime.workspace_root)
    if system_view is None:
        system_view = _build_system_view(workspace_root)
    volumes = [
        _host_volume(
            name="user-data",
            host_path=workspace_root,
            mount_path="/mnt/user-data",
            # 根只读用于提供挂载点；可写面只开放下面三个白名单子目录，
            # 避免 bash 越过 workspace 路径策略写到 user-data 顶层的内部文件。
            read_only=True,
        )
    ]
    for directory_name in ("workspace", "outputs", "memory"):
        directory = workspace_root / directory_name
        directory.mkdir(parents=True, exist_ok=True)
        volumes.append(
            _host_volume(
                name=f"{directory_name}-rw",
                host_path=directory,
                mount_path=f"/mnt/user-data/{directory_name}",
                read_only=False,
            )
        )
    system_root = workspace_root / "workspace" / ".system"
    tool_result_root = system_root / TOOL_RESULT_DIR_NAME
    tool_result_root.mkdir(parents=True, exist_ok=True)
    (system_view / TOOL_RESULT_DIR_NAME).mkdir(parents=True, exist_ok=True)
    volumes.append(
        _host_volume(
            name="system-readonly",
            host_path=system_view,
            mount_path="/mnt/user-data/workspace/.system",
            read_only=True,
        )
    )
    volumes.append(
        _host_volume(
            name="tool-result-readonly",
            host_path=tool_result_root,
            mount_path=f"/mnt/user-data/workspace/.system/{TOOL_RESULT_DIR_NAME}",
            read_only=True,
        )
    )
    project = current_project_mount(workspace_root)
    if project is not None:
        # 嵌套挂载在 .system 之下：必须在 system-readonly 之后，覆盖视图中的空占位目录。
        # 不能把宿主 .system 直接挂进来：其中的项目映射符号链接会让 Docker 把目标
        # 解析成宿主机绝对路径并挂到容器根目录的 /Users/... 下。
        (system_view / project.project_name).mkdir(parents=True, exist_ok=True)
        volumes.append(
            _host_volume(
                name="project-context",
                host_path=project.source_root,
                mount_path=f"{project_virtual_root(project.project_name)}",
                read_only=True,
            )
        )
    uploads_root = uploads_source or workspace_root / "uploads"
    uploads_root.mkdir(parents=True, exist_ok=True)
    volumes.append(
        _host_volume(
            name="uploads-readonly",
            host_path=uploads_root,
            mount_path="/mnt/user-data/uploads",
            read_only=True,
        )
    )
    skills_dir = getattr(runtime, "runtime_skills_dir", None)
    if skills_dir is not None and Path(skills_dir).is_dir():
        volumes.append(
            _host_volume(
                name="runtime-skills",
                host_path=Path(skills_dir),
                mount_path=SKILLS_VIRTUAL_ROOT,
                read_only=True,
            )
        )
    return volumes


async def _ensure_runtime_skills(runtime: Any) -> None:
    ensure = getattr(runtime, "_ensure_snapshot_async", None)
    if callable(ensure):
        await ensure()


def _has_exception_type(exc: BaseException, expected_types: tuple[type[BaseException], ...]) -> bool:
    current: BaseException | None = exc
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        if isinstance(current, expected_types):
            return True
        visited.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _raise_sandbox_create_error(exc: Exception) -> None:
    if _has_exception_type(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        raise ValueError("OpenSandbox 服务不可达，请检查服务状态、OPENSANDBOX_URL 和网络连通性") from exc
    if _has_exception_type(exc, (httpx.TimeoutException,)):
        raise ValueError("OpenSandbox 控制面请求超时，请检查服务状态和网络质量") from exc
    raise exc


@dataclass
class ExecutionSandbox:
    """一次性 OpenSandbox 实例句柄。"""

    sandbox: Any
    sandbox_id: str
    cleanup_paths: list[Path] = field(default_factory=list)

    async def run_command(self, *, command: str, timeout_seconds: int) -> tuple[int, str, str]:
        _, _, RunCommandOpts, _ = _import_opensandbox_sdk()
        uid, gid = _command_identity()
        options = RunCommandOpts(
            timeout=timedelta(seconds=max(1, timeout_seconds)),
            uid=uid,
            gid=gid,
            # 禁用 officecli resident 自动拉起：一次性命令返回即代表写盘完成。
            envs={"HOME": "/tmp", "LANG": "C.UTF-8", "TZ": "Asia/Shanghai", **OFFICECLI_NO_AUTO_RESIDENT_ENV},
        )
        mark_tool_execution_started()
        execution = await self.sandbox.commands.run(command, opts=options)
        return await _resolve_command_output(self.sandbox, execution)

    async def close(self) -> None:
        sandbox = getattr(self, "sandbox", None)
        try:
            if sandbox is not None:
                try:
                    await sandbox.kill()
                except Exception as exc:
                    logger.warning("OpenSandbox kill 一次性沙箱失败: sandbox_id=%s error=%s", self.sandbox_id, exc)
                try:
                    await sandbox.close()
                except Exception as exc:
                    logger.warning("OpenSandbox close 一次性沙箱失败: sandbox_id=%s error=%s", self.sandbox_id, exc)
        finally:
            await asyncio.to_thread(_cleanup_sandbox_temp_paths, self.cleanup_paths)
            self.cleanup_paths.clear()


async def _resolve_command_output(sandbox: Any, execution: Any) -> tuple[int, str, str]:
    stdout = "\n".join(
        str(getattr(item, "text", ""))
        for item in getattr(getattr(execution, "logs", None), "stdout", []) or []
        if str(getattr(item, "text", ""))
    )
    stderr_parts = [
        str(getattr(item, "text", ""))
        for item in getattr(getattr(execution, "logs", None), "stderr", []) or []
        if str(getattr(item, "text", ""))
    ]
    execution_error = getattr(execution, "error", None)
    if execution_error is not None:
        error_text = ": ".join(
            part
            for part in (
                str(getattr(execution_error, "name", "")).strip(),
                str(getattr(execution_error, "value", "")).strip(),
            )
            if part
        )
        if error_text:
            stderr_parts.append(error_text)
    command_status = None
    status_lookup_error = ""
    execution_id = getattr(execution, "id", None)
    if execution_id:
        try:
            command_status = await sandbox.commands.get_command_status(execution_id)
        except Exception as exc:
            status_lookup_error = str(exc)
            logger.warning("OpenSandbox 获取 command status 失败: %s", exc, exc_info=True)
    if status_lookup_error:
        stderr_parts.append(f"OpenSandbox 未能确认命令最终退出状态，按失败处理: {status_lookup_error}")
    exit_code = getattr(command_status, "exit_code", None)
    if exit_code is None:
        exit_code = 1 if (execution_error is not None or status_lookup_error) else 0
    return int(exit_code), stdout, "\n".join(stderr_parts)


async def open_execution_sandbox(runtime: Any) -> ExecutionSandbox:
    """创建当前会话的一次性执行沙箱（调用方负责 close）。"""
    Sandbox, _, _, _ = _import_opensandbox_sdk()
    await _ensure_runtime_skills(runtime)
    workspace_root = _validate_workspace_backend_config(runtime.workspace_root)
    lifetime_seconds = read_sandbox_lifetime_seconds()
    request_timeout = _env_int("OPENSANDBOX_REQUEST_TIMEOUT_SECONDS", 10)
    ready_timeout = _env_int("OPENSANDBOX_READY_TIMEOUT_SECONDS", 60, minimum=10)
    create_timeout = _env_int(
        "OPENSANDBOX_CREATE_TIMEOUT_SECONDS",
        ready_timeout + request_timeout * 3 + 10,
        minimum=ready_timeout,
    )
    image = str(os.getenv("OPENSANDBOX_IMAGE") or "ubuntu").strip() or "ubuntu"
    uploads_source = await asyncio.to_thread(_build_plaintext_uploads_view, workspace_root)
    cleanup_paths = [uploads_source] if uploads_source is not None else []
    try:
        system_view = await asyncio.to_thread(_build_system_view, workspace_root)
        cleanup_paths.append(system_view)
        create_kwargs: dict[str, Any] = {
            "image": image,
            "timeout": timedelta(seconds=lifetime_seconds),
            "ready_timeout": timedelta(seconds=ready_timeout),
            "entrypoint": ["sleep", "infinity"],
            "connection_config": _connection_config(request_timeout),
            "metadata": {
                "managed_by": "fxcjg",
                "module": "agent_app",
                "workspace_backend": "sandbox",
                "execution_mode": "ephemeral",
            },
            "volumes": _execution_volumes(runtime, uploads_source=uploads_source, system_view=system_view),
        }
        network_policy = _build_network_policy()
        if network_policy is not None:
            create_kwargs["network_policy"] = network_policy
        try:
            sandbox = await asyncio.wait_for(Sandbox.create(**create_kwargs), timeout=create_timeout)
        except TimeoutError as exc:
            raise ValueError(f"OpenSandbox 创建超时（{create_timeout} 秒），请检查服务状态、镜像和网络连通性") from exc
        except Exception as exc:
            _raise_sandbox_create_error(exc)
    except BaseException:
        await asyncio.to_thread(_cleanup_sandbox_temp_paths, cleanup_paths)
        raise
    return ExecutionSandbox(
        sandbox=sandbox,
        sandbox_id=str(getattr(sandbox, "id", "") or ""),
        cleanup_paths=cleanup_paths,
    )


@asynccontextmanager
async def execution_sandbox(runtime: Any) -> AsyncIterator[ExecutionSandbox]:
    """一次性沙箱上下文：无论成功、失败都销毁实例。"""
    handle = await open_execution_sandbox(runtime)
    try:
        yield handle
    finally:
        await handle.close()


def truncate_output(text: str, limit: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + "\n...[truncated]", True


__all__ = [
    "ExecutionSandbox",
    "MAX_OUTPUT_CHARS",
    "OPENSANDBOX_BACKEND",
    "execution_sandbox",
    "open_execution_sandbox",
    "read_sandbox_lifetime_seconds",
    "truncate_output",
]
