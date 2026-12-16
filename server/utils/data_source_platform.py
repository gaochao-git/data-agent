"""数据源平台公共端口。

数据源实现仍属于 chat_data_app；ChatData / Agent 调用方通过本模块访问授权、
元数据、执行对象与列字典能力，实现由组合根注册。ontology_app 已使用其本地数据源实现，
不再依赖本端口。
"""

from __future__ import annotations

from typing import Any, Protocol


class DataSourcePlatformPort(Protocol):
    """本体等业务域需要的最小数据源能力集合。"""

    async def get_authorized_datasources_async(
        self,
        include_tables: bool = True,
        user_id: str | None = None,
        username: str | None = None,
    ) -> list[dict[str, Any]]: ...

    async def can_access_datasource_async(
        self,
        datasource_id: str,
        user_id: str | None = None,
        username: str | None = None,
    ) -> bool: ...

    async def get_datasource_async(self, datasource_id: str) -> dict[str, Any] | None: ...

    async def get_datasource_meta_async(self, datasource_id: str) -> dict[str, Any] | None: ...

    async def list_authorized_execution_targets_async(
        self,
        datasource_id: str,
        user_id: str | None = None,
        username: str | None = None,
    ) -> list[dict[str, Any]]: ...

    async def get_datasource_column_dicts_async(
        self,
        datasource_id: str,
    ) -> dict[tuple[str, str], dict[str, Any]]: ...


_provider: DataSourcePlatformPort | None = None


def register_data_source_platform(provider: DataSourcePlatformPort) -> None:
    """由组合根注册数据源平台实现。"""
    global _provider
    _provider = provider


def get_datasource_manager() -> DataSourcePlatformPort:
    """返回已注册的数据源平台端口。"""
    if _provider is None:
        raise RuntimeError("数据源平台尚未装配")
    return _provider


__all__ = [
    "DataSourcePlatformPort",
    "get_datasource_manager",
    "register_data_source_platform",
]
