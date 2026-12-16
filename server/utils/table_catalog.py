"""数据源组物理表目录（公共实现）。

ChatData 侧保留的只读元数据入口；数据源实现通过公共端口获取。
ontology_app 使用自己的 services/datasource/table_catalog.py 副本，不再依赖本模块。
"""

from __future__ import annotations

from typing import Any

from utils.data_source_platform import get_datasource_manager


def _text(value: Any) -> str:
    return str(value or "").strip()


def _column_type(column: dict[str, Any]) -> str:
    return _text(column.get("type")) or _text(column.get("hive_type")) or _text(column.get("mysql_type"))


def _member_ids(datasource: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for item in datasource.get("member_datasource_ids") or []:
        member_id = _text(item)
        if member_id and member_id not in ids:
            ids.append(member_id)
    for item in datasource.get("member_sources") or []:
        if not isinstance(item, dict):
            continue
        member_id = _text(item.get("member_datasource_id"))
        if member_id and member_id not in ids:
            ids.append(member_id)
    return ids


def _table_detail(
    datasource: dict[str, Any],
    table: dict[str, Any],
    *,
    datasource_group_id: str,
) -> dict[str, Any]:
    table_name = _text(table.get("table_name"))
    columns = [
        {
            "name": _text(column.get("name")),
            "type": _column_type(column),
            "description": _text(column.get("description")),
            "nullable": bool(column.get("nullable", True)),
        }
        for column in table.get("columns") or []
        if isinstance(column, dict) and _text(column.get("name"))
    ]
    source_kind = _text(table.get("table_type")).lower()
    if source_kind not in {"table", "view"}:
        # table_type 是唯一来源；旧缓存缺少该字段时按普通表处理，不能从表名推断。
        source_kind = "table"
    member_datasource_ids = _member_ids(datasource)
    return {
        "datasource_group_id": _text(datasource.get("group_id")) or datasource_group_id,
        "physical_table": table_name,
        "source_kind": source_kind,
        "primary_keys": table.get("primary_keys") or [],
        "columns": columns,
        "column_types": {item["name"]: item["type"] for item in columns if item["type"]},
        "member_datasource_ids": member_datasource_ids,
        "member_count": len(member_datasource_ids),
    }


async def get_group_table_catalog_async(datasource_group_id: str) -> list[dict[str, Any]]:
    """一次加载数据源组的全部物理表/View 详情，供本体域探测和物化共用。"""
    group_id = _text(datasource_group_id)
    if not group_id:
        return []
    datasource = await get_datasource_manager().get_datasource_async(group_id)
    if not datasource:
        return []
    return [
        _table_detail(datasource, item, datasource_group_id=group_id)
        for item in datasource.get("ds_tables") or []
        if isinstance(item, dict) and _text(item.get("table_name"))
    ]


async def get_group_table_async(datasource_group_id: str, physical_table: str) -> dict[str, Any] | None:
    """按数据源组和物理表名读取完整表元数据；表不存在时返回 None。"""
    group_id = _text(datasource_group_id)
    table_name = _text(physical_table)
    if not group_id or not table_name:
        return None
    datasource = await get_datasource_manager().get_datasource_async(group_id)
    if not datasource:
        return None
    table = next(
        (
            item
            for item in datasource.get("ds_tables") or []
            if isinstance(item, dict) and _text(item.get("table_name")) == table_name
        ),
        None,
    )
    return _table_detail(datasource, table, datasource_group_id=group_id) if table is not None else None


__all__ = ["get_group_table_async", "get_group_table_catalog_async"]
