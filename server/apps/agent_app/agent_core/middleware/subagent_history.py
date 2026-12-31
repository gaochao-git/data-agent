"""后台子智能体多轮会话历史的序列化与状态追踪。

任务账本（``chat_data_agent_inbox``）只保留每轮结果；本模块负责：
- 把子图最终状态压成可持久化的最小消息结构（不写入 trail/用量等附加快照）；
- 从会话快照还原 LangChain 消息，供追问继续执行；
- 按 LangGraph ``add_messages`` 语义追踪每次节点更新后的完整状态消息。

独立成模块是为了控制 ``subagents.py`` 体积；这里不依赖父图运行时。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, SystemMessage, ToolMessage
from langgraph.graph.message import REMOVE_ALL_MESSAGES

from utils.tool_call_args import iter_tool_calls

from ..agent_state import merge_loaded_skill_names, merge_loaded_tool_names
from ..contracts.subagent_task import SubagentTaskView
from ..tools.skill import SKILL_TOOL_NAME
from .mcp_tool_load import MCPToolLoadMiddleware, mcp_entity_tool_names
from .message_integrity import repair_tool_call_messages

if TYPE_CHECKING:
    from .subagents import SubagentSpec

SUBAGENT_HISTORY_MESSAGE_MAX_CHARS = 100_000
SUBAGENT_HISTORY_TOTAL_MAX_CHARS = 2_000_000
SUBAGENT_HISTORY_TRUNCATED_NOTE = "…[更早的会话历史因长度限制已省略]"
SUBAGENT_LOADED_STATE_TYPE = "subagent_loaded_state"
_LOADED_STATE_FIELDS = ("loaded_tool_names", "loaded_skills")


class SubagentHistory(list[Any]):
    """子会话消息历史，附带独立于消息的加载态元数据。"""

    def __init__(
        self,
        messages: Sequence[Any] = (),
        *,
        loaded_state: dict[str, list[str]] | None = None,
    ) -> None:
        super().__init__(messages)
        self.loaded_state = loaded_state or {}


def _plain_text(content: Any) -> str:
    """把消息 content 归一化成纯文本（多模态 list 按行拼接）。"""
    if isinstance(content, list):
        return "\n".join(part if isinstance(part, str) else str(part) for part in content)
    return content if isinstance(content, str) else str(content or "")


def _fit_history_text(text: str) -> str:
    """单条历史消息封顶：保留头尾，避免一条超大工具结果把整份快照撑爆。"""
    if len(text) <= SUBAGENT_HISTORY_MESSAGE_MAX_CHARS:
        return text
    head = SUBAGENT_HISTORY_MESSAGE_MAX_CHARS * 2 // 3
    tail = SUBAGENT_HISTORY_MESSAGE_MAX_CHARS - head
    return text[:head] + "\n…[历史消息过长已截断]…\n" + text[-tail:]


def _message_type(message: Any) -> str | None:
    """把 LangChain 消息类映射为快照类型名；未知类型不持久化。"""
    if isinstance(message, HumanMessage):
        return "human"
    if isinstance(message, AIMessage):
        return "ai"
    if isinstance(message, ToolMessage):
        return "tool"
    if isinstance(message, SystemMessage):
        return "system"
    return None


def _message_extra_payload(message: Any) -> dict[str, Any]:
    """提取消息 id/name、AI tool_calls 与 ToolMessage 调用关联字段。"""
    payload: dict[str, Any] = {}
    message_id = str(getattr(message, "id", "") or "")
    if message_id:
        payload["id"] = message_id
    name = str(getattr(message, "name", "") or "")
    if name:
        payload["name"] = name
    if isinstance(message, AIMessage):
        tool_calls = [dict(call) for call in (message.tool_calls or []) if isinstance(call, dict)]
        if tool_calls:
            payload["tool_calls"] = tool_calls
    if isinstance(message, ToolMessage):
        payload["tool_call_id"] = str(message.tool_call_id or "")
        status = str(getattr(message, "status", "") or "")
        if status:
            payload["status"] = status
    return payload


def _message_payload(message: Any) -> dict[str, Any] | None:
    """把子图消息压成可持久化的最小结构；过程 trail/用量等附加快照不写入历史。"""
    message_type = _message_type(message)
    if message_type is None:
        return None
    return {
        "type": message_type,
        "content": _fit_history_text(_plain_text(message.content)),
        **_message_extra_payload(message),
    }


def _normalize_loaded_state(values: Any) -> dict[str, list[str]]:
    if not isinstance(values, dict):
        return {}
    state: dict[str, list[str]] = {}
    for key in _LOADED_STATE_FIELDS:
        names = values.get(key)
        if not isinstance(names, list):
            continue
        normalized = [str(name).strip() for name in names if str(name).strip()]
        if normalized:
            state[key] = normalized
    return state


def serialize_subagent_messages(
    messages: list[Any],
    *,
    loaded_state: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    """把最终状态消息序列化成会话快照；从旧到新丢弃直到总长度受控。

    超时/取消可能停在工具调用中途，快照末尾会留下没有 ToolMessage 的
    AIMessage.tool_calls。直接续聊会形成非法工具调用组，因此先按主图同源
    规则剔除残缺组；完整组原样保留。
    """
    repaired, _report = repair_tool_call_messages(messages)
    payloads = [payload for message in repaired if (payload := _message_payload(message)) is not None]
    total = sum(len(item.get("content") or "") for item in payloads)
    dropped = False
    while payloads and total > SUBAGENT_HISTORY_TOTAL_MAX_CHARS:
        removed = payloads.pop(0)
        total -= len(removed.get("content") or "")
        dropped = True
    # 丢弃后可能以孤立工具结果/AI 工具轮开头，模型无法配对；继续丢到人类消息。
    while dropped and payloads and payloads[0].get("type") not in {"human", "system"}:
        payloads.pop(0)
    if dropped:
        payloads.insert(0, {"type": "human", "content": SUBAGENT_HISTORY_TRUNCATED_NOTE})
    normalized_state = _normalize_loaded_state(loaded_state)
    if normalized_state:
        payloads.append({"type": SUBAGENT_LOADED_STATE_TYPE, **normalized_state})
    return payloads


def snapshot_loaded_state(captured: Any, history: Any) -> dict[str, list[str]] | None:
    """收口快照优先用 values 流捕获的最终加载态；无捕获时回退历史附带态。"""
    if isinstance(captured, dict) and captured.get("loaded_state"):
        return captured["loaded_state"]
    return getattr(history, "loaded_state", None)


def _deserialize_message(item: dict[str, Any]) -> Any:
    """还原单条消息；未知类型交给调用方跳过。"""
    message_type = str(item.get("type") or "")
    content = str(item.get("content") or "")
    message_id = str(item.get("id") or "") or None
    name = str(item.get("name") or "") or None
    if message_type == "human":
        return HumanMessage(content=content, id=message_id, name=name)
    if message_type == "system":
        return SystemMessage(content=content, id=message_id, name=name)
    if message_type == "ai":
        tool_calls = [call for call in (item.get("tool_calls") or []) if isinstance(call, dict)]
        return AIMessage(content=content, id=message_id, name=name, tool_calls=tool_calls)
    if message_type == "tool":
        return ToolMessage(
            content=content,
            id=message_id,
            name=name,
            tool_call_id=str(item.get("tool_call_id") or ""),
            status=str(item.get("status") or "success"),
        )
    return None


def deserialize_subagent_messages(payloads: Sequence[dict[str, Any]]) -> SubagentHistory:
    """把会话快照还原成 LangChain 消息与独立加载态；损坏条目跳过。"""
    messages: list[Any] = []
    loaded_state: dict[str, list[str]] = {}
    for item in payloads:
        if not isinstance(item, dict):
            continue
        if item.get("type") == SUBAGENT_LOADED_STATE_TYPE:
            loaded_state = _normalize_loaded_state(item)
            continue
        message = _deserialize_message(item)
        if message is not None:
            messages.append(message)
    return SubagentHistory(messages, loaded_state=loaded_state)


def _tool_call_argument(tool_call: dict[str, Any], tool_name: str, argument: str) -> tuple[str, str] | None:
    if str(tool_call.get("name") or "") != tool_name:
        return None
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return None
    call_id = str(tool_call.get("id") or "").strip()
    value = str(args.get(argument) or "").strip()
    return (call_id, value) if call_id and value else None


def _tool_call_argument_by_id(messages: Sequence[Any], tool_name: str, argument: str) -> dict[str, str]:
    args_by_id: dict[str, str] = {}
    for tool_call in iter_tool_calls(messages):
        parsed = _tool_call_argument(tool_call, tool_name, argument)
        if parsed is not None:
            call_id, value = parsed
            args_by_id[call_id] = value
    return args_by_id


def _allowed_skill_names_from_xml(available_skills_xml: str) -> set[str]:
    xml = str(available_skills_xml or "").strip()
    if not xml:
        return set()
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return set()
    names: set[str] = set()
    for skill_node in root.iter("skill"):
        name = (skill_node.findtext("name") or skill_node.get("name") or "").strip()
        if name:
            names.add(name)
    return names


def _loaded_skill_names_from_history(
    messages: Sequence[Any],
    allowed_skill_names: set[str],
) -> list[str]:
    names_by_call_id = _tool_call_argument_by_id(messages, SKILL_TOOL_NAME, "name")
    loaded: list[str] = []
    for message in messages:
        if not isinstance(message, ToolMessage) or message.status == "error":
            continue
        if str(getattr(message, "name", "") or "") != SKILL_TOOL_NAME:
            continue
        skill_name = names_by_call_id.get(str(message.tool_call_id or ""))
        if skill_name and skill_name in allowed_skill_names:
            loaded = merge_loaded_skill_names(loaded, [skill_name])
    return loaded


def restored_subagent_loaded_state(
    messages: Sequence[Any],
    spec: SubagentSpec,
    persisted_state: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    """合并独立加载态与历史成功记录，并按当前允许集过滤。"""
    persisted = _normalize_loaded_state(persisted_state)
    structured_skill_names = getattr(spec, "available_skill_names", None)
    if structured_skill_names is None:
        allowed_skills = _allowed_skill_names_from_xml(str(getattr(spec, "available_skills_xml", "") or ""))
    else:
        allowed_skills = {str(name).strip() for name in structured_skill_names if str(name).strip()}
    access_view = getattr(spec, "mcp_access", None)
    allowed_tools = (
        (
            access_view.entity_names
            if access_view is not None
            else mcp_entity_tool_names(list(getattr(spec, "tools", None) or []))
        )
        if bool(getattr(spec, "mcp_load_active", False))
        else frozenset()
    )
    loaded_tools: list[str] = []
    if allowed_tools:
        middleware = MCPToolLoadMiddleware(
            load_active=True,
            allowed_names=allowed_tools,
            access_view=access_view,
        )
        loaded_tools = middleware.loaded_tool_names_from_history(messages)
    loaded_tools = merge_loaded_tool_names(
        [name for name in persisted.get("loaded_tool_names", []) if name in allowed_tools],
        loaded_tools,
    )
    loaded_skills = merge_loaded_skill_names(
        [name for name in persisted.get("loaded_skills", []) if name in allowed_skills],
        _loaded_skill_names_from_history(messages, allowed_skills),
    )
    return {
        "loaded_tool_names": loaded_tools,
        "loaded_skills": loaded_skills,
    }


def legacy_session_history(task: SubagentTaskView) -> list[dict[str, Any]]:
    """改造前任务没有快照：用任务书 + 最终报告兜底一轮，至少可继续追问。"""
    history: list[dict[str, Any]] = []
    if task.description:
        history.append({"type": "human", "content": _fit_history_text(task.description)})
    conclusion = task.report or task.error
    if conclusion:
        history.append({"type": "ai", "content": _fit_history_text(conclusion)})
    return history


def _message_identity(message: Any) -> str:
    value = getattr(message, "id", None)
    return str(value) if value else ""


def _resets_state(updates: list[Any]) -> bool:
    return any(
        isinstance(message, RemoveMessage) and getattr(message, "id", None) == REMOVE_ALL_MESSAGES
        for message in updates
    )


def _removed_message_ids(updates: list[Any]) -> set[str]:
    return {
        str(message.id)
        for message in updates
        if isinstance(message, RemoveMessage) and getattr(message, "id", None) != REMOVE_ALL_MESSAGES
    }


def _upsert_state_message(result: list[Any], message: Any) -> None:
    """追加消息；带 id 时按 add_messages 语义覆盖同 id 旧值。"""
    if isinstance(message, (RemoveMessage, dict)):
        return
    identity = _message_identity(message)
    if not identity:
        result.append(message)
        return
    for index, existing in enumerate(result):
        if _message_identity(existing) == identity:
            result[index] = message
            return
    result.append(message)


def apply_state_message_update(current: list[Any], updates: list[Any]) -> list[Any]:
    """按 add_messages reducer 语义应用一次节点更新。

    只覆盖子图实际使用的形态：``RemoveMessage(REMOVE_ALL_MESSAGES)`` 全量替换、
    按 id 定点删除、带 id 的消息覆盖或追加。dict 形态的 reducer 指令不在此
    展开（当前中间件不产生），保持“未知更新不动状态”的保守策略。
    """
    result = [] if _resets_state(updates) else list(current)
    removed_ids = _removed_message_ids(updates)
    if removed_ids:
        result = [message for message in result if _message_identity(message) not in removed_ids]
    for message in updates:
        _upsert_state_message(result, message)
    return result
