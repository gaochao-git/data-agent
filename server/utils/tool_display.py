"""工具展示名访问入口（跨应用共享）。

展示名数据由智能体工具注册表提供，业务侧（/config 接口）只读消费。为避免
``chat_data_app`` 直接 import ``agent_app``，入口下沉到公共层，由装配层注册
提供者；未注册时返回空映射。
"""

from __future__ import annotations

from collections.abc import Callable

_provider: Callable[[], dict[str, str]] | None = None


def register_tool_display_provider(provider: Callable[[], dict[str, str]]) -> None:
    """由装配层注册工具展示名提供者。"""
    global _provider
    _provider = provider


def get_tool_display_names() -> dict[str, str]:
    """返回工具展示名映射；未注册提供者时返回空映射。"""
    if _provider is None:
        return {}
    return _provider()


__all__ = ["get_tool_display_names", "register_tool_display_provider"]
