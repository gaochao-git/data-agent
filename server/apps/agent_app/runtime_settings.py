"""Agent 运行期配置访问入口。"""

from __future__ import annotations

from typing import Any

from .contracts.runtime_settings import RuntimeSettingsPort

_provider: RuntimeSettingsPort | None = None


def register_runtime_settings(provider: RuntimeSettingsPort) -> None:
    global _provider
    _provider = provider


def _require_provider() -> RuntimeSettingsPort:
    if _provider is None:
        raise RuntimeError("Agent 运行期配置尚未装配")
    return _provider


async def get_runtime_setting(key: str, default: Any = None) -> Any:
    return await _require_provider().get_runtime_setting(key, default)


async def get_upload_size_limit() -> tuple[int, int]:
    return await _require_provider().get_upload_size_limit()


__all__ = ["get_runtime_setting", "get_upload_size_limit", "register_runtime_settings"]
