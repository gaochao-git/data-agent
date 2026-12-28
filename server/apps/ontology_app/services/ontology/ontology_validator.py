"""本体校验器：对象类型/属性/关系类型的字段与结构红线校验（确定性规则）。

校验器只做封闭词表、格式、结构一致性检查（对齐 Palantir Ontology Manager 的
error 分级，全部 error 阻断）；涉及数据库存在性的校验（对象类型存在、全局枚举
存在、绑定唯一归属）在 service 层组合完成。校验失败统一抛
OntologyInvalidError / OntologyNameInvalidError。
"""

from __future__ import annotations

import re
from typing import Any

from .derivation_expression import (
    MAX_EXPRESSION_LENGTH,
    DerivationExpressionError,
    parse_derivation_expression_columns,
)
from .errors import (
    OntologyInvalidError,
    OntologyNameInvalidError,
)

API_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,128}$")

BUILTIN_VALUE_TYPES = ("String", "Integer", "Decimal", "Boolean", "Date", "DateTime")
VALUE_TYPE_ENUM = "enum"
ALLOWED_VALUE_TYPES = (*BUILTIN_VALUE_TYPES, VALUE_TYPE_ENUM)
# 浮点/小数类型不可做主键（对齐 Palantir PK 红线：Float/Double/Decimal 禁用，Date/Timestamp 不建议）
NON_IDENTIFIER_VALUE_TYPES = ("Decimal",)

OBJECT_STATUSES = ("draft", "experimental", "certified", "deprecated")
ONTOLOGY_NAME_MAX_LENGTH = 64  # 落库列 chat_data_onto.ontology_name = varchar(64)
RELATION_MULTIPLICITIES = ("many_to_one", "one_to_one")
RELATION_KINDS = ("foreign_key", "backing_object")
BACKING_RELATION_MULTIPLICITY = "many_to_many"
RENDER_HINT_KEYS = ("searchable", "sortable", "low_cardinality")
# 派生属性只做当前对象行内标量计算；aggregate/select 仅保留历史数据读取兼容。
DERIVATION_KINDS = ("expression", "aggregate", "select")
LEGACY_DERIVATION_KINDS = ("aggregate", "select")
DERIVATION_AGGREGATE_OPERATORS = ("count", "count_distinct", "sum", "avg", "min", "max")
DERIVATION_FILTER_OPERATORS = ("eq", "ne", "contains", "gt", "gte", "lt", "lte", "in")

BINDING_TYPE_SEMANTIC = "semantic"

API_NAME_MAX_LENGTH = 128


def validate_api_name(name: str, label: str, *, max_length: int = API_NAME_MAX_LENGTH) -> str:
    """API 名（对象类型/属性/关系类型/本体共用）格式校验，返回规范化名称。

    max_length 默认 128（对象类型/属性/关系类型落库列长度一致）；本体名落库列仅 64，
    调用方必须显式传入，避免通过校验后写库触发 StatementError。
    """
    text = str(name or "").strip()
    if len(text) > max_length or not API_NAME_PATTERN.match(text):
        raise OntologyNameInvalidError(f"{label} 仅允许字母、数字、下划线，长度 1-{max_length}")
    return text


def _invalid(message: str) -> OntologyInvalidError:
    return OntologyInvalidError(message)


def _normalized_text(value: Any) -> str:
    return str(value or "").strip()


def validate_object_type_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化对象类型元数据字段（不含 status，状态走独立接口）。"""
    display_name = _normalized_text(payload.get("display_name"))
    if not display_name or len(display_name) > 128:
        raise _invalid("对象类型展示名必填且不超过 128 字符")
    description = _normalized_text(payload.get("description"))
    if len(description) > 255:
        raise _invalid("对象类型描述不超过 255 字符")
    ontology_id = payload.get("ontology_id")
    if ontology_id is not None and not isinstance(ontology_id, int):
        raise _invalid("本体ID必须为整数或空")
    return {
        "display_name": display_name,
        "description": description,
        "ontology_id": ontology_id,
    }


def validate_ontology_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化本体元数据（ontology_name 由路径参数携带，不在此列）。

    本体是纯语义容器不绑数据源组（2026-10-20 解耦，对齐 Palantir「本体不绑存储」）。
    """
    display_name = _normalized_text(payload.get("display_name"))
    if len(display_name) > 128:
        raise _invalid("本体展示名不超过 128 字符")
    description = _normalized_text(payload.get("description"))
    if len(description) > 255:
        raise _invalid("本体描述不超过 255 字符")
    return {
        "display_name": display_name,
        "description": description,
    }


def validate_property_items(raw_items: Any) -> list[dict[str, Any]]:
    """校验并规范化属性列表（结构红线：唯一、类型封闭词表、主键/标题规则）。"""
    if not isinstance(raw_items, list) or not raw_items:
        raise _invalid("对象类型至少需要一个属性")
    seen: set[str] = set()
    title_count = 0
    identifier_count = 0
    items: list[dict[str, Any]] = []
    for raw in raw_items:
        item = _validate_property_item(raw, seen)
        seen.add(item["property_name"])
        identifier_count += 1 if item["is_identifier"] else 0
        title_count += 1 if item["is_title"] else 0
        items.append(item)
    if identifier_count != 1:
        raise _invalid("对象类型必须且只能有一个标识属性（is_identifier）：主键唯一，不支持联合主键")
    if title_count > 1:
        raise _invalid("对象类型至多一个标题属性（is_title）")
    return items


def _validate_property_item(raw: Any, seen: set[str]) -> dict[str, Any]:
    """校验单条属性：API 名、值类型封闭词表、enum_ref 与 value_type 匹配。"""
    if not isinstance(raw, dict):
        raise _invalid("属性条目格式非法")
    name = validate_api_name(raw.get("property_name") or "", "属性API名")
    if name in seen:
        raise _invalid(f"属性API名重复: {name}")
    derivation = _validate_derivation(name, raw.get("derivation"))
    # 区分「未传 derivation」与「显式 null」：前者在编辑既有派生属性时保留原定义，后者才清除。
    derivation_provided = "derivation" in raw
    value_type = _normalized_text(raw.get("value_type")) or "String"
    if derivation:
        return _normalized_derived_item(name, raw, derivation, value_type, derivation_provided)
    if value_type not in ALLOWED_VALUE_TYPES:
        raise _invalid(f"属性 {name} 的值类型必须是 {'/'.join(BUILTIN_VALUE_TYPES)} 或 enum")
    enum_ref = _normalized_text(raw.get("enum_ref"))
    if value_type != VALUE_TYPE_ENUM and enum_ref:
        raise _invalid(f"属性 {name} 值类型非 enum 时不能携带 enum_ref")
    is_identifier = bool(raw.get("is_identifier"))
    if is_identifier and value_type in NON_IDENTIFIER_VALUE_TYPES:
        raise _invalid(f"属性 {name} 值类型为 {value_type}，禁止作为标识属性（is_identifier）：浮点/小数类型不可做主键")
    return {
        "property_name": name,
        "display_name": _normalized_text(raw.get("display_name")),
        "description": _normalized_text(raw.get("description")),
        "value_type": value_type,
        "enum_ref": enum_ref,
        "render_hints": _validate_render_hints(name, raw.get("render_hints")),
        "derivation": None,
        "derivation_provided": derivation_provided,
        "is_identifier": is_identifier,
        "is_title": bool(raw.get("is_title")),
    }


def _normalized_derived_item(
    name: str,
    raw: dict[str, Any],
    derivation: dict[str, Any],
    value_type: str,
    derivation_provided: bool,
) -> dict[str, Any]:
    """派生属性规范化：只读、查询时计算；表达式保留声明值类型，旧关系型由服务端推导。"""
    if raw.get("is_identifier") or raw.get("is_title"):
        raise _invalid(f"派生属性 {name} 不能作为标识或标题属性（只读、查询时计算）")
    if raw.get("enum_ref"):
        raise _invalid(f"派生属性 {name} 不能携带 enum_ref")
    if raw.get("render_hints"):
        raise _invalid(f"派生属性 {name} 不能携带 render_hints")
    if derivation["kind"] == "expression" and value_type not in BUILTIN_VALUE_TYPES:
        raise _invalid(f"表达式派生属性 {name} 的值类型必须是 {'/'.join(BUILTIN_VALUE_TYPES)}")
    return {
        "property_name": name,
        "display_name": _normalized_text(raw.get("display_name")),
        "description": _normalized_text(raw.get("description")),
        "value_type": value_type,
        "enum_ref": "",
        "render_hints": {},
        "derivation": derivation,
        "derivation_provided": derivation_provided,
        "is_identifier": False,
        "is_title": False,
    }


def _validate_derivation(property_name: str, raw: Any) -> dict[str, Any] | None:
    """派生属性推导结构校验（纯结构红线；关系存在性/方向/目标类型由 service 查库校验）。"""
    if raw in (None, {}):
        return None
    if not isinstance(raw, dict):
        raise _invalid(f"属性 {property_name} 的 derivation 必须是对象")
    kind = _normalized_text(raw.get("kind"))
    if kind not in DERIVATION_KINDS:
        raise _invalid(f"派生属性 {property_name} 的 kind 必须是 {'/'.join(DERIVATION_KINDS)}")
    if kind == "expression":
        return _validate_expression_derivation(property_name, raw)
    relation_name = validate_api_name(raw.get("relation_type_name") or "", "派生属性关系类型API名")
    operator = _normalized_text(raw.get("operator"))
    target_property = (
        validate_api_name(str(raw.get("target_property") or ""), "派生属性目标属性API名")
        if _normalized_text(raw.get("target_property"))
        else ""
    )
    if kind == "aggregate":
        _validate_aggregate_derivation(property_name, operator, target_property)
    else:
        _validate_select_derivation(property_name, operator, target_property)
    filters = _validate_derivation_filters(property_name, raw.get("filters"), kind)
    period = _validate_derivation_period(property_name, raw.get("period"), kind)
    return {
        "kind": kind,
        "expression": "",
        "relation_type_name": relation_name,
        "operator": operator,
        "target_property": target_property,
        "filters": filters,
        "period": period,
    }


def _validate_expression_derivation(property_name: str, raw: dict[str, Any]) -> dict[str, Any]:
    """表达式派生只允许 expression 字段，其余关系型字段必须为空。"""
    if any(raw.get(key) not in (None, "", [], {}) for key in ("relation_type_name", "operator", "target_property")):
        raise _invalid(f"表达式派生属性 {property_name} 不能携带关系型推导字段")
    if raw.get("filters") not in (None, [], ()) or raw.get("period") not in (None, {}, ()):
        raise _invalid(f"表达式派生属性 {property_name} 不能携带 filters 或 period")
    expression = str(raw.get("expression") or "").strip()
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise _invalid(f"表达式派生属性 {property_name} 的 expression 不能超过 {MAX_EXPRESSION_LENGTH} 字符")
    try:
        parse_derivation_expression_columns(expression)
    except DerivationExpressionError as err:
        raise _invalid(f"表达式派生属性 {property_name}: {err}") from err
    return {
        "kind": "expression",
        "expression": expression,
        "relation_type_name": "",
        "operator": "",
        "target_property": "",
        "filters": [],
        "period": None,
    }


def _validate_aggregate_derivation(property_name: str, operator: str, target_property: str) -> None:
    if operator not in DERIVATION_AGGREGATE_OPERATORS:
        raise _invalid(f"聚合派生属性 {property_name} 的 operator 必须是 {'/'.join(DERIVATION_AGGREGATE_OPERATORS)}")
    if operator == "count" and target_property:
        raise _invalid(f"count 聚合派生属性 {property_name} 不需要 target_property")
    if operator != "count" and not target_property:
        raise _invalid(f"{operator} 聚合派生属性 {property_name} 必须提供 target_property")


def _validate_derivation_filters(property_name: str, raw: Any, kind: str) -> list[dict[str, Any]]:
    if raw in (None, []):
        return []
    if kind != "aggregate":
        raise _invalid(f"派生属性 {property_name} 的 filters 仅支持 aggregate")
    if not isinstance(raw, list) or len(raw) > 5:
        raise _invalid(f"派生属性 {property_name} 的 filters 必须是不超过 5 条的数组")
    return [_normalize_derivation_filter(property_name, item) for item in raw]


def _normalize_derivation_filter(property_name: str, item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise _invalid(f"派生属性 {property_name} 的 filter 条目必须是对象")
    filter_property = validate_api_name(str(item.get("property") or ""), "派生属性过滤属性API名")
    operator = _normalized_text(item.get("operator")) or "eq"
    if operator not in DERIVATION_FILTER_OPERATORS:
        raise _invalid(f"派生属性 {property_name} 的过滤操作符不支持: {operator}")
    values = [str(value) for value in item.get("values") or [] if str(value).strip()]
    if operator == "in" and not values:
        raise _invalid(f"派生属性 {property_name} 的 in 过滤必须提供 values")
    return {
        "property": filter_property,
        "operator": operator,
        "value": str(item.get("value") or ""),
        "values": values,
    }


def _validate_derivation_period(property_name: str, raw: Any, kind: str) -> dict[str, Any] | None:
    if raw in (None, {}):
        return None
    if kind != "aggregate":
        raise _invalid(f"派生属性 {property_name} 的 period 仅支持 aggregate")
    if not isinstance(raw, dict):
        raise _invalid(f"派生属性 {property_name} 的 period 必须是对象")
    raw_days = raw.get("days")
    try:
        days = int(raw_days)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise _invalid(f"派生属性 {property_name} 的 period.days 必须是整数") from None
    if days < 1 or days > 3650:
        raise _invalid(f"派生属性 {property_name} 的 period.days 必须在 1..3650")
    time_property = validate_api_name(str(raw.get("time_property") or ""), "派生属性时间窗属性API名")
    return {"days": days, "time_property": time_property}


def _validate_select_derivation(property_name: str, operator: str, target_property: str) -> None:
    if operator:
        raise _invalid(f"选取派生属性 {property_name} 不支持 operator")
    if not target_property:
        raise _invalid(f"选取派生属性 {property_name} 必须提供 target_property")


def _validate_render_hints(property_name: str, raw_hints: Any) -> dict[str, bool]:
    """渲染提示只允许封闭键集合且取布尔值。"""
    if raw_hints in (None, {}):
        return {}
    if not isinstance(raw_hints, dict):
        raise _invalid(f"属性 {property_name} 的 render_hints 必须是对象")
    hints: dict[str, bool] = {}
    for key, value in raw_hints.items():
        if key not in RENDER_HINT_KEYS:
            raise _invalid(f"属性 {property_name} 的 render_hints 不支持字段: {key}")
        if not isinstance(value, bool):
            raise _invalid(f"属性 {property_name} 的 render_hints.{key} 必须是布尔值")
        hints[key] = value
    return hints


def validate_mappings(
    raw_mappings: Any, property_names: set[str], object_type_name_for_error: str
) -> list[dict[str, Any]]:
    """校验并规范化语义模型映射列表，返回标准化条目。

    本体统一基于语义模型（Palantir 物化物理表，我们物化语义模型），不触碰物理表。
    映射层级 = 组 → 模型 → 维度映射（Ossie 映射文档只引用语义模型，物理表解析是
    模型文档内部的事）。存在性校验（semantic_config 是否真实存在）、维度存在性、
    同表锚点与「一源一对象类型」唯一归属检查由 service 层完成；本函数只做结构红线。
    """
    if raw_mappings is None:
        return []
    if not isinstance(raw_mappings, list):
        raise _invalid(f"对象类型 {object_type_name_for_error} 的映射必须是数组")
    identities: set[str] = set()
    return [_validate_mapping_item(raw, identities, property_names, object_type_name_for_error) for raw in raw_mappings]


def _validate_mapping_item(
    raw: Any,
    identities: set[str],
    property_names: set[str],
    object_type_name_for_error: str,
) -> dict[str, Any]:
    """校验单条映射：semantic_config_id 必填、字段映射引用已定义属性且维度名非空。"""
    if not isinstance(raw, dict):
        raise _invalid(f"对象类型 {object_type_name_for_error} 的映射条目格式非法")
    subject = _normalized_text(raw.get("semantic_config_id"))
    if not subject:
        raise _invalid("映射必须提供 semantic_config_id")
    if subject in identities:
        raise _invalid(f"对象类型 {object_type_name_for_error} 存在重复映射: {subject}")
    identities.add(subject)
    return {
        "binding_type": BINDING_TYPE_SEMANTIC,
        "semantic_config_id": subject,
        "column_mappings": _validate_column_mappings(
            raw.get("column_mappings"), property_names, object_type_name_for_error
        ),
    }


def _validate_column_mappings(
    raw_mappings: Any, property_names: set[str], object_type_name_for_error: str
) -> dict[str, str]:
    """字段映射红线：必须是对象且引用的属性已定义、维度名非空。"""
    if not isinstance(raw_mappings, dict):
        raise _invalid("column_mappings 必须是 {属性API名: 模型维度名} 对象")
    normalized: dict[str, str] = {}
    for prop, dimension in raw_mappings.items():
        prop_name = _normalized_text(prop)
        dimension_name = _normalized_text(dimension)
        if prop_name not in property_names:
            raise _invalid(
                f"映射 column_mappings 引用了未定义属性: {prop_name}（对象类型 {object_type_name_for_error}）"
            )
        if not dimension_name:
            raise _invalid(f"属性 {prop_name} 的映射维度名不能为空")
        normalized[prop_name] = dimension_name
    return normalized


def _validate_relation_text_fields(payload: dict[str, Any]) -> dict[str, str]:
    """关系类型共用的展示名、自然语言模式与描述校验。"""
    fields: dict[str, str] = {}
    for key, label, limit in (
        ("from_display_name", "正向展示名", 128),
        ("to_display_name", "反向展示名", 128),
        ("from_verbalize", "正向关系类型模式串", 255),
        ("to_verbalize", "反向关系类型模式串", 255),
        ("description", "关系类型描述", 255),
    ):
        value = _normalized_text(payload.get(key))
        if len(value) > limit:
            raise _invalid(f"{label}不超过 {limit} 字符")
        fields[key] = value
    return fields


def _required_relation_api_name(raw: Any, label: str) -> str:
    value = _normalized_text(raw)
    if not value:
        raise _invalid(f"{label}不能为空")
    return validate_api_name(value, label)


def validate_relation_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化关系类型字段（foreign_key 与 backing_object 分支）。"""
    relation_kind = _normalized_text(payload.get("relation_kind")) or "foreign_key"
    if relation_kind not in RELATION_KINDS:
        raise _invalid(f"关系实现方式必须是 {'/'.join(RELATION_KINDS)} 之一")
    fields = _validate_relation_text_fields(payload)
    if relation_kind == "backing_object":
        multiplicity = _normalized_text(payload.get("multiplicity"))
        if multiplicity and multiplicity != BACKING_RELATION_MULTIPLICITY:
            raise _invalid(f"Backing object 关系的基数固定为 {BACKING_RELATION_MULTIPLICITY}")
        if payload.get("from_columns") or payload.get("to_columns"):
            raise _invalid("Backing object 关系不能提交 from_columns/to_columns，关联由对象支撑和两条前置关系决定")
        return {
            "relation_kind": relation_kind,
            "multiplicity": BACKING_RELATION_MULTIPLICITY,
            "from_columns": [],
            "to_columns": [],
            "backing_object_type_name": _required_relation_api_name(
                payload.get("backing_object_type_name"), "对象支撑对象类型API名"
            ),
            "left_to_backing_link_type_name": _required_relation_api_name(
                payload.get("left_to_backing_link_type_name"), "左对象类型与对象支撑间前置关系类型API名"
            ),
            "backing_to_right_link_type_name": _required_relation_api_name(
                payload.get("backing_to_right_link_type_name"), "对象支撑与右对象类型间前置关系类型API名"
            ),
            **fields,
        }
    multiplicity = _normalized_text(payload.get("multiplicity")) or "many_to_one"
    if multiplicity not in RELATION_MULTIPLICITIES:
        raise _invalid(
            f"关系类型基数必须是 {'/'.join(RELATION_MULTIPLICITIES)} 之一（多对多请使用 Backing object 关系类型）"
        )
    from_columns = _validate_column_list(payload.get("from_columns"), "起始侧")
    to_columns = _validate_column_list(payload.get("to_columns"), "目标侧")
    if len(from_columns) != len(to_columns):
        raise _invalid("起始侧与目标侧关联列必须等长且顺序一一对应")
    return {
        "relation_kind": relation_kind,
        "multiplicity": multiplicity,
        "from_columns": from_columns,
        "to_columns": to_columns,
        "backing_object_type_name": "",
        "left_to_backing_link_type_name": "",
        "backing_to_right_link_type_name": "",
        **fields,
    }


def _validate_column_list(raw_columns: Any, label: str) -> list[str]:
    if not isinstance(raw_columns, list) or not raw_columns:
        raise _invalid(f"{label}关联列不能为空（引用属性API名）")
    columns: list[str] = []
    for raw in raw_columns:
        column = validate_api_name(raw, f"{label}关联列")
        columns.append(column)
    return columns
