"""本体物理来源一致性巡检（纯函数，不触库）。

本体对象直接绑定数据源组内的物理表或 View。巡检只比较本体目录与
``chat_data_ontology_source_binding`` 携带的物理元数据，不再依赖语义模型维度。
"""

from __future__ import annotations

from typing import Any

from .ontology_service import _physical_value_type
from .ontology_validator import BUILTIN_VALUE_TYPES, VALUE_TYPE_ENUM

RULES: dict[str, tuple[str, str]] = {
    "ONT_SOURCE_BINDING_MISSING": ("error", "对象类型没有物理来源绑定"),
    "ONT_SOURCE_TABLE_MISSING": ("error", "绑定的数据源组、物理表或 View 不存在"),
    "ONT_SOURCE_KIND_MISMATCH": ("error", "绑定来源类型与数据源元数据不一致"),
    "ONT_MAPPING_COLUMN_MISSING": ("error", "属性映射的物理列不存在"),
    "ONT_PROP_UNMAPPED": ("info", "对象类型属性未映射到物理列"),
    "ONT_REL_COLUMN_INVALID": ("error", "关系类型列引用的属性不存在或未映射"),
    "ONT_REL_TO_NOT_IDENTIFIER": ("warning", "关系类型 to 侧列引用了非标识属性"),
    "ONT_REL_ENDPOINT_TYPE": ("warning", "关系类型两端 join 属性类型不一致"),
    "ONT_REL_CROSS_SOURCE": ("warning", "关系类型两端对象类型绑定不同数据源组"),
    "ONT_TYPE_MISMATCH": ("warning", "属性 value_type 与物理列类型不兼容"),
}

_CATEGORY = "ontology"
_MAX_MESSAGE_ITEMS = 6

_STRING_T, _INTEGER_T, _DECIMAL_T, _BOOLEAN_T, _DATE_T, _DATETIME_T = BUILTIN_VALUE_TYPES
_PROP_NUMERIC = {_INTEGER_T, _DECIMAL_T}
_PROP_TEMPORAL = {_DATE_T, _DATETIME_T}
_PROP_STRING = {_STRING_T, VALUE_TYPE_ENUM}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _group_by_object_type_id(items: Any) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    for item in items or []:
        grouped.setdefault(int((item or {}).get("object_type_id") or 0), []).append(item or {})
    return grouped


def _make_finding(code: str, message: str, targets: list[str]) -> dict[str, Any]:
    severity, _label = RULES[code]
    return {
        "code": code,
        "severity": severity,
        "category": _CATEGORY,
        "message": message,
        "targets": targets,
    }


def _join_items(items: list[str]) -> str:
    shown = items[:_MAX_MESSAGE_ITEMS]
    suffix = f" 等 {len(items)} 项" if len(items) > _MAX_MESSAGE_ITEMS else ""
    return "、".join(shown) + suffix


def _type_category_prop(value_type: str) -> str:
    if value_type in _PROP_NUMERIC:
        return "numeric"
    if value_type in _PROP_TEMPORAL:
        return "temporal"
    if value_type in _PROP_STRING:
        return "string"
    if value_type == _BOOLEAN_T:
        return "boolean"
    return ""


def _property_type_mismatches(
    column_mappings: dict[Any, Any],
    properties: list[dict[str, Any]],
    physical_column_types: dict[str, str],
) -> list[str]:
    property_types = {
        _text(prop.get("property_name")): _text(prop.get("value_type"))
        for prop in properties
        if _text(prop.get("property_name"))
    }
    mismatches: list[str] = []
    for property_name, column_name in sorted(column_mappings.items()):
        prop_name = _text(property_name)
        col_name = _text(column_name)
        physical_type = physical_column_types.get(col_name, "")
        expected_type = _physical_value_type(physical_type)
        actual_type = property_types.get(prop_name, "")
        if not expected_type or not actual_type:
            continue
        compatible = actual_type == expected_type or (actual_type == VALUE_TYPE_ENUM and expected_type == _STRING_T)
        if not compatible:
            mismatches.append(f"{prop_name}({actual_type})→{col_name}({physical_type})")
    return mismatches


def _check_source_bindings(
    bundle: dict[str, Any],
    bindings_by_object_type: dict[int, dict[str, Any]],
    object_type_names: dict[int, str],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for obj in bundle.get("object_types") or []:
        obj = obj or {}
        object_type_id = int(obj.get("id") or 0)
        object_type_name = object_type_names.get(object_type_id, "")
        if not object_type_name or _text(obj.get("write_mode")) == "action_created":
            continue
        binding = bindings_by_object_type.get(object_type_id)
        if not binding:
            findings.append(
                _make_finding(
                    "ONT_SOURCE_BINDING_MISSING",
                    f"对象类型「{object_type_name}」没有物理来源绑定；AI 只能看到目录，无法生成查询 SQL",
                    [object_type_name],
                )
            )
            continue
        if binding.get("physical_source_missing"):
            source = f"{_text(binding.get('datasource_group_id'))}/{_text(binding.get('physical_table'))}"
            findings.append(
                _make_finding(
                    "ONT_SOURCE_TABLE_MISSING",
                    f"对象类型「{object_type_name}」绑定的物理来源 {source} 已不存在；请重新选择表或 View",
                    [object_type_name, source],
                )
            )
            continue
        expected_kind = _text(binding.get("source_kind"))
        actual_kind = _text(binding.get("resolved_source_kind"))
        if expected_kind != actual_kind:
            findings.append(
                _make_finding(
                    "ONT_SOURCE_KIND_MISMATCH",
                    f"对象类型「{object_type_name}」绑定来源类型为 {expected_kind or '空'}，"
                    f"数据源元数据当前为 {actual_kind or '未知'}",
                    [object_type_name],
                )
            )
    return findings


def _check_mapping_columns(
    bindings_by_object_type: dict[int, dict[str, Any]],
    properties_by_object_type: dict[int, list[dict[str, Any]]],
    object_type_names: dict[int, str],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for object_type_id, binding in bindings_by_object_type.items():
        object_type_name = object_type_names.get(object_type_id, "")
        if not object_type_name or binding.get("physical_source_missing"):
            continue
        column_mappings = binding.get("column_mappings")
        if not isinstance(column_mappings, dict):
            column_mappings = {}
        properties = properties_by_object_type.get(object_type_id, [])
        property_names = {_text(prop.get("property_name")) for prop in properties}
        derived_names = {
            _text(prop.get("property_name"))
            for prop in properties
            if isinstance(prop.get("derivation"), dict) and prop.get("derivation")
        }
        physical_columns = set((binding.get("physical_columns") or {}).keys())
        invalid = [
            f"{_text(prop)}→{_text(column)}"
            for prop, column in sorted(column_mappings.items())
            if _text(prop) not in property_names
            or _text(prop) in derived_names
            or _text(column) not in physical_columns
        ]
        if invalid:
            findings.append(
                _make_finding(
                    "ONT_MAPPING_COLUMN_MISSING",
                    f"对象类型「{object_type_name}」存在 {len(invalid)} 个失效物理列映射：{_join_items(invalid)}"
                    "（属性或物理列可能已被删除，请修正绑定）",
                    [object_type_name],
                )
            )
        mismatches = _property_type_mismatches(
            column_mappings,
            properties,
            binding.get("physical_column_types") or {},
        )
        if mismatches:
            findings.append(
                _make_finding(
                    "ONT_TYPE_MISMATCH",
                    f"对象类型「{object_type_name}」存在 {len(mismatches)} 个属性与物理列类型冲突："
                    f"{_join_items(mismatches)}",
                    [object_type_name],
                )
            )
    return findings


def _check_unmapped_properties(
    bindings_by_object_type: dict[int, dict[str, Any]],
    properties_by_object_type: dict[int, list[dict[str, Any]]],
    object_type_names: dict[int, str],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for object_type_id, binding in bindings_by_object_type.items():
        object_type_name = object_type_names.get(object_type_id, "")
        column_mappings = binding.get("column_mappings")
        if not object_type_name or not isinstance(column_mappings, dict) or not column_mappings:
            continue
        mapped_names = {_text(key) for key in column_mappings if _text(key)}
        unmapped = sorted(
            {
                _text(prop.get("property_name"))
                for prop in properties_by_object_type.get(object_type_id, [])
                if _text(prop.get("property_name")) and not prop.get("derivation")
            }
            - mapped_names
        )
        if unmapped:
            findings.append(
                _make_finding(
                    "ONT_PROP_UNMAPPED",
                    f"对象类型「{object_type_name}」有 {len(unmapped)} 个存储属性未映射物理列："
                    f"{_join_items(unmapped)}（AI 查询时不可见；如属有意不映射可忽略）",
                    [object_type_name],
                )
            )
    return findings


def _prop_identifier_flags(properties: list[dict[str, Any]] | None) -> dict[str, bool]:
    return {
        _text(prop.get("property_name")): bool(prop.get("is_identifier"))
        for prop in properties or []
        if _text(prop.get("property_name"))
    }


def _prop_value_types(properties: list[dict[str, Any]] | None) -> dict[str, str]:
    return {
        _text(prop.get("property_name")): _text(prop.get("value_type"))
        for prop in properties or []
        if _text(prop.get("property_name"))
    }


def _mapped_attrs_by_object_type(bindings: list[Any] | None) -> dict[int, set[str]]:
    mapped: dict[int, set[str]] = {}
    for binding in bindings or []:
        binding = binding or {}
        object_type_id = int(binding.get("object_type_id") or 0)
        column_mappings = binding.get("column_mappings")
        if isinstance(column_mappings, dict):
            mapped.setdefault(object_type_id, set()).update(_text(key) for key in column_mappings if _text(key))
    return mapped


def _side_column_issues(
    side: str,
    object_type_name: str,
    columns: list[Any],
    prop_types: dict[str, bool],
    mapped_attrs: set[str],
) -> tuple[list[str], list[str]]:
    invalid: list[str] = []
    not_identifier: list[str] = []
    for column in columns or []:
        attr = _text(column)
        if not attr:
            continue
        if attr not in prop_types:
            invalid.append(f"{side} 侧「{object_type_name}.{attr}」不是该对象类型的属性")
        elif attr not in mapped_attrs:
            invalid.append(f"{side} 侧「{object_type_name}.{attr}」未映射物理列")
        elif side == "to" and not prop_types[attr]:
            not_identifier.append(f"「{object_type_name}.{attr}」")
    return invalid, not_identifier


def _relation_endpoint_type_issues(
    relation: dict[str, Any],
    properties_by_object_type: dict[int, list[dict[str, Any]]],
    object_type_names: dict[int, str],
) -> list[str]:
    from_id = int(relation.get("from_object_type_id") or 0)
    to_id = int(relation.get("to_object_type_id") or 0)
    from_name = object_type_names.get(from_id, "")
    to_name = object_type_names.get(to_id, "")
    if not from_name or not to_name:
        return []
    from_types = _prop_value_types(properties_by_object_type.get(from_id))
    to_types = _prop_value_types(properties_by_object_type.get(to_id))
    issues: list[str] = []
    for from_col, to_col in zip(
        [_text(column) for column in relation.get("from_columns") or []],
        [_text(column) for column in relation.get("to_columns") or []],
        strict=False,
    ):
        from_category = _type_category_prop(from_types.get(from_col, ""))
        to_category = _type_category_prop(to_types.get(to_col, ""))
        if from_category and to_category and from_category != to_category:
            issues.append(
                f"「{from_name}.{from_col}」({from_types.get(from_col, '?')})"
                f" ↔ 「{to_name}.{to_col}」({to_types.get(to_col, '?')})"
            )
    return issues


def _check_relations(
    bundle: dict[str, Any],
    properties_by_object_type: dict[int, list[dict[str, Any]]],
    object_type_names: dict[int, str],
) -> list[dict[str, Any]]:
    mapped_attrs_by_object_type = _mapped_attrs_by_object_type(bundle.get("mappings"))
    findings: list[dict[str, Any]] = []
    for relation in bundle.get("relation_types") or []:
        relation = relation or {}
        relation_type_name = _text(relation.get("relation_type_name"))
        if not relation_type_name:
            continue
        invalid, not_identifier = _relation_column_issues(
            relation,
            properties_by_object_type,
            object_type_names,
            mapped_attrs_by_object_type,
        )
        findings.extend(_relation_column_findings(relation_type_name, invalid, not_identifier))
        type_issues = _relation_endpoint_type_issues(relation, properties_by_object_type, object_type_names)
        if type_issues:
            findings.append(
                _make_finding(
                    "ONT_REL_ENDPOINT_TYPE",
                    f"本体关系类型「{relation_type_name}」存在 {len(type_issues)} 对 join 属性类型冲突："
                    f"{_join_items(type_issues)}",
                    [relation_type_name],
                )
            )
    return findings


def _relation_column_issues(
    relation: dict[str, Any],
    properties_by_object_type: dict[int, list[dict[str, Any]]],
    object_type_names: dict[int, str],
    mapped_attrs_by_object_type: dict[int, set[str]],
) -> tuple[list[str], list[str]]:
    invalid: list[str] = []
    not_identifier: list[str] = []
    for side, object_type_id, columns in (
        ("from", int(relation.get("from_object_type_id") or 0), relation.get("from_columns") or []),
        ("to", int(relation.get("to_object_type_id") or 0), relation.get("to_columns") or []),
    ):
        object_type_name = object_type_names.get(object_type_id, "")
        if not object_type_name:
            continue
        side_invalid, side_not_identifier = _side_column_issues(
            side,
            object_type_name,
            columns,
            _prop_identifier_flags(properties_by_object_type.get(object_type_id)),
            mapped_attrs_by_object_type.get(object_type_id, set()),
        )
        invalid.extend(side_invalid)
        not_identifier.extend(side_not_identifier)
    return invalid, not_identifier


def _relation_column_findings(
    relation_type_name: str,
    invalid: list[str],
    not_identifier: list[str],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if invalid:
        findings.append(
            _make_finding(
                "ONT_REL_COLUMN_INVALID",
                f"本体关系类型「{relation_type_name}」存在 {len(invalid)} 个失效连接列：{_join_items(invalid)}"
                "（join 路径不可用）",
                [relation_type_name],
            )
        )
    if not_identifier:
        findings.append(
            _make_finding(
                "ONT_REL_TO_NOT_IDENTIFIER",
                f"本体关系类型「{relation_type_name}」的 to 侧列引用了非标识属性：{_join_items(not_identifier)}"
                "（to_columns 必须引用对象主键）",
                [relation_type_name],
            )
        )
    return findings


def _check_relation_cross_source(
    bundle: dict[str, Any],
    bindings_by_object_type: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for relation in bundle.get("relation_types") or []:
        relation = relation or {}
        relation_type_name = _text(relation.get("relation_type_name"))
        if not relation_type_name:
            continue
        from_group = _text(
            (bindings_by_object_type.get(int(relation.get("from_object_type_id") or 0)) or {}).get(
                "datasource_group_id"
            )
        )
        to_group = _text(
            (bindings_by_object_type.get(int(relation.get("to_object_type_id") or 0)) or {}).get("datasource_group_id")
        )
        if not from_group or not to_group or from_group == to_group:
            continue
        findings.append(
            _make_finding(
                "ONT_REL_CROSS_SOURCE",
                f"本体关系类型「{relation_type_name}」两端对象绑定不同数据源组"
                f"（from: {from_group}；to: {to_group}），当前不支持跨数据源直接 join",
                [relation_type_name],
            )
        )
    return findings


def check_ontology_model_consistency(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """巡检 AI 可见本体的物理绑定完整性。

    ``bundle["mappings"]`` 由管理端路由补全数据源元数据（物理列、类型、实际来源类型）。
    返回确定排序的 findings；无对象类型时返回空列表。
    """
    if not isinstance(bundle, dict):
        return []
    object_type_names = {
        int((obj or {}).get("id") or 0): _text((obj or {}).get("object_type_name"))
        for obj in bundle.get("object_types") or []
        if _text((obj or {}).get("object_type_name"))
    }
    if not object_type_names:
        return []
    bindings_by_object_type = {
        int(binding.get("object_type_id") or 0): binding
        for binding in bundle.get("mappings") or []
        if int((binding or {}).get("object_type_id") or 0) in object_type_names
    }
    properties_by_object_type = _group_by_object_type_id(bundle.get("properties"))
    findings = [
        *_check_source_bindings(bundle, bindings_by_object_type, object_type_names),
        *_check_mapping_columns(bindings_by_object_type, properties_by_object_type, object_type_names),
        *_check_unmapped_properties(bindings_by_object_type, properties_by_object_type, object_type_names),
        *_check_relations(bundle, properties_by_object_type, object_type_names),
        *_check_relation_cross_source(bundle, bindings_by_object_type),
    ]
    findings.sort(key=lambda item: (item["targets"][0] if item["targets"] else "", item["code"], item["message"]))
    return findings


__all__ = ["RULES", "check_ontology_model_consistency"]
