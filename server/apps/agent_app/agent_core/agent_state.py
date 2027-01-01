"""ChatData 单一 Agent 的运行态定义。"""

from typing import Annotated, Any, Required, TypeAlias

from langchain.agents import AgentState
from langchain_core.messages import AnyMessage
from langgraph.channels import DeltaChannel
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


def merge_context_compression_events(
    existing: list[dict] | None,
    new: list[dict] | None,
) -> list[dict]:
    """追加压缩分界事件，并按稳定 ID 去重以支持流重试。"""
    merged: list[dict] = []
    event_ids: set[str] = set()
    for event in [*(existing or []), *(new or [])]:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("id") or "").strip()
        if not event_id or event_id in event_ids:
            continue
        event_ids.add(event_id)
        merged.append(event)
    return merged


def replace_approval_decisions(
    existing: dict[str, str] | None,
    new: dict[str, str] | None,
) -> dict[str, str]:
    """按轮替换审批决策（tool_call_id → allow/deny）。

    每次模型响应后 ``after_model`` 都会重写本字段：本轮无待审批调用时写空字典，
    避免长会话把历史 tool_call_id 累积进 checkpoint。
    """
    _ = existing
    return {str(key): str(value) for key, value in (new or {}).items() if str(key or "").strip()}


def merge_loaded_tool_names(
    existing: list[str] | None,
    new: list[str] | None,
) -> list[str]:
    """追加按需加载的 MCP 工具名，保持首次加载顺序并去重。"""
    return merge_string_names(existing, new)


def merge_loaded_skill_names(
    existing: list[str] | None,
    new: list[str] | None,
) -> list[str]:
    """追加已加载技能名，保持首次加载顺序并去重。

    技能门禁的唯一状态来源：由 ``load_skill`` 成功路径写入，不从模型可见文本反推。
    """
    return merge_string_names(existing, new)


def merge_string_names(
    existing: list[str] | None,
    new: list[str] | None,
) -> list[str]:
    """字符串名列表的通用合并：去空白、去重、保持首次出现顺序。"""
    merged: list[str] = []
    seen: set[str] = set()
    for name in [*(existing or []), *(new or [])]:
        normalized = str(name or "").strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        merged.append(normalized)
    return merged


class ConversationWorkspaceContext(TypedDict, total=False):
    """当前会话工作区；只保存可序列化的配置。"""

    workspace_root: str
    workspace_backend: str


class ChatDataRunContext(TypedDict, total=False):
    """单次 run 的只读运行上下文（不进 checkpoint）。

    身份类信息由调用方在 invoke 时通过 ``context=`` 注入，工具经
    ``ToolRuntime`` 读取；state 不承载身份，也没有兜底字段。
    """

    user_id: str
    operator_name: str
    project_id: str
    project_name: str


def delta_messages_reducer(
    state: list[AnyMessage] | None,
    writes: list[Any],
) -> list[AnyMessage]:
    """DeltaChannel 批量 reducer 适配层。

    DeltaChannel 契约：reducer(state, [w1, w2, ...])，wi 是单次写入的值——
    对 messages 即节点返回的整批消息（list 或单条）。add_messages 只接受
    一批消息，不能直接作为 DeltaChannel reducer（会把整批列表再包一层）。
    这里按写入顺序逐次 fold，等价于原生 LastValue 通道的行为，满足
    DeltaChannel 要求的批量结合律。
    """
    # add_messages 标注返回 Messages 联合（运行时恒为 list），以 Any 承接
    # 避免 list 不变性引发的类型摩擦，边界仍由函数签名约束为 list[AnyMessage]。
    result: Any = list(state or [])
    for write in writes:
        result = add_messages(result, write)
    return list(result)


# LangGraph 运行期按 Annotated 元数据识别通道；PEP 695 的 type 别名是延迟展开的，
# 会被这里识别成 LastValue，因此必须保留 eager 的 TypeAlias。
ChatDataDeltaMessages: TypeAlias = Annotated[  # noqa: UP040 - LangGraph 需要 eager Annotated 类型
    list[AnyMessage],
    DeltaChannel(reducer=delta_messages_reducer, snapshot_frequency=25),
]


class ChatDataSharedState(TypedDict, total=False):
    """主图与子图共享的业务状态字段。

    只抽业务字段与 reducer，不包含 ``messages`` 通道：主图与子图各自在 State
    中把 messages 覆盖为 DeltaChannel（同一 reducer 与快照频率）；子图仍保留
    独立 checkpointer。
    """

    conversation_id: str | None
    token_usage: dict[str, Any] | None
    context_compression: dict[str, Any] | None
    context_summary: str | None
    context_compression_events: Annotated[list[dict[str, Any]], merge_context_compression_events]
    # 已加载 MCP 工具：mcp_tool_load 成功结果写入；mcp_tool_call 门禁只认该字段。
    loaded_tool_names: Annotated[list[str], merge_loaded_tool_names]
    # 已加载技能：load_skill 成功路径写入；压缩/跨机器不丢，门禁只认该字段。
    loaded_skills: Annotated[list[str], merge_loaded_skill_names]
    # 本轮审批决策：after_model 批量中断后写入，wrap_tool_call 执行前消费。
    approval_decisions: Annotated[dict[str, str], replace_approval_decisions]
    workspace: ConversationWorkspaceContext


class ChatDataAgentState(AgentState, ChatDataSharedState, total=False):
    """主图 ChatData Agent 状态。

    messages 覆盖为 DeltaChannel（beta）：checkpoint 每步只写增量、每 25 步
    落一次全量快照，避免长会话全量快照 O(N²) 膨胀。add_messages 满足
    DeltaChannel 要求的批量结合律；压缩/子代理的 RemoveMessage(REMOVE_ALL)
    整体替换按哨兵清空、不依赖消息 id，重放语义保持一致。代价：恢复重建的
    消息对象 id 可能与 live 不同（无 id 消息由 add_messages 随机补 id），
    主图不按消息 id 消费 checkpoint state；子图 trail 依赖消息 id，
    由 langchain-core 1.9 默认分配的消息 id 保障。

    已知偏差：langgraph-checkpoint-mysql 3.0.0 的 pending_writes 子查询无
    ORDER BY 且反序列化丢弃 idx，单 checkpoint 内多任务写 messages 时重放
    顺序不受上游 writes_sort_key 契约保护；当前图每超步仅一个任务写
    messages，现实无影响，未来引入并行写 messages 的任务前需先自定义
    saver 补排序。

    红线：1) 永远不要新增 checkpoint 祖先行清理任务——祖先链断裂时
    DeltaChannel 恢复会静默按空重建（无报错）；2) 上线 delta 后不可降级
    回旧版本续聊 delta 格式写入的会话。
    """

    messages: Required[ChatDataDeltaMessages]
