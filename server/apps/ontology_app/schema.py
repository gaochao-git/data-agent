"""本体 API 请求模型与 ontology_query action 入参契约。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from .services.runtime_config import MAX_QUERY_TIMEOUT_SECONDS


class OntologyQueryActionPayload(BaseModel):
    """``ontology_query`` 的入参结构：operation + 随 operation 变化的 params。"""

    operation: Literal[
        "help",
        "object_dsl",
        "object_detail",
        "targets",
    ] = Field(..., description="本体只读 operation")
    params: dict[str, Any] = Field(default_factory=dict, description="operation 专属参数，结构随 operation 变化")
    intent: str = Field(default="", max_length=50, description="一句中文说明本次调用目的")


def validate_ontology_query_action_payload(action_payload: dict[str, Any]) -> OntologyQueryActionPayload:
    """校验 ``ontology_query`` action 入参；错误口径与原 Query Action 分发层一致。"""
    try:
        return OntologyQueryActionPayload.model_validate(action_payload)
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in error.get('loc', ())) or 'action_payload'}: {error.get('msg', '')}"
            for error in exc.errors()
        )
        raise ValueError(f"action=ontology_query 的 action_payload 校验失败：{detail}") from None


# ============ 本体管理模型 ============


class OntologyUpsertRequest(BaseModel):
    """本体创建/编辑请求（本体名由路径参数携带；纯语义容器不绑数据源组）"""

    display_name: str = Field(default="", max_length=128, description="展示名，缺省用本体名")
    description: str = Field(default="", max_length=255, description="本体描述")
    allow_overwrite: bool = Field(default=False, description="编辑既有活跃本体时为 True")


class OntologyDerivationFilter(BaseModel):
    """派生属性对端过滤条件（聚合前过滤链接对象）。"""

    property: str = Field(..., min_length=1, max_length=128, description="对端对象属性 API 名")
    operator: Literal["eq", "ne", "contains", "gt", "gte", "lt", "lte", "in"] = Field(
        default="eq", description="比较操作符"
    )
    value: str = Field(default="", max_length=512, description="比较值；in 使用 values")
    values: list[str] = Field(default_factory=list, max_length=100, description="in 候选值")


class OntologyDerivationPeriod(BaseModel):
    """派生属性时间窗：对端时间属性最近 N 天。"""

    days: int = Field(..., ge=1, le=3650, description="最近天数")
    time_property: str = Field(..., min_length=1, max_length=128, description="对端 Date/DateTime 属性 API 名")


class OntologyPropertyDerivation(BaseModel):
    """派生属性定义（查询时计算、不落存储）。

    - ``expression``：当前对象行内标量表达式（CASE/算术/字符串/日期）；
    - ``aggregate`` / ``select``：旧关系型推导，只兼容读取，禁止新建或修改；
    - expression 的值类型由调用方声明；旧关系型由服务端推导。
    """

    kind: Literal["expression", "aggregate", "select"] = Field(
        ..., description="expression=当前对象行内计算；aggregate/select=旧关系型推导（只读兼容）"
    )
    expression: str = Field(default="", max_length=4000, description="kind=expression 时必填，只能引用当前对象字段")
    relation_type_name: str = Field(default="", max_length=128, description="旧关系型推导遍历的关系类型 API 名")
    operator: Literal["count", "count_distinct", "sum", "avg", "min", "max"] | None = Field(
        default=None, description="旧关系型聚合算子（kind=aggregate 必填；count 无需 target_property）"
    )
    target_property: str = Field(default="", max_length=128, description="旧关系型对端目标属性 API 名（count 省略）")
    filters: list[OntologyDerivationFilter] = Field(
        default_factory=list, max_length=5, description="旧关系型对端过滤条件（仅 aggregate）"
    )
    period: OntologyDerivationPeriod | None = Field(default=None, description="旧关系型时间窗（仅 aggregate）")


class OntologyPropertyItem(BaseModel):
    """本体属性项（属性一等实体，随对象类型表单整体提交）"""

    property_name: str = Field(..., min_length=1, max_length=128, description="属性API名，对象类型内唯一")
    display_name: str = Field(default="", max_length=128, description="展示名")
    description: str = Field(default="", max_length=255, description="属性描述")
    value_type: Literal["String", "Integer", "Decimal", "Boolean", "Date", "DateTime", "enum"] = Field(
        default="String",
        description=(
            "值类型：内建类型或 enum（枚举值由映射物理列的数据字典提供）；"
            "表达式派生由调用方声明内建类型，旧关系型派生由服务端推导"
        ),
    )
    enum_ref: str = Field(
        default="",
        max_length=255,
        description=('兼容字段。物化时 enum 以物理列数据字典为准；仅历史数据可保留 "enum_name" 或 "domain:enum_name"'),
    )
    render_hints: dict[str, bool] = Field(
        default_factory=dict, description="渲染提示: searchable/sortable/low_cardinality"
    )
    is_identifier: bool = Field(
        default=False, description="标识属性：对象类型唯一主键（业务主键，禁自增行号，不支持联合主键）"
    )
    is_title: bool = Field(default=False, description="标题属性：对象类型标题键（每对象类型至多一个）")
    derivation: OntologyPropertyDerivation | None = Field(
        default=None,
        description="派生属性推导定义；非空时属性为只读派生属性（禁主键/标题/enum/渲染提示）",
    )


class OntologyMappingItem(BaseModel):
    """本体映射项（语义模型映射：口径权威在语义层，层级=组→模型→维度映射，不触碰物理表）"""

    semantic_config_id: str = Field(..., min_length=1, max_length=128, description="语义模型配置ID")
    column_mappings: dict[str, str] = Field(default_factory=dict, description="字段映射: {属性API名: 模型维度名}")


class OntologyWhere(BaseModel):
    """对象查询过滤树（对齐 Palantir search/aggregate 共用 where 形状）。

    组节点：and / or / not（children 递归，最多 3 层、50 节点）；
    叶子节点：eq/ne/contains/gt/gte/lt/lte/in/is_null/is_not_null。
    """

    operator: Literal[
        "and",
        "or",
        "not",
        "eq",
        "ne",
        "contains",
        "gt",
        "gte",
        "lt",
        "lte",
        "in",
        "is_null",
        "is_not_null",
    ] = Field(..., description="组操作符或叶子比较操作符")
    property: str = Field(default="", max_length=128, description="叶子属性 API 名")
    value: str = Field(default="", max_length=512, description="叶子比较值")
    values: list[str] = Field(default_factory=list, max_length=100, description="in 候选值")
    children: list[OntologyWhere] = Field(default_factory=list, max_length=50, description="组子条件")


class OntologyObjectFilter(BaseModel):
    """对象查询过滤条件；property 必须是对象类型已映射属性。"""

    property: str = Field(..., min_length=1, max_length=128, description="属性 API 名")
    operator: Literal["eq", "ne", "contains", "gt", "gte", "lt", "lte", "in"] = Field(
        default="eq", description="比较操作符"
    )
    value: str = Field(default="", max_length=512, description="比较值；in 使用 values")
    values: list[str] = Field(default_factory=list, description="in 操作符的候选值")


class OntologyObjectSort(BaseModel):
    """对象查询排序项。"""

    property: str = Field(..., min_length=1, max_length=128, description="属性 API 名")
    direction: Literal["asc", "desc"] = Field(default="asc", description="排序方向")


class OntologyObjectSearchRequest(BaseModel):
    """通用对象实例查询：关键词 + 属性过滤 + 排序 + 分页。"""

    ontology_id: int | None = Field(default=None, description="本体主键；跨本体对象类型同名时用于限定查询范围")
    keyword: str = Field(default="", max_length=200, description="标题键/主键模糊搜索")
    member_datasource_ids: list[str] = Field(default_factory=list, max_length=20, description="执行对象/机构范围")
    filters: list[OntologyObjectFilter] = Field(
        default_factory=list, max_length=10, description="属性过滤（旧扁平格式）"
    )
    where: OntologyWhere | None = Field(default=None, description="过滤树（and/or/not + 比较/isNull），与 filters 叠加")
    sort: list[OntologyObjectSort] = Field(default_factory=list, max_length=5, description="排序")
    limit: int = Field(default=20, ge=1, le=100, description="每页数量")
    offset: int = Field(default=0, ge=0, description="偏移量")
    semantic_config_id: str | None = Field(default=None, description="多映射对象指定语义模型")
    include_derived_properties: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="需要随结果返回的历史关系型派生属性；表达式派生始终返回",
    )


class OntologyObjectTypeUpsertRequest(BaseModel):
    """本体对象类型创建/编辑请求（object_type_name 由路径参数携带；状态走独立接口）"""

    display_name: str = Field(..., min_length=1, max_length=128, description="展示名")
    description: str = Field(default="", max_length=255, description="对象类型描述")
    ontology_id: int | None = Field(default=None, description="本体ID（纯导航归属），缺省=未挂本体")
    properties: list[OntologyPropertyItem] = Field(..., min_length=1, description="属性集（整体提交）")
    allow_overwrite: bool = Field(default=False, description="编辑既有活跃对象类型时为 True")
    confirm_destructive: bool = Field(default=False, description="破坏性变更（映射/主键/标题键变更）显式确认")


class OntologyObjectTypeStatusRequest(BaseModel):
    """本体对象类型状态迁移请求"""

    ontology_id: int | None = Field(default=None, description="本体主键；跨本体对象类型同名时用于限定当前对象")
    status: Literal["draft", "experimental", "certified", "deprecated"] = Field(..., description="目标状态")
    successor_object_type_name: str = Field(default="", max_length=128, description="替代对象类型API名，可选但必须存在")
    confirm_destructive: bool = Field(
        default=False,
        description="破坏性变更确认；certified 降级到 experimental/draft 时必传 true（将解除主键/标题键/属性冻结）",
    )


class OntologyObjectTypeOntologyRequest(BaseModel):
    """本体对象类型归属变更请求（拖拽换本体等窄写路径；null=移出本体）"""

    ontology_id: int | None = Field(default=None, description="目标本体主键；null=移出本体")
    source_ontology_id: int | None = Field(default=None, description="源本体主键；跨本体对象类型同名时用于限定当前对象")


class OntologyRelationTypeStatusRequest(BaseModel):
    """本体关系类型状态迁移请求（deprecated 仅随对象类型级联，不接受手动迁移）"""

    ontology_id: int | None = Field(default=None, description="本体主键；跨本体关系类型同名时用于限定当前关系")
    status: Literal["draft", "experimental", "certified"] = Field(
        ..., description="目标状态（上限=两侧对象类型状态的较低者，关系类型不得高于任一端）"
    )


class OntologyRelationTypeUpsertRequest(BaseModel):
    """本体关系类型创建/编辑请求（relation_type_name 由路径参数携带）"""

    ontology_id: int | None = Field(
        default=None, description="关系类型归属本体主键；缺省=按起始对象类型推断（名字跨本体多义时必填）"
    )
    relation_kind: Literal["foreign_key", "backing_object"] = Field(
        default="foreign_key", description="关系实现方式: foreign_key/backing_object"
    )
    from_object_type_name: str = Field(..., min_length=1, max_length=128, description="起始对象类型API名")
    to_object_type_name: str = Field(..., min_length=1, max_length=128, description="目标对象类型API名")
    multiplicity: Literal["many_to_one", "one_to_one", "many_to_many"] = Field(
        default="many_to_one", description="基数；backing_object 固定为 many_to_many"
    )
    from_columns: list[str] = Field(default_factory=list, description="起始侧关联列（foreign_key 必填）")
    to_columns: list[str] = Field(
        default_factory=list, description="目标侧关联列（foreign_key 必填，必须引用对方标识属性）"
    )
    backing_object_type_name: str = Field(
        default="", max_length=128, description="对象支撑对象类型API名（仅 backing_object）"
    )
    left_to_backing_link_type_name: str = Field(
        default="", max_length=128, description="左对象类型与对象支撑间前置关系类型API名（仅 backing_object）"
    )
    backing_to_right_link_type_name: str = Field(
        default="", max_length=128, description="对象支撑与右对象类型间前置关系类型API名（仅 backing_object）"
    )
    from_display_name: str = Field(default="", max_length=128, description="正向方向展示名")
    to_display_name: str = Field(default="", max_length=128, description="反向方向展示名")
    from_verbalize: str = Field(default="", max_length=255, description='正向自然语言模式串，如 "{from} 归属于 {to}"')
    to_verbalize: str = Field(default="", max_length=255, description="反向自然语言模式串")
    description: str = Field(default="", max_length=255, description="关系类型描述")
    allow_overwrite: bool = Field(default=False, description="编辑既有关系类型时为 True")
    confirm_destructive: bool = Field(default=False, description="破坏性变更（连接对象类型/关联列/基数变更）显式确认")


class OntologySourceBindingRequest(BaseModel):
    """对象类型数据源绑定请求；对象属性直接映射物理列。"""

    ontology_id: int | None = Field(default=None, description="本体主键；跨本体对象类型同名时用于限定当前对象")
    datasource_group_id: str = Field(..., min_length=1, max_length=128, description="数据源组 ID")
    physical_table: str = Field(..., min_length=1, max_length=255, description="物理表或 View 名")
    source_kind: Literal["table", "view"] = Field(..., description="来源类型")
    column_mappings: dict[str, str] = Field(default_factory=dict, description="{对象属性API名: 物理列名}")


# ============ 查询执行运行时模型 ============


class ExecuteSqlActionPayload(BaseModel):
    """``execute_sql`` 的入参结构：本体回退用的单条只读 SQL，不依赖语义模型。"""

    sql: str = Field(..., min_length=1, max_length=20000, description="单条只读 SQL")
    member_datasource_ids: list[str] | None = Field(
        default=None, max_length=20, description="执行成员；不传由服务端按授权范围选择"
    )


class ExecuteSqlRequest(BaseModel):
    """SQL 执行运行时请求（本体查询运行时复用）。"""

    sql: str = Field(..., min_length=1, description="要执行的 SQL 语句")
    datasource_id: str = Field(..., description="数据源ID")
    member_datasource_ids: list[str] = Field(default_factory=list, description="选中的成员数据源ID列表")
    user_id: str | None = Field(default=None, description="当前用户ID")
    conversation_id: str | None = Field(default=None, description="来源会话ID")
    query_text: str | None = Field(default=None, description="原始用户问题或查询说明")
    semantic_config_id: str | None = Field(default=None, description="语义配置ID")
    limit: int | None = Field(default=None, description="结果行数限制；为空时由服务端按运行时配置解析默认值")
    timeout: int | None = Field(
        default=None,
        ge=1,
        le=MAX_QUERY_TIMEOUT_SECONDS,
        description="查询超时时间（秒），为空时按数据源类型取全局默认值，上限 3600",
    )
    query_type: str | None = Field(default="sql", description="内部查询类型: sql | agent")
    builder_config: dict | None = Field(default=None, description="辅助查询模式的配置")
    semantic_builder_config: dict | None = Field(default=None, description="语义可视化查询 DSL；本体服务不支持")
    skip_query_cache: bool = Field(default=False, description="是否跳过 SQL 查询结果缓存")


class QueryTaskCreateRequest(BaseModel):
    """异步查询任务创建请求。"""

    datasource_id: str = Field(..., description="数据源ID")
    member_datasource_ids: list[str] = Field(default_factory=list, description="选中的成员数据源ID列表")
    user_id: str | None = Field(default=None, description="当前用户ID")
    operator_name: str | None = Field(default=None, description="当前操作人名称")
    conversation_id: str | None = Field(default=None, description="来源会话ID")
    query_text: str | None = Field(default=None, description="原始用户问题或查询说明")
    semantic_config_id: str | None = Field(default=None, description="语义配置ID")
    sql: list[str] = Field(default_factory=list, description="要执行的 SQL 语句列表")
    limit: int | None = Field(default=None, description="结果行数限制；为空时由服务端按运行时配置解析默认值")
    timeout: int | None = Field(
        default=None,
        ge=1,
        le=MAX_QUERY_TIMEOUT_SECONDS,
        description="查询超时时间（秒），为空时按数据源类型取全局默认值，上限 3600",
    )
    query_type: Literal["sql", "builder"] = Field(default="sql", description="查询类型: sql | builder")
    builder_config: dict | None = Field(default=None, description="辅助查询模式的配置")
    semantic_builder_config: dict | None = Field(default=None, description="语义可视化查询 DSL；本体服务不支持")
    skip_query_cache: bool = Field(default=False, description="是否跳过 SQL 查询结果缓存")

    @model_validator(mode="after")
    def validate_sql_list(self) -> QueryTaskCreateRequest:
        self.sql = [str(item or "").strip() for item in self.sql if str(item or "").strip()]
        query_type = str(self.query_type or "sql").strip().lower()
        if query_type == "builder":
            if len(self.sql) > 1:
                raise ValueError("SQL 批次不支持语义可视化查询")
            return self
        if not self.sql:
            raise ValueError("SQL 至少包含一条有效语句")
        if len(self.sql) > 1 and self.semantic_builder_config:
            raise ValueError("SQL 批次不支持语义可视化查询")
        return self


class InternalQueryTaskCreateRequest(QueryTaskCreateRequest):
    """服务端内部查询任务请求，额外允许标记 agent 来源。"""

    # 有意放宽：内部请求额外允许 agent 来源（基类对外仅暴露 sql/builder）
    query_type: Literal["sql", "builder", "agent"] = Field(default="sql", description="内部查询类型")  # type: ignore[assignment]
