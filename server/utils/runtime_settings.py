"""运行期配置读取端口与访问入口（跨应用共享）。

Agent 内核需要读取后台配置变量（行数限制、上传上限等），配置存储由业务侧
实现。端口下沉到公共层后，业务适配器与 Agent 内核都只依赖本模块，避免
``chat_data_app`` 直接 import ``agent_app``。
"""

from __future__ import annotations

from typing import Any, Protocol


class RuntimeSettingsPort(Protocol):
    """业务配置存储向 Agent 暴露的最小读取能力。"""

    async def get_runtime_setting(self, key: str, default: Any = None) -> Any: ...

    async def get_upload_size_limit(self) -> tuple[int, int]: ...


_provider: RuntimeSettingsPort | None = None


def register_runtime_settings(provider: RuntimeSettingsPort) -> None:
    global _provider
    _provider = provider


def _require_provider() -> RuntimeSettingsPort:
    if _provider is None:
        raise RuntimeError("运行期配置尚未装配")
    return _provider


async def get_runtime_setting(key: str, default: Any = None) -> Any:
    return await _require_provider().get_runtime_setting(key, default)


async def get_upload_size_limit() -> tuple[int, int]:
    return await _require_provider().get_upload_size_limit()


async def get_workspace_size_limit() -> tuple[int, int]:
    """单会话工作区总占用上限：返回 (MB, 字节)。"""
    size_mb = await get_runtime_setting("CHAT_DATA_WORKSPACE_MAX_MB", 100)
    return size_mb, size_mb * 1024 * 1024


__all__ = [
    "RuntimeSettingsPort",
    "get_runtime_setting",
    "get_upload_size_limit",
    "get_workspace_size_limit",
    "register_runtime_settings",
]
