"""Backing object 关系查询的纯元数据解析。

从关系类型行解析当前端点、对象支撑与两条前置关系，供对象投影层组装 SQL。
"""

from __future__ import annotations

from typing import Any

from . import ontology_service
from .object_errors import ObjectProjectionError


def _text(value: Any) -> str:
    return str(value or "").strip()


async def _relation_rows_by_id_async(
    cache: dict[str, Any] | None = None,
    *,
    ontology_id: int | None = None,
) -> dict[int, dict[str, Any]]:
    """按主键索引关系元数据；复用 _load_derived_relation 已加载的全量关系列表。"""
    if cache is not None:
        mapping = cache.get("relations_by_id")
        if isinstance(mapping, dict):
            return mapping
    relations = cache.get("relations") if cache is not None else None
    if not isinstance(relations, list):
        relations = (
            await ontology_service.list_relations_async(ontology_id=ontology_id)
            if ontology_id is not None
            else await ontology_service.list_relations_async()
        )
        if cache is not None:
            cache["relations"] = relations
    mapping = {int(row["id"]): row for row in relations if isinstance(row, dict) and row.get("id")}
    if cache is not None:
        cache["relations_by_id"] = mapping
    return mapping


def _backing_relation_side(relation: dict[str, Any], current_object_type_id: int) -> dict[str, Any] | None:
    """Backing object 关系相对当前对象类型的端点信息；不直接持有 from/to 关联列。"""
    if (_text(relation.get("relation_kind")) or "foreign_key") != "backing_object":
        return None
    from_id = int(relation.get("from_object_type_id") or 0)
    to_id = int(relation.get("to_object_type_id") or 0)
    backing_id = int(relation.get("backing_object_type_id") or 0)
    if not backing_id or from_id == to_id or current_object_type_id not in {from_id, to_id}:
        return None
    forward = current_object_type_id == from_id
    return {
        "direction": "from" if forward else "to",
        "current_object_type": _text(
            relation.get("from_object_type_name") if forward else relation.get("to_object_type_name")
        ),
        "related_object_type_id": int(to_id if forward else from_id),
        "related_object_type": _text(
            relation.get("to_object_type_name") if forward else relation.get("from_object_type_name")
        ),
        "backing_object_type": _text(relation.get("backing_object_type_name")),
        "backing_object_type_id": backing_id,
        "current_link_type_id": int(
            relation.get("left_to_backing_link_type_id" if forward else "backing_to_right_link_type_id") or 0
        ),
        "neighbor_link_type_id": int(
            relation.get("backing_to_right_link_type_id" if forward else "left_to_backing_link_type_id") or 0
        ),
    }


def _backing_support_properties(
    link: dict[str, Any] | None,
    backing_object_type_id: int,
    endpoint_object_type_id: int,
    label: str,
) -> tuple[str, str]:
    """返回 (对象支撑侧属性, 端点侧属性)，并校验前置关系方向/基数。"""
    if not link:
        raise ObjectProjectionError(f"Backing object 关系的{label}前置关系不存在")
    name = _text(link.get("relation_type_name"))
    if (_text(link.get("relation_kind")) or "foreign_key") != "foreign_key":
        raise ObjectProjectionError(f"Backing object 关系的{label}前置关系必须是 Foreign key 关系: {name}")
    if _text(link.get("multiplicity")) != "many_to_one":
        raise ObjectProjectionError(f"Backing object 关系的{label}前置关系必须是多对一关系: {name}")
    if int(link.get("from_object_type_id") or 0) != int(backing_object_type_id) or int(
        link.get("to_object_type_id") or 0
    ) != int(endpoint_object_type_id):
        raise ObjectProjectionError(f"Backing object 关系的{label}前置关系方向必须为对象支撑 → 端点对象类型: {name}")
    from_columns = [_text(column) for column in link.get("from_columns") or [] if _text(column)]
    to_columns = [_text(column) for column in link.get("to_columns") or [] if _text(column)]
    if len(from_columns) != 1 or len(to_columns) != 1:
        raise ObjectProjectionError(f"Backing object 关系的{label}前置关系必须是单列关联: {name}")
    return from_columns[0], to_columns[0]
