"""全局枚举公共端口。

全局枚举实现位于 chat_data_app；主应用组合根保留本端口注册，ChatData / Agent 调用方
按原链路解析。ontology_app 已使用其本地全局枚举实现，不再依赖本端口。
"""

from __future__ import annotations

from typing import Any, Protocol


class GlobalEnumPort(Protocol):
    """业务域需要的全局枚举措能。"""

    async def get_enum_async(self, enum_name: str, business_domain: str = "") -> dict[str, Any] | None: ...

    async def resolve_column_dicts_async(
        self,
        column_dicts: dict[Any, dict[str, Any] | None],
    ) -> dict[Any, dict[str, Any]]: ...


_provider: GlobalEnumPort | None = None


def register_global_enum_provider(provider: GlobalEnumPort) -> None:
    """由组合根注册全局枚举实现。"""
    global _provider
    _provider = provider


def get_global_enum_service() -> GlobalEnumPort:
    if _provider is None:
        raise RuntimeError("全局枚举服务尚未装配")
    return _provider


async def get_enum_async(enum_name: str, business_domain: str = "") -> dict[str, Any] | None:
    return await get_global_enum_service().get_enum_async(enum_name, business_domain)


async def resolve_column_dicts_async(
    column_dicts: dict[Any, dict[str, Any] | None],
) -> dict[Any, dict[str, Any]]:
    return await get_global_enum_service().resolve_column_dicts_async(column_dicts)


__all__ = [
    "GlobalEnumPort",
    "get_enum_async",
    "get_global_enum_service",
    "register_global_enum_provider",
    "resolve_column_dicts_async",
]
