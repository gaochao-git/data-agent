"""智能体后台管理请求模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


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


class ProjectAssetRefreshRequest(BaseModel):
    """项目资产刷新请求；覆盖已有文件与删除文件必须显式确认。"""

    confirm_delete: bool = Field(default=False, description="确认删除平台不再生成的文件")
    overwrite_conflicts: bool = Field(default=False, description="确认覆盖已存在且内容不同的文件")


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
    """创建项目请求。

    项目来源二选一：``bindings`` 非空表示来源型项目，创建时按绑定物化资产文件；
    ``project_files`` 非空表示目录型项目。
    """

    project_name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=255)
    bindings: dict[str, str | list[str]] = Field(
        default_factory=dict,
        description=(
            "绑定的业务来源键值，键名由业务端口声明、至多一个；值可传单值或字符串数组"
            "（如多个数据源组）；非空时创建即物化该来源资产，且不能同时提交 project_files"
        ),
    )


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


class ProjectPermissionItem(BaseModel):
    """项目访问授权项；成员身份以用户名唯一标识。"""

    user_name: str = Field(..., min_length=1, max_length=100)
    remark_text: str = Field(default="", max_length=255, description="成员备注，可选")


class ProjectPermissionsReplaceRequest(BaseModel):
    """整体替换项目访问授权；负责人不保留特权，未提交的授权会被移除。"""

    permissions: list[ProjectPermissionItem] = Field(default_factory=list)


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
    project_id: str | None = Field(
        default=None,
        max_length=128,
        description="执行项目ID（创建时的便捷字段，等价于 options.project_id；仅 new_each_run 生效）",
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
    project_id: str | None = Field(
        default=None,
        max_length=128,
        description="执行项目ID（便捷字段，等价于 options.project_id；清除请用 options 补丁传 null；仅 new_each_run 生效）",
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
