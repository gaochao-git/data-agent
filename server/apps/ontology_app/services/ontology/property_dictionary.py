"""本体属性物理列字典快照。

物化目录与管理端对象详情共用同一套「属性 -> 物理表/列」
解析和快照裁剪口径，避免两个展示入口出现不同结构。
"""

from __future__ import annotations

from typing import Any


def _text(value: Any) -> str:
    return str(value or "").strip()


def property_source_payload(prop: dict[str, Any], binding: dict[str, Any]) -> dict[str, str] | None:
    """把属性映射解析成物理表和物理列来源。"""
    property_name = _text(prop.get("property_name"))
    physical_column = _text((binding.get("column_mappings") or {}).get(property_name))
    if not physical_column:
        return None
    source = {
        "table": _text(binding.get("physical_table")),
        "column": physical_column,
    }
    physical_type = _text((binding.get("column_types") or {}).get(physical_column))
    if physical_type:
        source["type"] = physical_type
    return source


def property_dictionary_snapshot(
    source: dict[str, str] | None,
    column_dicts: dict[tuple[str, str], dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """按属性来源物理列读取字段字典，生成只读快照。"""
    if source is None or not column_dicts:
        return None
    payload = column_dicts.get((_text(source.get("table")), _text(source.get("column"))))
    if not isinstance(payload, dict):
        return None
    dictionary: dict[str, Any] = {}
    enum_ref = _text(payload.get("enum_ref"))
    if enum_ref:
        dictionary["enum_ref"] = enum_ref
    enum_values = [
        {"value": _text(item.get("value")), "label": _text(item.get("label"))}
        for item in payload.get("enum_values") or []
        if isinstance(item, dict) and _text(item.get("value"))
    ]
    if enum_values:
        dictionary["enum_values"] = enum_values
    for key in ("unit", "storage_format"):
        value = _text(payload.get(key))
        if value:
            dictionary[key] = value
    return dictionary or None
