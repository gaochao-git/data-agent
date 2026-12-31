"""MCP 对象目录投影：把查询模式 bundle 转成智能体可读的轻量目录。

目录和详情都只读取 ``query_mode.load_domain_ontology_bundle_async`` 的产物，
与对象查询使用同一份活跃对象、属性、关系和物理绑定口径，不另建数据源。
"""

from __future__ import annotations

from typing import Any, NamedTuple

from ..services.ontology.query_mode import translate_binding_columns

_MAX_AVAILABLE_NAMES = 20


def _text(value: Any) -> str:
    return str(value or "").strip()


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _group_by_object_type_id(items: Any) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    for item in items or []:
        if isinstance(item, dict):
            grouped.setdefault(_int(item.get("object_type_id")), []).append(item)
    return grouped


def _relations_by_object(relation_types: Any) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    for relation in relation_types or []:
        if not isinstance(relation, dict):
            continue
        from_id = _int(relation.get("from_object_type_id"))
        to_id = _int(relation.get("to_object_type_id"))
        if from_id:
            grouped.setdefault(from_id, []).append(relation)
        if to_id and to_id != from_id:
            grouped.setdefault(to_id, []).append(relation)
    return grouped


class _BundleIndexes(NamedTuple):
    objects: list[dict[str, Any]]
    objects_by_name: dict[str, list[dict[str, Any]]]
    names_by_id: dict[int, str]
    properties_by_type: dict[int, list[dict[str, Any]]]
    relations_by_object: dict[int, list[dict[str, Any]]]
    relations: list[dict[str, Any]]
    relations_by_id: dict[int, dict[str, Any]]
    bindings_by_id: dict[int, dict[str, Any]]


def _index_bundle(bundle: dict[str, Any]) -> _BundleIndexes:
    objects = [obj for obj in bundle.get("object_types") or [] if isinstance(obj, dict)]
    objects_by_name: dict[str, list[dict[str, Any]]] = {}
    names_by_id: dict[int, str] = {}
    bindings_by_id: dict[int, dict[str, Any]] = {}
    for obj in objects:
        object_type = _text(obj.get("object_type_name"))
        if object_type:
            objects_by_name.setdefault(object_type, []).append(obj)
        object_type_id = _int(obj.get("id"))
        if object_type_id:
            names_by_id[object_type_id] = object_type
            bindings_by_id[object_type_id] = obj.get("source_binding") or {}
    relations = [item for item in bundle.get("relation_types") or [] if isinstance(item, dict)]
    return _BundleIndexes(
        objects=objects,
        objects_by_name=objects_by_name,
        names_by_id=names_by_id,
        properties_by_type=_group_by_object_type_id(bundle.get("properties")),
        relations_by_object=_relations_by_object(relations),
        relations=relations,
        relations_by_id={_int(item.get("id")): item for item in relations if _int(item.get("id"))},
        bindings_by_id=bindings_by_id,
    )


def _ontology_info(ontology_id: Any, ontology_labels: dict[int, dict[str, str]] | None) -> dict[str, Any]:
    normalized_id = _int(ontology_id)
    if not normalized_id:
        return {"id": None, "ontology_name": "", "display_name": ""}
    label = (ontology_labels or {}).get(normalized_id) or {}
    return {
        "id": normalized_id,
        "ontology_name": _text(label.get("ontology_name")),
        "display_name": _text(label.get("display_name")),
    }


def _binding_summary(binding: dict[str, Any] | None) -> dict[str, Any]:
    binding = binding if isinstance(binding, dict) else {}
    members = [
        _text(item.get("member_datasource_id")) if isinstance(item, dict) else _text(item)
        for item in binding.get("members") or []
    ]
    return {
        "datasource_group_id": _text(binding.get("datasource_group_id")),
        "physical_table": _text(binding.get("physical_table")),
        "source_kind": _text(binding.get("source_kind")),
        "member_datasource_ids": [member for member in members if member],
    }


def _binding_detail(binding: dict[str, Any] | None) -> dict[str, Any]:
    binding = binding if isinstance(binding, dict) else {}
    detail = _binding_summary(binding)
    column_types = binding.get("column_types") or {}
    column_types = column_types if isinstance(column_types, dict) else {}
    columns = binding.get("columns") or {}
    if isinstance(columns, dict):
        physical_columns = [
            {"name": _text(name), "type": _text(column_types.get(name))} for name in sorted(columns) if _text(name)
        ]
    else:
        physical_columns = []
    detail.update(
        {
            "column_mappings": dict(binding.get("column_mappings") or {}),
            "physical_columns": physical_columns,
        }
    )
    return detail


def _property_entries(
    properties: list[dict[str, Any]],
    binding: dict[str, Any],
) -> list[dict[str, Any]]:
    column_mappings = binding.get("column_mappings") or {}
    column_mappings = column_mappings if isinstance(column_mappings, dict) else {}
    entries: list[dict[str, Any]] = []
    for prop in sorted(properties, key=lambda item: (_text(item.get("property_name")), _int(item.get("id")))):
        property_name = _text(prop.get("property_name"))
        if not property_name:
            continue
        derivation = prop.get("derivation")
        entry = {
            "property": property_name,
            "display_name": _text(prop.get("display_name")),
            "description": _text(prop.get("description")),
            "value_type": _text(prop.get("value_type")),
            "is_identifier": bool(prop.get("is_identifier")),
            "is_title": bool(prop.get("is_title")),
            "source_column": _text(column_mappings.get(property_name)),
            "derived": bool(derivation),
        }
        if derivation:
            entry["derivation"] = derivation
        entries.append(entry)
    return entries


def _property_names(properties: list[dict[str, Any]], flag: str) -> list[str]:
    return [
        _text(prop.get("property_name"))
        for prop in sorted(properties, key=lambda item: (_text(item.get("property_name")), _int(item.get("id"))))
        if prop.get(flag) and _text(prop.get("property_name"))
    ]


def _relation_entries(
    indexes: _BundleIndexes,
    object_type_id: int,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for relation in indexes.relations_by_object.get(object_type_id, []):
        entry = _relation_definition_entry(relation, indexes)
        from_id = _int(relation.get("from_object_type_id"))
        to_id = _int(relation.get("to_object_type_id"))
        if from_id == object_type_id == to_id:
            direction = "self"
            related_object_type = entry["from_object_type"]
        elif from_id == object_type_id:
            direction = "outgoing"
            related_object_type = entry["to_object_type"]
        else:
            direction = "incoming"
            related_object_type = entry["from_object_type"]
        entry["direction"] = direction
        entry["related_object_type"] = related_object_type
        entries.append(entry)
    return sorted(entries, key=lambda item: (item["relation_type_name"], item["direction"]))


def _relation_definition_entry(
    relation: dict[str, Any],
    indexes: _BundleIndexes,
) -> dict[str, Any]:
    from_id = _int(relation.get("from_object_type_id"))
    to_id = _int(relation.get("to_object_type_id"))
    from_name = indexes.names_by_id.get(from_id, "")
    to_name = indexes.names_by_id.get(to_id, "")
    from_physical, from_unresolved = translate_binding_columns(
        relation.get("from_columns"), indexes.bindings_by_id.get(from_id)
    )
    to_physical, to_unresolved = translate_binding_columns(
        relation.get("to_columns"), indexes.bindings_by_id.get(to_id)
    )
    entry: dict[str, Any] = {
        "relation_type_name": _text(relation.get("relation_type_name")),
        "from_object_type": from_name,
        "to_object_type": to_name,
        "relation_kind": _text(relation.get("relation_kind")) or "foreign_key",
        "multiplicity": _text(relation.get("multiplicity")),
        "from_properties": list(relation.get("from_columns") or []),
        "to_properties": list(relation.get("to_columns") or []),
        "physical_join": {
            "from_columns": from_physical,
            "to_columns": to_physical,
            "unresolved": from_unresolved or to_unresolved,
        },
        "from_display_name": _text(relation.get("from_display_name")),
        "to_display_name": _text(relation.get("to_display_name")),
        "from_verbalize": _text(relation.get("from_verbalize")),
        "to_verbalize": _text(relation.get("to_verbalize")),
        "description": _text(relation.get("description")),
        "status": _text(relation.get("status")),
    }
    if entry["relation_kind"] == "backing_object":
        backing_id = _int(relation.get("backing_object_type_id"))
        left_link_id = _int(relation.get("left_to_backing_link_type_id"))
        right_link_id = _int(relation.get("backing_to_right_link_type_id"))
        entry.update(
            {
                "backing_object_type_id": backing_id,
                "backing_object_type": indexes.names_by_id.get(backing_id, ""),
                "left_to_backing_link_type": _text(
                    (indexes.relations_by_id.get(left_link_id) or {}).get("relation_type_name")
                ),
                "backing_to_right_link_type": _text(
                    (indexes.relations_by_id.get(right_link_id) or {}).get("relation_type_name")
                ),
            }
        )
    return entry


def _available_names(indexes: _BundleIndexes) -> str:
    names = sorted(indexes.objects_by_name)
    if not names:
        return "当前数据源组没有可查询的活跃本体对象类型"
    if len(names) > _MAX_AVAILABLE_NAMES:
        return f"{'、'.join(names[:_MAX_AVAILABLE_NAMES])} 等 {len(names)} 个"
    return "、".join(names)


def _list_entry(
    obj: dict[str, Any],
    indexes: _BundleIndexes,
    ontology_labels: dict[int, dict[str, str]] | None,
) -> dict[str, Any]:
    object_type_id = _int(obj.get("id"))
    properties = indexes.properties_by_type.get(object_type_id, [])
    title_candidates = _property_names(properties, "is_title")
    return {
        "object_type": _text(obj.get("object_type_name")),
        "display_name": _text(obj.get("display_name")),
        "description": _text(obj.get("description")),
        "status": _text(obj.get("status")),
        "ontology": _ontology_info(obj.get("ontology_id"), ontology_labels),
        "identifier_properties": _property_names(properties, "is_identifier"),
        "title_property": title_candidates[0] if title_candidates else "",
        "property_count": len(properties),
        "relation_count": len(indexes.relations_by_object.get(object_type_id, [])),
        "source_binding": _binding_summary(obj.get("source_binding")),
    }


def build_object_type_list_report(
    bundle: dict[str, Any],
    *,
    ontology_labels: dict[int, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """构建对象类型轻量清单（不返回属性/关系/物理列详情）。"""
    if not isinstance(bundle, dict):
        raise ValueError("本体目录必须是对象")
    indexes = _index_bundle(bundle)
    entries = [
        _list_entry(obj, indexes, ontology_labels)
        for obj in sorted(
            indexes.objects,
            key=lambda item: (_text(item.get("object_type_name")), _int(item.get("id"))),
        )
        if _text(obj.get("object_type_name"))
    ]
    return {"success": True, "count": len(entries), "object_types": entries}


def _single_object_type(indexes: _BundleIndexes, object_type: str) -> dict[str, Any]:
    name = _text(object_type)
    if not name:
        raise ValueError("object_type 不能为空，请传入本体对象类型 API 名")
    matches = indexes.objects_by_name.get(name, [])
    if not matches:
        raise ValueError(f"对象类型不存在或不可用于当前数据源组: {name}；可用对象类型: {_available_names(indexes)}")
    if len(matches) > 1:
        raise ValueError(
            f"对象类型 {name} 在当前数据源组有 {len(matches)} 个同名定义，无法唯一定位；"
            "请改用项目本体文件确认对应本体后再处理"
        )
    return matches[0]


def build_object_type_detail_report(
    bundle: dict[str, Any],
    object_type: str,
    *,
    ontology_labels: dict[int, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """构建单个对象类型的属性、关系与数据源绑定详情。"""
    if not isinstance(bundle, dict):
        raise ValueError("本体目录必须是对象")
    indexes = _index_bundle(bundle)
    obj = _single_object_type(indexes, object_type)
    object_type_id = _int(obj.get("id"))
    properties = indexes.properties_by_type.get(object_type_id, [])
    binding = obj.get("source_binding") or {}
    title_candidates = _property_names(properties, "is_title")
    return {
        "success": True,
        "object_type": _text(obj.get("object_type_name")),
        "display_name": _text(obj.get("display_name")),
        "description": _text(obj.get("description")),
        "status": _text(obj.get("status")),
        "ontology": _ontology_info(obj.get("ontology_id"), ontology_labels),
        "identifier_properties": _property_names(properties, "is_identifier"),
        "title_property": title_candidates[0] if title_candidates else "",
        "properties": _property_entries(properties, binding),
        "relations": _relation_entries(indexes, object_type_id),
        "source_binding": _binding_detail(binding),
    }


def build_relation_list_report(bundle: dict[str, Any]) -> dict[str, Any]:
    """构建当前本体/数据源组内的全部关系类型清单。"""
    if not isinstance(bundle, dict):
        raise ValueError("本体目录必须是对象")
    indexes = _index_bundle(bundle)
    entries = sorted(
        (_relation_definition_entry(relation, indexes) for relation in indexes.relations),
        key=lambda item: (
            item["relation_type_name"],
            item["from_object_type"],
            item["to_object_type"],
        ),
    )
    return {"success": True, "count": len(entries), "relations": entries}


__all__ = [
    "build_object_type_detail_report",
    "build_object_type_list_report",
    "build_relation_list_report",
]
