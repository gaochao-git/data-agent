"""
ChatData API 数据模型定义
"""

import json
from datetime import datetime
from typing import Any, ForwardRef, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from utils.chart_types import ChartType

from .services.runtime_config import MAX_QUERY_TIMEOUT_SECONDS
from .services.semantic.core.input_validator import FILTER_OPERATORS


class ApiResponse(BaseModel):
    """ChatData JSON 接口统一响应包络。"""

    status: Literal["success", "error"]
    msg: str
    code: int
    data: Any | None = None


QueryExecutorType = Literal["direct", "http"]
MAX_RECOMMENDED_QUESTION_COUNT = 50
MAX_RECOMMENDED_QUESTION_LENGTH = 50


def _normalize_json_object(value: Any, field_name: str) -> Any:
    """兼容部分模型将嵌套工具对象序列化为 JSON 字符串。"""
    current = value
    for _ in range(2):
        if not isinstance(current, str):
            break
        try:
            current = json.loads(current.strip())
        except json.JSONDecodeError as exc:
            raise ValueError(f"{field_name} 必须是对象或有效的 JSON 对象字符串") from exc
    if isinstance(current, str) or not isinstance(current, dict):
        raise ValueError(f"{field_name} 必须是对象或有效的 JSON 对象字符串")
    return current


def _normalize_recommended_questions(value: Any) -> list[str]:
    if value is None:
        return []
    raw_items = value.splitlines() if isinstance(value, str) else value
    if not isinstance(raw_items, list):
        raise ValueError("recommended_questions 必须是数组")

    result: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_items):
        question = str(item or "").strip()
        if not question:
            continue
        if len(question) > MAX_RECOMMENDED_QUESTION_LENGTH:
            raise ValueError(f"推荐问题第 {index + 1} 行不能超过 {MAX_RECOMMENDED_QUESTION_LENGTH} 个字")
        if question in seen:
            continue
        seen.add(question)
        result.append(question)
        if len(result) > MAX_RECOMMENDED_QUESTION_COUNT:
            raise ValueError(f"推荐问题不能超过 {MAX_RECOMMENDED_QUESTION_COUNT} 条")
    return result


class ExecuteSqlRequest(BaseModel):
    """SQL 执行运行时请求（供异步任务、智能体和内部复用）"""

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
    query_type: str | None = Field(default="sql", description="内部查询类型: sql | builder | agent")
    builder_config: dict | None = Field(default=None, description="辅助查询模式的配置")
    semantic_builder_config: dict | None = Field(default=None, description="语义可视化查询 DSL；服务端据此重新编译 SQL")
    skip_query_cache: bool = Field(default=False, description="是否跳过 SQL 查询结果缓存")


class QueryTaskCreateRequest(BaseModel):
    """异步查询任务创建请求"""

    datasource_id: str = Field(..., description="数据源ID")
    member_datasource_ids: list[str] = Field(default_factory=list, description="选中的成员数据源ID列表")
    user_id: str | None = Field(default=None, description="当前用户ID")
    operator_name: str | None = Field(default=None, description="当前操作人名称")
    conversation_id: str | None = Field(default=None, description="来源会话ID")
    query_text: str | None = Field(default=None, description="原始用户问题或查询说明")
    semantic_config_id: str | None = Field(default=None, description="语义配置ID")
    sql: list[str] = Field(default_factory=list, description="要执行的 SQL 语句列表；builder 查询由服务端根据 DSL 编译")
    limit: int | None = Field(default=None, description="结果行数限制；为空时由服务端按运行时配置解析默认值")
    timeout: int | None = Field(
        default=None,
        ge=1,
        le=MAX_QUERY_TIMEOUT_SECONDS,
        description="查询超时时间（秒），为空时按数据源类型取全局默认值，上限 3600",
    )
    query_type: Literal["sql", "builder"] = Field(default="sql", description="查询类型: sql | builder")
    builder_config: dict | None = Field(default=None, description="辅助查询模式的配置")
    semantic_builder_config: dict | None = Field(default=None, description="语义可视化查询 DSL；服务端据此重新编译 SQL")
    skip_query_cache: bool = Field(default=False, description="是否跳过 SQL 查询结果缓存")

    @model_validator(mode="after")
    def validate_sql_list(self) -> "QueryTaskCreateRequest":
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
    """服务端内部查询任务请求，额外允许标记智能体来源。"""

    # 有意放宽：内部请求额外允许 agent 来源（基类对外仅暴露 sql/builder）
    query_type: Literal["sql", "builder", "agent"] = Field(default="sql", description="内部查询类型")  # type: ignore[assignment]


class CompileSemanticBuilderSqlRequest(BaseModel):
    """编译语义可视化 DSL 请求（仅生成 SQL，不执行）。"""

    datasource_id: str = Field(..., description="数据源ID")
    semantic_config_id: str = Field(..., description="语义配置ID")
    semantic_builder_config: dict = Field(..., description="语义可视化 DSL；不包含 mainTable/joins")


class QueryFavoriteCreateRequest(BaseModel):
    """创建查询收藏请求"""

    datasource_id: str = Field(..., description="数据源ID")
    query_type: Literal["conversation", "builder", "sql"] = Field(..., description="收藏类型")
    favorite_title: str = Field(..., min_length=1, max_length=255, description="收藏标题")
    query_text: str = Field(..., min_length=1, description="原始查询内容（问题或SQL）")
    builder_config: dict | None = Field(default=None, description="可视化查询配置（仅 builder 类型）")
    semantic_config_id: str | None = Field(default=None, description="语义配置ID")


class QueryFavoriteUpdateRequest(BaseModel):
    """更新查询收藏请求"""

    favorite_title: str | None = Field(default=None, min_length=1, max_length=255, description="收藏标题")
    query_text: str | None = Field(default=None, min_length=1, description="原始查询内容（问题或SQL）")
    builder_config: dict | None = Field(default=None, description="可视化查询配置（仅 builder 类型）")
    semantic_config_id: str | None = Field(default=None, description="语义配置ID")


class AgentScheduleCreateRequest(BaseModel):
    """创建智能体定时任务请求"""

    title: str = Field(..., min_length=1, max_length=100, description="任务标题")
    prompt: str = Field(..., min_length=1, max_length=2000, description="任务指令（提示词）")
    conversation_id: str | None = Field(
        default=None, max_length=64, description="绑定的会话ID；conversation_mode=fixed 时必填"
    )
    conversation_mode: Literal["fixed", "new_each_run"] = Field(
        default="fixed", description="会话绑定方式：fixed-指定会话，new_each_run-每次执行新建会话"
    )
    schedule_type: Literal["cron", "once"] = Field(default="cron", description="调度类型：cron-周期，once-单次")
    cron_expr: str | None = Field(
        default=None, max_length=64, description="五字段 cron 表达式（分 时 日 月 周），周期任务必填"
    )
    plan_time: datetime | None = Field(default=None, description="单次任务的执行时间，必须晚于当前时间")
    effective_end_time: datetime | None = Field(default=None, description="有效期结束时间，空表示长期有效")
    datasource_id: str | None = Field(
        default=None, max_length=128, description="执行数据源ID（创建时的便捷字段，等价于 options.datasource_id）"
    )
    options: dict[str, Any] | None = Field(
        default=None, description="运行选项（与智能问数 options 口径一致）；值为 null 的键视为未设置"
    )


class AgentScheduleUpdateRequest(BaseModel):
    """更新智能体定时任务请求（未传字段保持不变）"""

    title: str | None = Field(default=None, min_length=1, max_length=100, description="任务标题")
    prompt: str | None = Field(default=None, min_length=1, max_length=2000, description="任务指令（提示词）")
    schedule_type: Literal["cron", "once"] | None = Field(default=None, description="调度类型")
    conversation_mode: Literal["fixed", "new_each_run"] | None = Field(default=None, description="会话绑定方式")
    conversation_id: str | None = Field(
        default=None, max_length=64, description="绑定的会话ID（切换为指定会话模式时必填）"
    )
    cron_expr: str | None = Field(default=None, max_length=64, description="五字段 cron 表达式")
    plan_time: datetime | None = Field(default=None, description="单次任务的执行时间")
    effective_end_time: datetime | None = Field(
        default=None, description="有效期结束时间；显式传 null 表示清除有效期，不传则保持不变"
    )
    enabled_flag: int | None = Field(default=None, ge=0, le=1, description="启用状态：1-启用，0-停用")
    datasource_id: str | None = Field(
        default=None,
        max_length=128,
        description="执行数据源ID（便捷字段，等价于 options.datasource_id；清除请用 options 补丁传 null）",
    )
    options: dict[str, Any] | None = Field(
        default=None, description="运行选项补丁：只提交要改的键，值为 null 表示清除该键，未提交的键保持不变"
    )


class AgentSchedulePauseRequest(BaseModel):
    """后台全局暂停/恢复定时任务请求"""

    paused: bool = Field(..., description="true-暂停所有调度，false-恢复")
    reason: str | None = Field(default=None, max_length=255, description="暂停原因（可选）")


class AgentScheduleEnabledRequest(BaseModel):
    """后台强制启停单个定时任务请求"""

    enabled_flag: int = Field(..., ge=0, le=1, description="启用状态：1-启用，0-停用")


class ProjectConfigPayload(BaseModel):
    """项目当前可执行配置；由后台管理维护。"""

    project_files: dict[str, str] | None = Field(
        default=None,
        description=(
            "项目只读文件映射，键为项目内相对路径；文本存原文，二进制存 base64 数据封装。"
            "创建时省略视为空项目；更新时省略或传 null 表示不改动已有文件（单文件改走 /files/content）"
        ),
    )
    plugin_names: list[str] = Field(default_factory=list, description="项目绑定的插件名列表")


class ProjectFileWriteRequest(BaseModel):
    """单个项目文件写入请求。"""

    path: str = Field(..., min_length=1, max_length=512, description="项目内相对路径")
    content: str = Field(..., description="文本存原文，二进制存 base64 数据封装")
    original_path: str | None = Field(
        default=None,
        max_length=512,
        description="文件改名时的原路径；设置后服务端在同一锁内完成写入与源文件删除",
    )


class ProjectDirectoryCreateRequest(BaseModel):
    """单个项目目录创建请求。"""

    path: str = Field(..., min_length=1, max_length=512, description="项目内目录相对路径")


class ProjectNodeMoveRequest(BaseModel):
    """项目文件或目录移动、重命名请求。"""

    source_path: str = Field(..., min_length=1, max_length=512, description="源文件或目录相对路径")
    target_path: str = Field(..., min_length=1, max_length=512, description="目标文件或目录相对路径")


class ProjectFileChangeRequest(BaseModel):
    """项目配置保存时附带的一次性文件变更。"""

    path: str = Field(..., min_length=1, max_length=512, description="目标项目内相对路径")
    content: str = Field(..., description="文本存原文，二进制存 base64 数据封装")
    original_path: str | None = Field(
        default=None,
        max_length=512,
        description="文件改名时的原路径；为空表示新增或覆盖目标文件",
    )


class ProjectCreateRequest(ProjectConfigPayload):
    """创建项目请求。"""

    project_name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)


class ProjectUpdateRequest(ProjectCreateRequest):
    """更新项目基本信息与当前执行配置。"""

    file_changes: list[ProjectFileChangeRequest] = Field(
        default_factory=list,
        max_length=200,
        description="与元信息一起原子提交的单文件写入或改名变更",
    )
    delete_paths: list[str] = Field(
        default_factory=list,
        max_length=200,
        description="与元信息一起原子提交的文件删除路径",
    )


class ProjectMemberItem(BaseModel):
    """项目成员授权项。"""

    user_id: str = Field(..., min_length=1, max_length=100)
    user_name: str = Field(default="", max_length=100)


class ProjectMembersReplaceRequest(BaseModel):
    """整体替换项目成员；项目 owner 始终保留。"""

    members: list[ProjectMemberItem] = Field(default_factory=list)


class ChatDataSettingUpsertRequest(BaseModel):
    """后台配置变量覆盖请求（key 限注册表白名单；已软删的 key 自动复用原行恢复）"""

    setting_value: str = Field(..., min_length=1, max_length=2048, description="变量值（字符串存储，按注册类型解析）")


class ChatDataModelUpsertRequest(BaseModel):
    """后台模型注册表保存请求（api_key 必填，只接受 SM4 密文）。

    响应回传 api_key_cipher（编辑时前端自动回填，无需重贴）；落库原样存密文。
    模型参数集中在 params 对象（temperature/context_window/max_output_tokens/
    vlm/thinking），服务端按白名单校验后打包为 params_json 落库，扩参不改表。
    """

    model_id: str = Field("", max_length=128, description="模型请求名（发给上游 API 的 model 参数；同供应商内唯一）")
    provider: str = Field(
        "", max_length=128, description="提供商（如 DeepSeek/阿里云/本地 vLLM，与请求名组成业务唯一键）"
    )
    display_name: str = Field("", max_length=128, description="显示名（空则用 model_id）")
    base_url: str = Field("", max_length=500, description="API Base URL（连接信息只以模型行为准）")
    api_key: str = Field("", max_length=512, description="API Key SM4 密文（必填，base64:base64；明文会被拒绝）")
    params: dict = Field(
        default_factory=dict,
        description=(
            "模型参数 {temperature,context_window,max_output_tokens,vlm,thinking{mode,dialect,"
            "efforts:[\"low\"]|[{'level':'low','value':'minimal'}],default_effort}}；"
            "efforts 支持旧字符串数组与新对象数组（value 缺省=档位同名，参数值可为 string/bool/number）；"
            "关形态参数值由后端按方言固定兜底（reasoning_effort→none、openrouter→enabled:false），"
            "默认开启有档位时由默认档位推导（普通档=默认开；off/none 或未勾=默认关），"
            "无档位 optional（chat_template）可用 default_on 显式开关；off_value 已废弃忽略；"
            "max_output_tokens 必填，缺省取 context_window 的 1/4"
        ),
    )
    enabled: bool | None = Field(None, description="是否启用（不传保持原值；新建缺省启用由服务端落 1）")
    remark: str = Field("", max_length=500, description="备注")


class ChatDataModelDiscoverRequest(BaseModel):
    """后台模型探测请求：用表单连接信息拉取上游 OpenAI 兼容 /models 清单。"""

    base_url: str = Field(..., max_length=500, description="API Base URL")
    api_key: str = Field(..., max_length=512, description="API Key SM4 密文（base64:base64）")


class ChatDataModelEnabledRequest(BaseModel):
    """后台模型启停请求（enabled 必须为严格布尔，防止字符串 "false" 被当真值）。"""

    model_key: str = Field("", max_length=128, description="模型注册键（新 body 接口必填；旧路径接口忽略）")
    enabled: bool = Field(..., description="是否启用（true=启用 false=停用）")


class ChatDataModelKeyRequest(BaseModel):
    """按注册键定位的写操作请求：注册键走 body，避免 URL 路径编码在网关链路上被重复编码。"""

    model_key: str = Field(..., max_length=128, description="模型注册键（服务端生成的唯一引用标识）")


class ChatDataModelUpdateRequest(ChatDataModelUpsertRequest):
    """更新模型请求：保存字段 + 注册键（新接口用 body 传键，旧路径接口保留兼容）。"""

    model_key: str = Field(..., max_length=128, description="模型注册键（不可修改）")


# ============ 表管理相关模型 ============


class TableListResponse(BaseModel):
    """表列表响应"""

    status: Literal["success", "error"] = "success"
    msg: str = ""
    code: int = 2000
    data: dict[str, list[str]] | None = Field(default=None, description="表名列表 {'tables': ['table1', 'table2']}")


class TableInfoRequest(BaseModel):
    """表信息请求"""

    table_name: str = Field(..., description="表名")
    include_ddl: bool = Field(default=False, description="是否包含DDL语句")


class TableInfoResult(BaseModel):
    """表信息结果"""

    table_name: str = Field(..., description="表名")
    description: str = Field(default="", description="表描述")
    columns: list[dict] = Field(default_factory=list, description="列信息列表")
    ddl: str | None = Field(default=None, description="DDL语句")


class TableInfoResponse(BaseModel):
    """表信息响应"""

    status: Literal["success", "error"] = "success"
    msg: str = ""
    code: int = 2000
    data: TableInfoResult | None = None


# ============ 数据库元数据同步模型 ============


class DbConnectionRequest(BaseModel):
    """数据库连接请求（用于获取表列表）"""

    source_type: Literal["hive", "mysql"] = Field(..., description="数据源类型")
    query_executor_type: QueryExecutorType = Field(default="direct", description="查询执行方式: direct | http")
    host: str = Field(default="", description="服务器地址")
    port: int | None = Field(default=None, description="端口（Hive默认10000，MySQL默认3306）")
    database: str = Field(..., description="数据库名")
    org_code: str | None = Field(default=None, description="机构编码")
    org_name: str | None = Field(default=None, description="机构名称")

    @model_validator(mode="after")
    def validate_connection_fields(self) -> "DbConnectionRequest":
        self.host = str(self.host or "").strip()
        self.database = str(self.database or "").strip()
        self.org_code = str(self.org_code or "").strip() or None
        self.org_name = str(self.org_name or "").strip() or None
        if self.query_executor_type == "direct":
            if not self.host:
                raise ValueError("host 不能为空")
        elif not self.org_code:
            raise ValueError("HTTP 模式缺少机构编码")
        elif self.host or self.port is not None:
            raise ValueError("HTTP 模式只填写数据库名，不填写 IP 和端口")
        if not self.database:
            raise ValueError("database 不能为空")
        return self


class DatasourceUpdateRequest(BaseModel):
    """数据源更新请求（元信息）"""

    name: str | None = Field(default=None, description="数据源名称")
    description: str | None = Field(default=None, description="数据源描述")


class DatasourceTableGroupItem(BaseModel):
    """数据源表分组项"""

    table_group_name: str = Field(..., min_length=1, max_length=100, description="表分组名称")
    table_names: list[str] = Field(default_factory=list, description="分组内表名列表")


class DatasourceTableGroupsUpdateRequest(BaseModel):
    """数据源表分组更新请求"""

    groups: list[DatasourceTableGroupItem] = Field(default_factory=list, description="表分组列表")


class DatasourceTableBusinessDescUpdateRequest(BaseModel):
    """数据源表业务说明更新请求"""

    business_desc: str = Field(default="", max_length=255, description="表业务说明")


class DatasourceColumnDictEnumItem(BaseModel):
    """数据源字段字典枚举项"""

    value: str = Field(..., min_length=1, max_length=128, description="枚举值")
    label: str = Field(default="", max_length=255, description="枚举含义")


class DatasourceColumnDictPayload(BaseModel):
    """数据源字段字典内容"""

    # 引用全局枚举（chat_data_meta_global_enum 的 enum_name）；非空时 enum_values 必须为空
    enum_ref: str = Field(default="", max_length=128, description="引用的全局枚举名，空表示使用本地枚举")
    enum_values: list[DatasourceColumnDictEnumItem] = Field(default_factory=list, description="枚举值列表")
    storage_format: str = Field(default="", max_length=255, description="数据存储格式")
    unit: str = Field(default="", max_length=100, description="数值单位")


class DatasourceColumnDictUpdateRequest(BaseModel):
    """数据源字段字典更新请求"""

    model_config = {"populate_by_name": True}

    column_dict: DatasourceColumnDictPayload = Field(
        default_factory=DatasourceColumnDictPayload, alias="dict", description="字段字典"
    )


class DatasourceColumnDictGenerateRequest(BaseModel):
    """数据源字段字典生成请求"""

    text: str = Field(..., min_length=1, max_length=10000, description="用于生成字段字典的文本")


class MetaGlobalEnumItem(BaseModel):
    """全局枚举值项"""

    value: str = Field(..., min_length=1, max_length=128, description="枚举值")
    label: str = Field(default="", max_length=255, description="枚举含义")


class MetaGlobalEnumGenerateRequest(BaseModel):
    """全局枚举值 AI 填充请求（复用字段字典生成链路，无表/字段上下文）"""

    text: str = Field(..., min_length=1, max_length=10000, description="用于提取枚举值的文本")


class MetaGlobalEnumUpsertRequest(BaseModel):
    """全局枚举创建/更新请求（enum_name 由路径参数携带，body 只含内容字段）"""

    business_domain: str = Field(
        default="", max_length=128, description="业务域（如支付业务），空为通用域；不同域同名枚举互相隔离"
    )
    enum_desc: str = Field(default="", max_length=512, description="枚举说明")
    enum_items: list[MetaGlobalEnumItem] = Field(..., min_length=1, description="枚举值列表（非空）")
    # 编辑既有枚举时为 True（允许覆盖内容）；新建/存为模板保持 False，同域同名活跃枚举已存在则拒绝
    allow_overwrite: bool = Field(default=False, description="是否允许覆盖已存在的活跃枚举（仅编辑场景为 True）")


class TableIndexItem(BaseModel):
    """数据源表索引项"""

    index_type: Literal["primary", "unique", "secondary"] = Field(..., description="索引类型")
    index_name: str = Field(default="", max_length=32, description="索引名称")
    columns: list[str] = Field(default_factory=list, max_length=5, description="索引列名列表")


class DatasourceTableIndexesUpdateRequest(BaseModel):
    """数据源表索引配置更新请求（整体覆盖）"""

    indexes: list[TableIndexItem] = Field(default_factory=list, max_length=5, description="索引列表")


class SkillCreateRequest(BaseModel):
    """用户技能创建请求"""

    skill_name: str = Field(..., min_length=3, max_length=64, description="技能英文名称，使用小写字母和中划线")
    skill_title: str = Field(..., min_length=1, max_length=200, description="技能标题")
    skill_desc: str = Field(default="", max_length=1000, description="技能描述")
    skill_category: str = Field(default="custom", max_length=100, description="技能分类")
    visibility_type: Literal["private", "global"] = Field(default="private", description="可见范围")
    content: str = Field(default="", description="SKILL.md 正文或完整内容")


class SkillUpdateRequest(BaseModel):
    """用户技能更新请求"""

    skill_title: str = Field(..., min_length=1, max_length=200, description="技能标题")
    skill_desc: str = Field(default="", max_length=1000, description="技能描述")
    skill_category: str = Field(default="custom", max_length=100, description="技能分类")
    visibility_type: Literal["private", "global"] = Field(default="private", description="可见范围")
    content: str = Field(default="", description="SKILL.md 正文或完整内容")


class SkillFileUpsertRequest(BaseModel):
    """用户技能版本文件保存请求"""

    dir_name: Literal["references", "assets"] = Field(..., description="技能固定目录")
    file_path: str = Field(..., min_length=1, max_length=500, description="目录内相对路径")
    content: str = Field(default="", description="文件内容")


class SkillImportFromWorkspaceRequest(BaseModel):
    """从智能分析工作区导入用户技能"""

    skill_dir_path: str = Field(..., min_length=1, max_length=500, description="工作区技能目录路径")


class ConversationWorkspaceFileSaveRequest(BaseModel):
    """会话工作区文本文件保存请求。"""

    path: str = Field(..., min_length=1, max_length=500, description="工作区规范路径")
    content: str = Field(default="", description="完整文件内容")
    expected_mtime: float = Field(..., ge=0, description="读取时的文件修改时间（秒级 Unix 时间戳）")


class DatasourceSourceItem(BaseModel):
    """数据源连接项"""

    org_name: str = Field(..., min_length=1, max_length=128, description="机构名称")
    org_code: str = Field(..., min_length=1, max_length=128, description="机构编码")
    query_executor_type: QueryExecutorType = Field(..., description="查询执行方式: direct | http")
    host: str = Field(default="", description="主机地址")
    port: int | None = Field(default=None, description="端口")
    database: str = Field(..., min_length=1, description="数据库名")

    @model_validator(mode="after")
    def validate_required_fields(self) -> "DatasourceSourceItem":
        self.org_name = str(self.org_name or "").strip()
        self.org_code = str(self.org_code or "").strip()
        self.host = str(self.host or "").strip()
        self.database = str(self.database or "").strip()
        if not self.org_name:
            raise ValueError("org_name 不能为空")
        if not self.org_code:
            raise ValueError("org_code 不能为空")
        if self.query_executor_type == "direct" and not self.host:
            raise ValueError("host 不能为空")
        if self.query_executor_type == "http" and (self.host or self.port is not None):
            raise ValueError("HTTP 模式只填写数据库名，不填写 IP 和端口")
        if not self.database:
            raise ValueError("database 不能为空")
        return self


class DatasourceGroupCreateRequest(BaseModel):
    """数据源组创建请求"""

    group_name: str = Field(..., min_length=1, max_length=128, description="数据源组名称")
    group_desc: str | None = Field(default=None, description="数据源组描述")
    query_context: str | None = Field(default=None, max_length=20000, description="智能问数说明")
    recommended_questions: list[str] = Field(
        default_factory=list, max_length=MAX_RECOMMENDED_QUESTION_COUNT, description="推荐问题，每条不超过50字"
    )
    source_type: Literal["hive", "mysql"] = Field(..., description="数据源类型")
    template_source: DatasourceSourceItem = Field(..., description="模板数据源连接信息")
    member_sources: list[DatasourceSourceItem] = Field(default_factory=list, description="组内其他成员数据源连接信息")

    @field_validator("recommended_questions", mode="before")
    @classmethod
    def validate_recommended_questions(cls, value: Any) -> list[str]:
        return _normalize_recommended_questions(value)


class DatasourceGroupUpdateRequest(BaseModel):
    """数据源组更新请求"""

    group_name: str = Field(..., min_length=1, max_length=128, description="数据源组名称")
    group_desc: str | None = Field(default=None, description="数据源组描述")
    query_context: str | None = Field(default=None, max_length=20000, description="智能问数说明")
    recommended_questions: list[str] = Field(
        default_factory=list, max_length=MAX_RECOMMENDED_QUESTION_COUNT, description="推荐问题，每条不超过50字"
    )
    source_type: Literal["hive", "mysql"] = Field(..., description="数据源类型")
    template_source: DatasourceSourceItem = Field(..., description="模板数据源连接信息")
    member_sources: list[DatasourceSourceItem] = Field(default_factory=list, description="组内其他成员数据源连接信息")

    @field_validator("recommended_questions", mode="before")
    @classmethod
    def validate_recommended_questions(cls, value: Any) -> list[str]:
        return _normalize_recommended_questions(value)


class DatasourceGroupMetadataSyncRequest(BaseModel):
    """数据源组模板元数据同步请求"""

    template_table_names: list[str] = Field(default_factory=list, description="需要同步的模板表名列表")


# ============ 语义层配置模型 ============


class SemanticMetricPeriod(BaseModel):
    """派生指标固定统计周期"""

    kind: Literal["today", "yesterday", "last_n_days", "this_week", "this_month", "between"] = Field(
        ..., description="周期类型"
    )
    n: int | None = Field(default=None, ge=1, description="last_n_days 的天数 N")
    start: str | None = Field(default=None, description="between 的开始日期 YYYY-MM-DD")
    end: str | None = Field(default=None, description="between 的结束日期 YYYY-MM-DD")
    time_dimension: str | None = Field(default=None, description="用于周期过滤的时间维度名称")


class SemanticMetricFilter(BaseModel):
    """派生指标修饰词过滤"""

    dimension: str = Field(..., description="过滤维度名称")
    operator: str = Field(..., description="操作符，如 '='、'IN'")
    value: str | list[str] = Field(default="", description="筛选值；IN/NOT IN 为字符串数组")

    @field_validator("operator", mode="before")
    @classmethod
    def normalize_operator(cls, value: Any) -> str:
        """操作符统一大写并收敛到 FILTER_OPERATORS 权威集合。"""
        operator = str(value or "=").strip().upper()
        if operator not in FILTER_OPERATORS:
            raise ValueError(f"修饰词过滤操作符不支持: {operator}")
        return operator


class SemanticMetric(BaseModel):
    """语义层指标定义"""

    name: str = Field(..., description="指标名称，如'销售额'")
    field_name: str | None = Field(default=None, description="逻辑字段名（可选，用于区分同一物理字段的多个配置）")
    expression: str = Field(..., description="SQL聚合表达式，如'SUM(amount)'")
    table: str = Field(..., description="所属表名")
    table_alias: str | None = Field(default=None, description="查询表别名；为空时默认等于所属表名")
    data_type: str | None = Field(
        default=None, description="指标结果或源字段类型，如'int'、'decimal(10,2)'、'timestamp'"
    )
    filter: str | None = Field(default=None, description="默认过滤条件，如'is_active=1'")
    description: str | None = Field(default=None, description="指标描述")
    metadata_supplement: str | None = Field(default=None, description="字段级元数据补充说明")
    compare_type: Literal["mom", "yoy"] | None = Field(
        default=None, description="预计算同比/环比指标类型：mom=环比，yoy=同比"
    )
    compare_mode: Literal["trend", "value"] | None = Field(
        default=None, description="预计算同比/环比指标形态：trend=趋势，value=单值"
    )
    base_metric: str | None = Field(
        default=None,
        description="基础指标名称；派生指标为必填（口径来源），预计算同比/环比指标（legacy）亦复用此字段，如'销售额'",
    )
    # 派生/复合指标扩展：metric_kind 缺省（None）即为原子指标
    metric_kind: Literal["derived", "composite"] | None = Field(
        default=None, description="指标类别：derived=派生指标，composite=复合指标，缺省为原子指标"
    )
    period: SemanticMetricPeriod | None = Field(default=None, description="派生指标固定统计周期")
    filters: list[SemanticMetricFilter] | None = Field(default=None, description="派生指标修饰词过滤")
    formula: str | None = Field(default=None, description="复合指标公式，如'{销售额} / {订单数}'")

    @model_validator(mode="after")
    def validate_metric_kind_scoped_fields(self) -> "SemanticMetric":
        """按 metric_kind 分型校验字段归属，避免各类指标口径字段混用。"""
        if self.metric_kind == "derived":
            self._validate_derived_metric_fields()
        elif self.metric_kind == "composite":
            self._validate_composite_metric_fields()
        else:
            self._validate_atomic_metric_fields()
        return self

    def _validate_derived_metric_fields(self) -> None:
        """派生指标：口径由基础指标 + 周期 + 过滤决定，不允许自带 expression。"""
        if not str(self.base_metric or "").strip():
            raise ValueError(f"派生指标 {self.name} 缺少 base_metric 基础指标")
        if str(self.expression or "").strip():
            raise ValueError(f"派生指标 {self.name} 不能配置 expression，口径由基础指标 + 周期 + 过滤决定")

    def _validate_composite_metric_fields(self) -> None:
        """复合指标：口径由 formula 引用的成员决定，不允许 expression / base_metric。"""
        if not str(self.formula or "").strip():
            raise ValueError(f"复合指标 {self.name} 缺少 formula 公式")
        if str(self.expression or "").strip():
            raise ValueError(f"复合指标 {self.name} 不能配置 expression，口径由 formula 决定")
        if str(self.base_metric or "").strip():
            raise ValueError(f"复合指标 {self.name} 不能配置 base_metric，成员由公式引用决定")

    def _validate_atomic_metric_fields(self) -> None:
        """原子指标：必须有 expression，且不得携带派生/复合指标专属字段。"""
        if not str(self.expression or "").strip():
            raise ValueError(f"指标 {self.name} 缺少 expression 聚合表达式")
        if str(self.formula or "").strip():
            raise ValueError(f"原子指标 {self.name} 不能配置 formula（仅复合指标使用）")
        if self.period is not None or self.filters:
            raise ValueError(f"原子指标 {self.name} 不能配置 period/filters（仅派生指标使用）")
        # base_metric 双语义收敛：原子指标上仅允许同比/环比指标使用（旧口径兼容）
        if str(self.base_metric or "").strip() and not (self.compare_type or self.compare_mode):
            raise ValueError(
                f"原子指标 {self.name} 不允许配置 base_metric："
                "仅派生指标或预计算同比/环比指标（需同时配置 compare_type/compare_mode）使用"
            )


class SemanticDimension(BaseModel):
    """语义层维度定义（增强版）"""

    name: str = Field(..., description="维度名称，如'数据库类型'")
    field_name: str | None = Field(default=None, description="逻辑字段名（可选，用于区分同一物理字段的多个配置）")
    column: str = Field(..., description="对应的字段名")
    expression: str | None = Field(default=None, description="SQL表达式，如'DATE(create_time)'")
    table: str = Field(..., description="所属表名")
    table_alias: str | None = Field(default=None, description="查询表别名；为空时默认等于所属表名")
    logical_type: Literal["text", "number", "date", "datetime", "enum"] | None = Field(
        default=None, description="逻辑值类型，用于 DSL 过滤值校验和前端字段类型展示"
    )
    description: str | None = Field(default=None, description="维度描述")
    metadata_supplement: str | None = Field(default=None, description="字段级元数据补充说明")
    mapping: dict[str, str] | None = Field(
        default=None, description="同义词映射（同义词→标准值），如{'mysql':'MySQL', 'pg':'PostgreSQL'}"
    )

    # 新增：过滤增强
    allowed_operators: list[str] | None = Field(
        default=None, description="允许的过滤操作符，如['=', '!=', 'IN', 'NOT IN', '>', '<']，为空则使用默认值"
    )
    allowed_values: list[str] | None = Field(
        default=None, description="预定义的可选值（用于下拉选择），如['MySQL', 'PostgreSQL']"
    )


class SemanticRelationship(BaseModel):
    """语义层表关系定义（改进版 Join）"""

    left_table: str = Field(..., description="左表名")
    right_table: str = Field(..., description="右表名")
    left_alias: str | None = Field(default=None, description="左表查询别名；为空时默认等于左表名")
    right_alias: str | None = Field(default=None, description="右表查询别名；为空时默认等于右表名")
    left_column: str = Field(..., description="左表关联字段")
    right_column: str = Field(..., description="右表关联字段")
    join_conditions: list[dict[str, str]] = Field(
        default_factory=list,
        description="多字段关联条件列表，如[{left_column:'id', right_column:'id'}]；多个条件使用AND",
    )
    relationship_type: Literal["one_to_one", "one_to_many", "many_to_one"] = Field(
        default="one_to_one", description="关系基数：one_to_one/one_to_many/many_to_one"
    )
    join_type: Literal["inner", "left", "right"] = Field(default="left", description="关联类型")


class SemanticConfig(BaseModel):
    """单个语义配置（支持多配置）"""

    id: str = Field(..., description="配置ID")
    name: str = Field(..., description="配置名称，如'数据库集群分析'")
    description: str | None = Field(default=None, description="指标集短描述")
    business_notes: str | None = Field(default=None, description="业务说明/业务知识")
    enabled: bool = Field(default=True, description="是否启用")
    metrics: list[SemanticMetric] = Field(default_factory=list, description="指标列表")
    dimensions: list[SemanticDimension] = Field(default_factory=list, description="维度列表")
    relationships: list[SemanticRelationship] = Field(default_factory=list, description="表关系列表")


class SemanticConfigCreateRequest(BaseModel):
    """创建语义配置请求"""

    name: str = Field(..., description="配置名称")
    description: str | None = Field(default=None, description="指标集短描述")
    business_notes: str | None = Field(default=None, description="业务说明/业务知识")
    enabled: bool = Field(default=True, description="是否启用")
    metrics: list[SemanticMetric] = Field(default_factory=list, description="指标列表")
    dimensions: list[SemanticDimension] = Field(default_factory=list, description="维度列表")
    relationships: list[SemanticRelationship] = Field(default_factory=list, description="表关系列表")


class SemanticOssieImportRequest(BaseModel):
    """Ossie 语义模型导入请求（YAML 全文）"""

    yaml_content: str = Field(..., min_length=1, max_length=2_000_000, description="Ossie YAML 文档全文")
    # 同名冲突处理动作：模型名 → replace（覆盖同名配置内容，强制禁用）/ skip（跳过该模型）。
    # 冲突模型缺省动作时按 skip 处理（保守：不破坏已有配置）；非法值在路由层整体拒绝。
    conflict_actions: dict[str, str] = Field(default_factory=dict, description="同名冲突处理动作: replace/skip")


class SemanticConfigUpdateRequest(BaseModel):
    """更新语义配置请求"""

    name: str | None = Field(default=None, description="配置名称")
    description: str | None = Field(default=None, description="指标集短描述")
    business_notes: str | None = Field(default=None, description="业务说明/业务知识")
    enabled: bool | None = Field(default=None, description="是否启用")
    metrics: list[SemanticMetric] | None = Field(default=None, description="指标列表")
    dimensions: list[SemanticDimension] | None = Field(default=None, description="维度列表")
    relationships: list[SemanticRelationship] | None = Field(default=None, description="表关系列表")


class SemanticConfigBatchToggleRequest(BaseModel):
    """批量切换语义配置启用状态请求"""

    config_ids: list[str] = Field(default_factory=list, description="待切换的指标集 ID 列表")
    enabled: bool = Field(..., description="目标启用状态")


_ALL_LEARNING_SOURCES: list[Literal["agent", "builder", "sql"]] = ["agent", "builder", "sql"]


def _all_learning_sources() -> list[Literal["agent", "builder", "sql"]]:
    return list(_ALL_LEARNING_SOURCES)


class SemanticHistoryLearningRequest(BaseModel):
    """从当前指标集查询历史生成维护建议。"""

    days: int = Field(default=7, ge=1, le=90, description="学习最近多少天的历史")
    limit: int = Field(default=50, ge=1, le=200, description="最大学习历史条数")
    sources: list[Literal["agent", "builder", "sql"]] = Field(
        default_factory=_all_learning_sources, description="学习来源"
    )
    include_failed: bool = Field(default=True, description="是否包含失败的智能问数/可视化查询")


class AgentEvaluationCaseItem(BaseModel):
    """评测集单条用例。"""

    case_no: str = Field(default="", max_length=32, description="用例编号；为空时按位置生成")
    question_text: str = Field(..., min_length=1, max_length=4000, description="问题")
    expected_answer: str = Field(..., min_length=1, max_length=20_000, description="标准答案")
    remark_text: str = Field(default="", max_length=500, description="备注")
    sort_no: int = Field(default=0, ge=0, description="排序号")

    @field_validator("case_no", "question_text", "expected_answer", "remark_text", mode="before")
    @classmethod
    def _strip_agent_evaluation_case_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class AgentEvaluationCaseSetSaveRequest(BaseModel):
    """保存智能体评测集请求。"""

    case_set_id: str | None = Field(default=None, max_length=64, description="评测集稳定 ID；为空时新建")
    case_set_name: str = Field(..., min_length=1, max_length=128, description="评测集名称")
    cases: list[AgentEvaluationCaseItem] = Field(..., min_length=1, max_length=1000, description="评测用例列表")

    @field_validator("case_set_id", "case_set_name", mode="before")
    @classmethod
    def _strip_agent_evaluation_case_set_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("case_set_id", mode="after")
    @classmethod
    def _empty_case_set_id_as_none(cls, value: str | None) -> str | None:
        return value or None


class AgentEvaluationRunCreateRequest(BaseModel):
    """创建人工智能体测试记录。"""

    case_set_id: str = Field(..., min_length=1, max_length=64, description="评测集 ID")
    task_description: str = Field(..., min_length=1, max_length=128, description="本次测试的目的和范围")

    @field_validator("case_set_id", "task_description", mode="before")
    @classmethod
    def _strip_agent_evaluation_run_create_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


AgentEvaluationTaskStatus = Literal["not_started", "in_progress", "completed"]
AgentEvaluationResultStatus = Literal["not_run", "passed", "failed"]


class AgentEvaluationRunResultItem(BaseModel):
    """单条用例的人工测试结果。"""

    case_no: str = Field(..., min_length=1, max_length=32, description="用例编号")
    actual_answer: str = Field(default="", max_length=20_000, description="实际结果")
    result_status: AgentEvaluationResultStatus = Field(default="not_run", description="结果：未测/通过/不通过")
    fail_reason: str = Field(default="", max_length=500, description="不通过原因")

    @field_validator("case_no", "actual_answer", "fail_reason", mode="before")
    @classmethod
    def _strip_agent_evaluation_result_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class AgentEvaluationRunSaveRequest(BaseModel):
    """保存人工测试记录。"""

    task_description: str = Field(..., min_length=1, max_length=128, description="本次测试的目的和范围")
    env_description: str = Field(..., min_length=1, max_length=1000, description="测试环境说明")
    task_status: AgentEvaluationTaskStatus = Field(..., description="任务状态：未开始、进行中或已完成")
    task_result: str = Field(..., max_length=2_000_000, description="批次整体备注，可先留空")
    results: list[AgentEvaluationRunResultItem] | None = Field(
        default=None, max_length=1000, description="逐条用例结果；不传则不更新"
    )

    @field_validator("task_description", "env_description", "task_result", mode="before")
    @classmethod
    def _strip_agent_evaluation_run_save_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class AgentEvaluationTaskStatusUpdateRequest(BaseModel):
    """更新评测任务状态。"""

    task_status: AgentEvaluationTaskStatus = Field(..., description="任务状态：未开始、进行中或已完成")


# ============ 树形过滤条件模型（参考 Cube.js 设计）============

# 使用 ForwardRef 解决循环引用
FilterConditionRef = ForwardRef("FilterCondition")


class LeafFilter(BaseModel):
    """叶子过滤条件（单个维度的过滤）"""

    dimension: str = Field(..., description="维度名称")
    operator: str = Field(default="=", description="操作符：=, !=, >, <, >=, <=, IN, NOT IN, LIKE, NOT LIKE")
    value: str | int | float | list[str | int | float] = Field(..., description="过滤值，IN/NOT IN 操作符使用列表")


class AndFilter(BaseModel):
    """AND 组合过滤条件（所有子条件都要满足）"""

    model_config = {"populate_by_name": True}

    and_: list["FilterCondition"] = Field(..., alias="and", description="子条件列表，所有条件都要满足")


class OrFilter(BaseModel):
    """OR 组合过滤条件（任一子条件满足即可）"""

    model_config = {"populate_by_name": True}

    or_: list["FilterCondition"] = Field(..., alias="or", description="子条件列表，任一条件满足即可")


# FilterCondition 是联合类型：可以是叶子节点、AND 节点或 OR 节点
FilterCondition = LeafFilter | AndFilter | OrFilter

# 更新前向引用
AndFilter.model_rebuild()
OrFilter.model_rebuild()


# ============ 语义工具输入模型 ============


class ExecuteSemanticInput(BaseModel):
    """语义查询执行工具的输入参数（供 LangGraph Agent 工具使用）"""

    model_config = {"extra": "ignore"}
    semantic_config_id: str = Field(
        ...,
        min_length=1,
        description="本次 DSL 使用的指标集 ID；语义模型检索方式以当前加载的查询技能为准",
    )
    dsl: dict[str, Any] = Field(
        ...,
        description="""完整语义 DSL 对象，必须包含在 dsl 参数内，不要把 metrics、dimensions、filters 等字段放在工具顶层。
DSL 字段包括 metrics、dimensions、filters、having、order_by、limit、offset。
dimensions 支持简单字符串和 {"name":"时间维度名","time_grain":"month"}。
filters 使用 SQL 风格操作符，如 =、!=、>、>=、IN、LIKE、BETWEEN、IS NULL；支持 and/or 树和 left/right 结构化表达式。
having 只用于聚合结果过滤。""",
    )

    @model_validator(mode="before")
    @classmethod
    def reject_legacy_mode(cls, data: Any) -> Any:
        """显式拒绝已废弃的 mode 参数，同时允许工具运行时注入的内部字段。"""
        if isinstance(data, dict) and "mode" in data:
            raise ValueError("参数 mode 已废弃，请移除 mode 字段")
        return data


# ============ Agent 工具输入模型 ============


class SemanticQueryInput(BaseModel):
    """查询工具输入：常规使用 DSL 模式，无法表达时使用 SQL 模式。"""

    dsl: dict[str, Any] | None = Field(
        default=None,
        description="DSL 模式专用：完整语义 DSL，包含 metrics、dimensions、filters、having、order_by、limit、offset；operator 使用 SQL 风格操作符，不使用 equals/notEquals；与顶层 sql 二选一，不要传 mode",
    )
    sql: str | None = Field(
        default=None,
        description="SQL 模式专用：仅当 DSL 模式明确无法表达查询结构时使用的只读 SQL；直接执行且不调用 validate_dsl 校验；与顶层 dsl 二选一，不要传 mode",
    )
    semantic_config_id: str = Field(
        ...,
        min_length=1,
        description="本次查询使用的指标集 ID，来自物化语义模型的检索结果",
    )
    member_datasource_ids: list[str] = Field(
        ...,
        min_length=1,
        description='本次查询要执行的成员数据源 ID 列表（JSON 字符串数组，单个机构也传数组，如 ["ORG_CODE1"]）；必须从 list_execution_targets 返回的当前可用执行对象中选择',
    )
    intent: str = Field(
        default="",
        description="一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示",
    )

    @field_validator("dsl", mode="before")
    @classmethod
    def normalize_dsl(cls, value: Any) -> Any:
        if value is None:
            return None
        return _normalize_json_object(value, "dsl")


class _ValidateDslActionPayload(BaseModel):
    """``validate_dsl`` 的入参结构：校验单个查询 DSL，返回编译后 SQL（不执行）。"""

    dsl: dict[str, Any] = Field(..., description="单个查询 DSL 对象")
    semantic_config_id: str = Field(..., min_length=1, description="本次校验使用的语义模型 ID")

    @field_validator("dsl", mode="before")
    @classmethod
    def normalize_dsl(cls, value: Any) -> Any:
        if value is None:
            return None
        return _normalize_json_object(value, "dsl")


class _ListExecutionTargetsActionPayload(BaseModel):
    """``list_execution_targets`` 的入参结构：实时获取当前用户可用执行对象。

    无业务参数：范围完全由服务端会话上下文（datasource_id + user_id）决定，
    模型不可指定、也不可缩小——这是防越权的一部分。
    """


class _ExecuteSqlActionPayload(BaseModel):
    """``execute_sql`` 的入参结构：本体回退用的单条只读 SQL，不依赖语义模型。"""

    sql: str = Field(..., min_length=1, max_length=20000, description="单条只读 SQL")
    member_datasource_ids: list[str] | None = Field(
        default=None, max_length=20, description="执行成员；不传由服务端按授权范围选择"
    )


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


# action -> action_payload 校验模型。新增 action 时在此登记对应 payload 模型，
# 入参校验与 handler 内的解析共用同一张表，保证两处口径一致。
QUERY_ACTION_PAYLOAD_MODELS: dict[str, type[BaseModel]] = {
    "validate_dsl": _ValidateDslActionPayload,
    "execute_query": SemanticQueryInput,
    "execute_sql": _ExecuteSqlActionPayload,
    "list_execution_targets": _ListExecutionTargetsActionPayload,
    "ontology_query": OntologyQueryActionPayload,
}


def validate_query_action_payload(action: str, action_payload: dict[str, Any]) -> Any:
    """按 action 校验 ``action_payload``，返回已验证的 payload 模型实例。

    与 handler 内的解析共用 :data:`QUERY_ACTION_PAYLOAD_MODELS` 一张表，
    保证入参校验与 handler 解析口径一致。
    """
    payload_model = QUERY_ACTION_PAYLOAD_MODELS.get(action)
    if payload_model is None:
        raise ValueError(f"不支持的 action: {action}")
    try:
        payload = payload_model.model_validate(action_payload)
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in error.get('loc', ())) or 'action_payload'}: {error.get('msg', '')}"
            for error in exc.errors()
        )
        hint = ""
        if "member_datasource_ids" in detail:
            hint = '；member_datasource_ids 必须传 ID 字符串数组，如 ["ORG_CODE1"]，不要传对象或裸字符串'
        raise ValueError(f"action={action} 的 action_payload 校验失败：{detail}{hint}") from None
    if action == "execute_query":
        # SemanticQueryInput 只做字段级校验；dsl/sql 二选一在此统一拦截
        query_payload = cast(SemanticQueryInput, payload)
        has_dsl = query_payload.dsl is not None
        has_sql = bool(str(query_payload.sql or "").strip())
        if has_dsl == has_sql:
            raise ValueError("action=execute_query 必须且只能传入 dsl 或 sql 其中一个")
    return payload


# ============ Dashboard 模型 ============


class DashboardCreateRequest(BaseModel):
    """创建大屏请求"""

    name: str = Field(..., description="大屏名称")
    description: str | None = Field(default=None, description="大屏描述")
    datasource_id: str | None = Field(default=None, description="数据源ID")
    theme: Literal["light", "dark"] = Field(default="light", description="主题")


class DashboardUpdateRequest(BaseModel):
    """更新大屏请求"""

    name: str | None = Field(default=None, description="大屏名称")
    description: str | None = Field(default=None, description="大屏描述")
    theme: Literal["light", "dark"] | None = Field(default=None, description="主题")
    background_id: str | None = Field(default=None, description="背景图片ID")


class PanelCreateRequest(BaseModel):
    """创建面板请求"""

    name: str | None = Field(default=None, description="面板名称（可选，缺省时服务端使用本地兜底名称）")
    sql: str = Field(..., description="SQL查询语句")
    chart_type: ChartType = Field(default="table", description="图表类型")
    chart_config: dict | None = Field(default=None, description="图表配置")
    layout_x: int | None = Field(default=None, description="布局X位置，不指定则自动放到最下方")
    layout_y: int | None = Field(default=None, description="布局Y位置，不指定则自动放到最下方")
    layout_w: int = Field(default=6, description="布局宽度(1-12)")
    layout_h: int = Field(default=4, description="布局高度")
    refresh_interval: int | None = Field(default=None, description="刷新间隔(秒)")
    source_thread_id: str | None = Field(default=None, description="来源会话ID")
    datasource_id: str | None = Field(default=None, description="数据源ID")
    member_datasource_id: str | None = Field(default=None, description="成员数据源ID")


class DashboardFromSpecRequest(BaseModel):
    """根据 AI 看板规格创建大屏请求"""

    model_config = ConfigDict(extra="forbid")

    dashboard_spec: dict[str, Any] = Field(..., description="AI 生成并经服务端校验的看板规格")
    datasource_id: str | None = Field(default=None, description="数据源ID")
    conversation_id: str | None = Field(default=None, description="来源会话ID")


class PanelBatchExecuteRequest(BaseModel):
    """批量执行面板请求"""

    panel_ids: list[str] = Field(default_factory=list, description="面板ID列表，为空时执行当前看板全部面板")
    panel_member_datasource_ids: dict[str, str] = Field(
        default_factory=dict, description="按面板指定执行成员的映射，key 为 panel_id，value 为 member_datasource_id"
    )


class PanelNameGenerateRequest(BaseModel):
    """生成面板标题请求"""

    sql: str = Field(..., description="SQL查询语句")
    chart_type: ChartType = Field(default="table", description="图表类型")
    name: str | None = Field(default=None, description="用户显式传入的名称，存在时优先使用")


class PanelUpdateRequest(BaseModel):
    """更新面板请求"""

    name: str | None = Field(default=None, description="面板名称")
    sql: str | None = Field(default=None, description="SQL查询语句")
    chart_type: ChartType | None = Field(default=None, description="图表类型")
    chart_config: dict | None = Field(default=None, description="图表配置")
    layout_x: int | None = Field(default=None, description="布局X位置")
    layout_y: int | None = Field(default=None, description="布局Y位置")
    layout_w: int | None = Field(default=None, description="布局宽度")
    layout_h: int | None = Field(default=None, description="布局高度")
    refresh_interval: int | None = Field(default=None, description="刷新间隔(秒)")
    member_datasource_id: str | None = Field(default=None, description="成员数据源ID")


class LayoutUpdateRequest(BaseModel):
    """批量更新布局请求"""

    layouts: list[dict] = Field(..., description="布局列表 [{'panel_id': 'xxx', 'x': 0, 'y': 0, 'w': 6, 'h': 4}, ...]")


# ============ 本体管理模型 ============


class OntologyUpsertRequest(BaseModel):
    """本体创建/编辑请求（本体名由路径参数携带；纯语义容器不绑数据源组）"""

    display_name: str = Field(default="", max_length=128, description="展示名，缺省用本体名")
    description: str = Field(default="", max_length=512, description="本体描述")
    allow_overwrite: bool = Field(default=False, description="编辑既有活跃本体时为 True")


class OntologyModelingPreviewRequest(BaseModel):
    """物理源本体建模文件预览请求。"""

    content: str = Field(..., min_length=1, max_length=2_000_000, description="YAML 建模文件全文")


class OntologyModelingApplyRequest(OntologyModelingPreviewRequest):
    """确认应用建模文件；摘要必须来自同一文件的 preview 响应。"""

    expected_digest: str = Field(..., min_length=64, max_length=64, description="预览返回的 SHA-256 摘要")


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
    description: str = Field(default="", max_length=1024, description="属性描述")
    value_type: Literal["String", "Integer", "Decimal", "Boolean", "Date", "DateTime", "enum"] = Field(
        default="String",
        description=(
            "值类型：内建类型或 enum（枚举值由映射物理列的数据字典提供）；"
            "表达式派生由调用方声明内建类型，旧关系型派生由服务端推导"
        ),
    )
    enum_ref: str = Field(
        default="",
        max_length=260,
        description=('兼容字段。物化时 enum 以物理列数据字典为准；仅历史数据可保留 "enum_name" 或 "domain:enum_name"'),
    )
    render_hints: dict[str, bool] = Field(
        default_factory=dict, description="渲染提示: searchable/sortable/low_cardinality"
    )
    is_identifier: bool = Field(default=False, description="标识属性：参与对象类型主键组合（业务主键，禁自增行号）")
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
    children: list["OntologyWhere"] = Field(default_factory=list, max_length=50, description="组子条件")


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
    description: str = Field(default="", max_length=1024, description="对象类型描述")
    ontology_id: int | None = Field(default=None, description="本体ID（纯导航归属），缺省=未挂本体")
    write_mode: Literal["read_only", "action_writable", "action_created"] = Field(
        default="read_only",
        description="写性（对齐 Palantir Edits toggle，默认只读）：read_only=只读；action_writable=允许 Action 覆盖层编辑；action_created=动作对象（无源，仅由 Action 创建）",
    )
    conflict_resolution: Literal["apply_user_edits", "apply_most_recent_value"] = Field(
        default="apply_user_edits",
        description=(
            "读时冲突解决（对齐 Palantir 两档命名，默认用户编辑胜出）："
            "apply_user_edits=覆盖值恒胜；apply_most_recent_value=比较覆盖生效时间与数据源 timestamp 属性"
        ),
    )
    conflict_timestamp_property: str = Field(
        default="",
        max_length=128,
        description="apply_most_recent_value 时用于比较的 DateTime 属性（必须是绑定到数据源的存储属性）",
    )
    properties: list[OntologyPropertyItem] = Field(..., min_length=1, description="属性集（整体提交）")
    allow_overwrite: bool = Field(default=False, description="编辑既有活跃对象类型时为 True")
    confirm_destructive: bool = Field(default=False, description="破坏性变更（映射/主键/标题键变更）显式确认")


class OntologyObjectTypeStatusRequest(BaseModel):
    """本体对象类型状态迁移请求"""

    status: Literal["draft", "experimental", "certified", "deprecated"] = Field(..., description="目标状态")
    deprecation_reason: str = Field(default="", max_length=512, description="废弃原因，status=deprecated 时必填")
    deprecated_until: str = Field(default="", max_length=19, description="废弃删除期限（YYYY-MM-DD HH:MM:SS），可选")
    successor_object_type_name: str = Field(default="", max_length=128, description="替代对象类型API名，可选但必须存在")
    confirm_destructive: bool = Field(
        default=False,
        description="破坏性变更确认；certified 降级到 experimental/draft 时必传 true（将解除主键/标题键/属性冻结）",
    )


class OntologyObjectTypeOntologyRequest(BaseModel):
    """本体对象类型归属变更请求（拖拽换本体等窄写路径；null=移出本体）"""

    ontology_id: int | None = Field(default=None, description="目标本体主键；null=移出本体")


class OntologyRelationTypeStatusRequest(BaseModel):
    """本体关系类型状态迁移请求（deprecated 仅随对象类型级联，不接受手动迁移）"""

    status: Literal["draft", "experimental", "certified"] = Field(
        ..., description="目标状态（上限=两侧对象类型状态的较低者，关系类型不得高于任一端）"
    )


class OntologyRelationTypeUpsertRequest(BaseModel):
    """本体关系类型创建/编辑请求（relation_type_name 由路径参数携带）"""

    from_object_type_name: str = Field(..., min_length=1, max_length=128, description="起始对象类型API名")
    to_object_type_name: str = Field(..., min_length=1, max_length=128, description="目标对象类型API名")
    multiplicity: Literal["many_to_one", "one_to_one"] = Field(
        default="many_to_one", description="基数（多对多走 junction 对象类型表达）"
    )
    from_columns: list[str] = Field(..., min_length=1, description="起始侧关联列（属性API名）")
    to_columns: list[str] = Field(..., min_length=1, description="目标侧关联列（必须引用对方标识属性）")
    from_display_name: str = Field(default="", max_length=128, description="正向方向展示名")
    to_display_name: str = Field(default="", max_length=128, description="反向方向展示名")
    from_verbalize: str = Field(default="", max_length=512, description='正向自然语言模式串，如 "{from} 归属于 {to}"')
    to_verbalize: str = Field(default="", max_length=512, description="反向自然语言模式串")
    description: str = Field(default="", max_length=1024, description="关系类型描述")
    allow_overwrite: bool = Field(default=False, description="编辑既有关系类型时为 True")
    confirm_destructive: bool = Field(default=False, description="破坏性变更（连接对象类型/关联列/基数变更）显式确认")


class OntologyActionTypeParameterItem(BaseModel):
    """Action Type 参数定义（当前支持内建值类型）"""

    name: str = Field(..., min_length=1, max_length=128, description="参数API名")
    type: Literal["String", "Integer", "Decimal", "Boolean", "Date", "DateTime"] = Field(..., description="参数值类型")
    required: bool = Field(default=True, description="是否必填")
    description: str = Field(default="", max_length=512, description="参数说明")


class OntologyActionTypeEditValue(BaseModel):
    """Action Type 编辑值来源：参数引用或静态值"""

    kind: Literal["parameter", "static"] = Field(..., description="值来源")
    parameter: str | None = Field(default=None, max_length=128, description="kind=parameter 时的参数名")
    value: Any | None = Field(default=None, description="kind=static 时的静态值")


class OntologyActionTypeSetPropertyEdit(BaseModel):
    """set_property 编辑项：改目标对象属性（write_mode=action_writable/action_created）"""

    operation: Literal["set_property"] = Field(default="set_property", description="编辑操作")
    property: str = Field(..., min_length=1, max_length=128, description="目标对象属性API名")
    value: OntologyActionTypeEditValue = Field(..., description="新值来源")


class OntologyActionTypeCreateObjectPropertyItem(BaseModel):
    """create_object 属性值项：标识属性必填（服务端校验）"""

    property: str = Field(..., min_length=1, max_length=128, description="动作对象属性API名")
    value: OntologyActionTypeEditValue = Field(..., description="值来源")


class OntologyActionTypeCreateObjectEdit(BaseModel):
    """create_object 编辑项：创建动作对象（要求 write_mode=action_created，单独一条）"""

    operation: Literal["create_object"] = Field(..., description="编辑操作")
    properties: list[OntologyActionTypeCreateObjectPropertyItem] = Field(
        ..., min_length=1, description="动作对象属性值集"
    )


class OntologyActionTypeDeleteObjectEdit(BaseModel):
    """delete_object 编辑项：删除目标对象（官方 Delete object(s) 规则，单独一条）

    删除不是编辑：对象不可见、编辑值保留；同主键重建属新实例，不继承旧编辑。
    """

    operation: Literal["delete_object"] = Field(..., description="编辑操作")


OntologyActionTypeEditItem = (
    OntologyActionTypeSetPropertyEdit | OntologyActionTypeCreateObjectEdit | OntologyActionTypeDeleteObjectEdit
)
"""编辑项联合类型：set_property（属性覆盖）/ create_object（创建对象）/ delete_object（删除对象），不可混合。"""


class OntologyActionSubmissionSubject(BaseModel):
    """提交条件的判定主体：参数或目标对象属性（对齐官方 Current user/Parameter 模板子集）"""

    kind: Literal["parameter", "object_property"] = Field(..., description="主体类型")
    name: str | None = Field(default=None, max_length=128, description="kind=parameter 时的参数名")
    property: str | None = Field(default=None, max_length=128, description="kind=object_property 时的属性API名")


class OntologyActionSubmissionCondition(BaseModel):
    """单条提交条件：主体 + 算子 + 比较值 + 失败文案"""

    subject: OntologyActionSubmissionSubject = Field(..., description="判定主体")
    operator: Literal["is", "is_not", "gt", "gte", "lt", "lte", "in", "includes_any", "is_null", "is_not_null"] = Field(
        ..., description="比较算子"
    )
    value: OntologyActionTypeEditValue | None = Field(default=None, description="比较值（is_null/is_not_null 时省略）")
    failure_message: str = Field(..., min_length=1, max_length=512, description="不满足时展示给用户的文案")


class OntologyActionSubmissionCriteria(BaseModel):
    """提交条件：决定这次提交允不允许（对齐官方 submission criteria）"""

    logic: Literal["all", "any"] = Field(default="all", description="条件组合逻辑")
    conditions: list[OntologyActionSubmissionCondition] = Field(..., min_length=1, max_length=10, description="条件项")


class OntologyActionTypeUpsertRequest(BaseModel):
    """Action Type 创建/编辑请求（action_type_name 由路径参数携带）"""

    object_type_name: str = Field(..., min_length=1, max_length=128, description="目标对象类型API名")
    display_name: str = Field(default="", max_length=128, description="展示名")
    description: str = Field(default="", max_length=1024, description="描述")
    parameters: list[OntologyActionTypeParameterItem] = Field(..., min_length=1, description="参数定义")
    edits: list[OntologyActionTypeEditItem] = Field(..., min_length=1, description="编辑定义")
    submission_criteria: OntologyActionSubmissionCriteria | None = Field(
        default=None, description="提交条件（为空表示无前置条件）"
    )
    status: Literal["draft", "experimental", "certified"] = Field(default="draft", description="生命周期状态")
    allow_overwrite: bool = Field(default=False, description="编辑既有活跃 Action Type 时为 True")


class OntologyActionTypeTestRunRequest(BaseModel):
    """Action Type 试运行请求（只算不写：不落覆盖层、不产生执行记录）"""

    parameters: dict[str, Any] = Field(default_factory=dict, description="参数值")
    object_key: str = Field(
        default="",
        max_length=512,
        description="目标对象主键；传了才计算 current/proposed 差异与提交条件结果",
    )


class OntologyActionTypeExecuteRequest(BaseModel):
    """Action Type 执行请求（写对象属性覆盖层/动作对象表 + 执行审计；不直接改源库）"""

    object_key: str = Field(
        default="",
        max_length=512,
        description="对象主键值（set_property 必填；create_object 留空，标识值来自参数）",
    )
    parameters: dict[str, Any] = Field(default_factory=dict, description="Action 参数值")
    idempotency_key: str = Field(
        default="", max_length=64, description="幂等键（可选）：相同键重复提交返回既有执行，不再重复写入"
    )
    expected_baseline: str = Field(
        default="",
        max_length=80,
        description=(
            "可选：试运行返回的 baseline.row_hash。传了就在写事务前重算并比对，"
            "不一致即整单取消（对齐官方对象级写写冲突）"
        ),
    )
    conflict_check_level: Literal["object", "property", "off"] = Field(
        default="object",
        description="冲突检测级别：object=任一被绑定属性变化即冲突（官方口径）；property=仅被编辑属性；off=不检测",
    )


class OntologySourceBindingRequest(BaseModel):
    """对象类型数据源绑定请求；对象属性直接映射物理列。"""

    datasource_group_id: str = Field(..., min_length=1, max_length=128, description="数据源组 ID")
    physical_table: str = Field(..., min_length=1, max_length=256, description="物理表或 View 名")
    source_kind: Literal["table", "view"] = Field(..., description="来源类型")
    column_mappings: dict[str, str] = Field(default_factory=dict, description="{对象属性API名: 物理列名}")
