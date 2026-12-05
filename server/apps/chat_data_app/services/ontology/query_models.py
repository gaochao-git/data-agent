"""本体只读查询的参数模型与 operation 契约（不触库，供内部 Query MCP 与测试复用）。"""

from __future__ import annotations

from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ONTOLOGY_QUERY_ACTION = "ontology_query"
HELP_OPERATION = "help"
ONTOLOGY_HELP_DOC_ROOT = "/mnt/skills/chatdata-ontology/references"

_MAX_DETAIL_LIMIT = 50
_MAX_AGGREGATE_LIMIT = 200
_MAX_LOCATE_OBJECTS = 10

OntologyQueryOperation = Literal[
    "help",
    "object_dsl",
    "object_detail",
    "relations",
    "catalog",
    "targets",
    "list_action_types",
]

# help 只维护每个读操作的一句话用途与能力文档指路；字段/必填/默认/上限全部由
# ONTOLOGY_QUERY_OPERATION_PARAM_MODELS 现算，避免参数契约出现第二份手写来源。
ONTOLOGY_QUERY_OPERATION_HELP: dict[str, tuple[str, str]] = {
    "object_dsl": ("对象集明细或聚合，dsl.aggregate 是否存在决定查询模式。", "query.md"),
    "object_detail": ("按主键读取单个对象属性与一跳 links。", "query.md"),
    "relations": ("读取对象类型的一跳关系定义、物理连接列与对端对象定位。", "relations.md"),
    "catalog": ("列出对象类型，或按 object_types 查看属性、绑定与关系详情。", "query.md"),
    "targets": ("列出当前用户可查询的执行机构与数据源类型。", "query.md"),
    "list_action_types": ("列出当前业务域可执行的 Action 定义与参数。", "query.md"),
}


class _QueryWhere(BaseModel):
    """对象集过滤树：and/or/not 组 + 比较/isNull 叶子（与对象查询 API 同形）。"""

    model_config = ConfigDict(extra="forbid")

    operator: Literal[
        "and", "or", "not", "eq", "ne", "contains", "gt", "gte", "lt", "lte", "in", "is_null", "is_not_null"
    ] = Field(..., description="组操作符或叶子比较操作符")
    property: str = Field(default="", max_length=128, description="叶子属性 API 名")
    value: str = Field(default="", max_length=512, description="叶子比较值")
    values: list[str] = Field(default_factory=list, max_length=100, description="in 候选值")
    children: list[_QueryWhere] = Field(default_factory=list, max_length=50, description="组子条件")


class _QuerySort(BaseModel):
    """排序项；明细模式引用属性名，聚合模式可引用指标字段名。"""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(..., min_length=1, max_length=128, description="属性 API 名或聚合指标字段名（含 alias）")
    direction: Literal["asc", "desc"] = Field(default="asc", description="排序方向")


class _QueryMetric(BaseModel):
    """聚合指标：可聚合当前对象属性，也可沿关系聚合关联对象。"""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["count", "count_distinct", "sum", "avg", "min", "max"] = Field(..., description="聚合操作")
    property: str = Field(
        default="",
        max_length=128,
        description="聚合属性 API 名；普通 count 可省略，关系聚合时必须是对端对象属性（关系 count 省略）",
    )
    relation_type_name: str = Field(
        default="",
        max_length=128,
        description="留空=聚合当前对象属性；非空=沿该关系聚合关联对象集合；关系聚合暂不支持 avg",
    )
    alias: str = Field(
        default="",
        max_length=64,
        description=(
            "输出字段名；普通指标默认 count 或 {operation}_{property}，"
            "关系指标默认 {operation}_{relation_type_name}；order_by/having 用它引用"
        ),
    )


class _QueryHaving(BaseModel):
    """聚合后过滤（HAVING）：字段必须是指标字段名，值必须是数值。"""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(..., min_length=1, max_length=128, description="指标字段名（含 alias）")
    operator: Literal["eq", "ne", "gt", "gte", "lt", "lte"] = Field(..., description="比较操作符")
    value: float = Field(..., description="比较值（数值）")


class _QueryAggregate(BaseModel):
    """聚合分支：分组属性 + 指标 + 聚合后排序/过滤。"""

    model_config = ConfigDict(extra="forbid")

    group_by: list[str] = Field(default_factory=list, max_length=5, description="分组属性 API 名列表")
    metrics: list[_QueryMetric] = Field(..., min_length=1, max_length=5, description="聚合指标（至少一个）")
    order_by: list[_QuerySort] = Field(
        default_factory=list, max_length=5, description="聚合后排序；field 可引用指标字段名，用于 TopN"
    )
    having: list[_QueryHaving] = Field(default_factory=list, max_length=5, description="聚合后过滤")


class ObjectQueryDSL(BaseModel):
    """对象集表达式：不传 ``aggregate`` 走明细，传了走分组聚合。"""

    model_config = ConfigDict(extra="forbid")

    keyword: str = Field(default="", max_length=200, description="标题键/主键模糊搜索")
    where: _QueryWhere | None = Field(default=None, description="过滤树（and/or/not + 比较/isNull）")
    sort: list[_QuerySort] = Field(default_factory=list, max_length=5, description="明细排序（聚合模式下不可用）")
    limit: int = Field(
        default=20, ge=1, le=_MAX_AGGREGATE_LIMIT, description="明细返回对象数上限（≤50）；聚合为分组数上限（≤200）"
    )
    offset: int = Field(default=0, ge=0, description="明细分页偏移量（聚合模式忽略）")
    include_derived_properties: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="明细结果中要显式返回的历史关系型派生属性；表达式派生始终返回",
    )
    aggregate: _QueryAggregate | None = Field(default=None, description="聚合分支；不传则为明细查询")


def _compact_dsl_value(value: Any) -> Any:
    """递归收敛 DSL 展示值，避免 count 的空 property、普通指标的空关系名等噪音。"""
    if isinstance(value, dict):
        return {
            key: compacted
            for key, item in value.items()
            if (compacted := _compact_dsl_value(item)) not in ("", [], None)
        }
    if isinstance(value, list):
        return [_compact_dsl_value(item) for item in value]
    return value


def dsl_for_display(dsl: ObjectQueryDSL) -> dict:
    """本次实际生效的对象集 DSL：剔除空串/空列表/None，保留 limit/offset 等标量默认值。"""
    return _compact_dsl_value(dsl.model_dump(exclude_none=True))


def metric_for_projection(metric: _QueryMetric) -> dict[str, Any]:
    """普通指标保持原三字段契约；只有关系指标才下发 relation_type_name。"""
    payload = metric.model_dump()
    if not payload["relation_type_name"]:
        payload.pop("relation_type_name")
    return payload


def validate_dsl_mode(dsl: ObjectQueryDSL) -> tuple[bool, str]:
    """返回 (是否聚合模式, 错误信息)；明细与聚合的参数冲突在这里一次说清。"""
    aggregate = dsl.aggregate
    if aggregate is None:
        if dsl.limit > _MAX_DETAIL_LIMIT:
            return False, f"明细查询 limit 最大 {_MAX_DETAIL_LIMIT}，需要更多行请分页（offset）或改用聚合"
        return False, ""
    if dsl.sort:
        return True, "聚合模式不接受 sort；请在 aggregate.order_by 里按指标字段排序"
    if dsl.include_derived_properties:
        return True, "聚合模式不接受 include_derived_properties；请把关系聚合写进 metrics"
    if dsl.offset:
        return True, "聚合模式不支持 offset；请用 limit 控制分组数"
    if dsl.limit > _MAX_AGGREGATE_LIMIT:  # pragma: no cover - Field(le=200) 已拦截
        return True, f"聚合分组数上限 {_MAX_AGGREGATE_LIMIT}"
    return True, ""


class _StrictQueryParams(BaseModel):
    """operation 专属参数的严格基类：不认识的字段直接拒绝。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _ObjectDslParams(_StrictQueryParams):
    """``object_dsl``：用对象 DSL 查询对象集明细或聚合。"""

    object_type: str = Field(..., min_length=1, max_length=128, description='对象类型 API 名，如 "sales_order"')
    dsl: ObjectQueryDSL = Field(..., description="对象集表达式；aggregate 是否存在决定明细或聚合")
    member_datasource_ids: list[str] | None = Field(
        default=None, max_length=20, description="执行机构范围；多机构一次下发并返回 results[]"
    )


class _ObjectDetailParams(_StrictQueryParams):
    """``object_detail``：按主键读取单个对象与一跳 links。"""

    object_type: str = Field(..., min_length=1, max_length=128, description="对象类型 API 名")
    object_key: str = Field(..., min_length=1, max_length=512, description="对象主键值")
    member_datasource_id: str | None = Field(default=None, max_length=100, description="对象所属机构 ID；单机构")


class _RelationsParams(_StrictQueryParams):
    """``relations``：读取对象类型的一跳关系定义。"""

    object_type: str = Field(..., min_length=1, max_length=128, description="中心对象类型 API 名")
    relation_type: str | None = Field(default=None, max_length=128, description="只展开指定关系；留空展开全部")


class _CatalogParams(_StrictQueryParams):
    """``catalog``：对象类型轻量清单或指定类型详情。"""

    object_types: list[str] | None = Field(
        default=None, max_length=_MAX_LOCATE_OBJECTS, description="要查看定义的对象类型 API 名列表（≤10）"
    )


class _EmptyQueryParams(_StrictQueryParams):
    """无业务参数的只读 operation。"""


# operation -> params 校验模型。校验在 action 实现入口执行，错误信息直接返回给模型。
ONTOLOGY_QUERY_OPERATION_PARAM_MODELS: dict[str, type[BaseModel]] = {
    "object_dsl": _ObjectDslParams,
    "object_detail": _ObjectDetailParams,
    "relations": _RelationsParams,
    "catalog": _CatalogParams,
    "targets": _EmptyQueryParams,
    "list_action_types": _EmptyQueryParams,
}


def validate_query_params(operation: str, params: dict[str, Any] | BaseModel) -> BaseModel:
    """按 operation 校验 ``params``，返回对应模型的已验证实例。"""
    params_model = ONTOLOGY_QUERY_OPERATION_PARAM_MODELS.get(operation)
    if params_model is None:
        raise ValueError(
            f"不支持的 operation: {operation}；可用 operation: {', '.join(ONTOLOGY_QUERY_OPERATION_PARAM_MODELS)}"
        )
    raw = params.model_dump(exclude_none=True) if isinstance(params, BaseModel) else params
    try:
        return params_model.model_validate(raw)
    except ValidationError as exc:
        details: list[str] = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error.get("loc", ()))
            field = f"params.{location}" if location else "params"
            details.append(f"{field}: {error.get('msg', '')}")
        detail = "; ".join(details)
        raise ValueError(f"operation={operation} 的 params 校验失败：{detail}") from None


_CONSTRAINT_LABELS = {
    "Ge": "ge",
    "Gt": "gt",
    "Le": "le",
    "Lt": "lt",
    "MinLen": "min_length",
    "MaxLen": "max_length",
    "MultipleOf": "multiple_of",
}


def _unwrap_optional(annotation: Any) -> Any:
    """去掉 Optional 外壳；多类型联合原样返回。"""
    origin = get_origin(annotation)
    if origin not in (Union, UnionType):
        return annotation
    members = [member for member in get_args(annotation) if member is not type(None)]
    return members[0] if len(members) == 1 else annotation


def _type_label(annotation: Any) -> str:
    """把 pydantic 字段注解压成模型可读的短类型标签。"""
    normalized = _unwrap_optional(annotation)
    origin = get_origin(normalized)
    if origin in (list, tuple):
        args = get_args(normalized)
        return f"array<{_type_label(args[0])}>" if args else "array"
    if origin is dict:
        return "object"
    if origin is Literal:
        return "enum(" + "|".join(str(value) for value in get_args(normalized)) + ")"
    if isinstance(normalized, type) and issubclass(normalized, BaseModel):
        return "object"
    if isinstance(normalized, type):
        return normalized.__name__
    return str(normalized)


def _field_type_constraints(field: Any) -> dict[str, Any]:
    """提取 Field(ge/le/min_length/max_length/...) 约束。"""
    constraints: dict[str, Any] = {}
    for meta in field.metadata or ():
        label = _CONSTRAINT_LABELS.get(type(meta).__name__)
        value = getattr(meta, label, None) if label else None
        if label and value is not None:
            constraints[label] = value
    return constraints


def _nested_model(annotation: Any) -> tuple[type[BaseModel], str] | None:
    """嵌套模型及挂载键：数组用 item_fields，单个对象用 fields。"""
    normalized = _unwrap_optional(annotation)
    origin = get_origin(normalized)
    if origin in (list, tuple):
        args = get_args(normalized)
        if not args:  # pragma: no cover - 裸 list 的 get_origin 不为 list
            return None
        item = _unwrap_optional(args[0])
        return (item, "item_fields") if isinstance(item, type) and issubclass(item, BaseModel) else None
    if isinstance(normalized, type) and issubclass(normalized, BaseModel):
        return normalized, "fields"
    return None


def _field_spec(name: str, field: Any, *, depth: int) -> dict[str, Any]:
    """单个字段的紧凑契约：类型/必填/默认/上限；嵌套对象下沉一层。"""
    spec: dict[str, Any] = {
        "name": name,
        "type": _type_label(field.annotation),
        "required": field.is_required(),
    }
    if not spec["required"]:
        default = field.get_default(call_default_factory=True)
        if default is not None:
            spec["default"] = default
    spec.update(_field_type_constraints(field))
    if spec["type"].startswith("array"):
        for old, new in (("min_length", "min_items"), ("max_length", "max_items")):
            if old in spec:
                spec[new] = spec.pop(old)
    nested = _nested_model(field.annotation)
    if nested is not None and depth > 0:
        nested_model, nested_key = nested
        spec[nested_key] = [
            _field_spec(nested_name, nested_field, depth=depth - 1)
            for nested_name, nested_field in nested_model.model_fields.items()
        ]
    return spec


def _spec_map(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """字段契约转成「字段名 -> 契约」的紧凑 JSON 结构。"""
    spec_map: dict[str, dict[str, Any]] = {}
    for item in fields:
        entry = {key: value for key, value in item.items() if key != "name"}
        for nested_key in ("fields", "item_fields"):
            nested = entry.get(nested_key)
            if nested:
                entry[nested_key] = _spec_map(nested)
        spec_map[str(item["name"])] = entry
    return spec_map


def build_model_field_contract(model: type[BaseModel], *, depth: int = 1) -> dict[str, dict[str, Any]]:
    """由 Pydantic 模型现算字段契约，供 ``operation="help"`` 使用。"""
    return _spec_map([_field_spec(name, field, depth=depth) for name, field in model.model_fields.items()])


__all__ = [
    "HELP_OPERATION",
    "ONTOLOGY_HELP_DOC_ROOT",
    "ONTOLOGY_QUERY_ACTION",
    "ONTOLOGY_QUERY_OPERATION_HELP",
    "ONTOLOGY_QUERY_OPERATION_PARAM_MODELS",
    "ObjectQueryDSL",
    "OntologyQueryOperation",
    "build_model_field_contract",
    "dsl_for_display",
    "metric_for_projection",
    "validate_dsl_mode",
    "validate_query_params",
]
