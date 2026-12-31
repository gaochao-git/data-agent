"""semantic_query_tool：项目绑定的语义查询工具。

一个工具按 ``action`` 分派，覆盖绑定数据源组的项目所需的全部语义能力：

- ``list_execution_targets``：实时获取当前用户可查询的执行对象与方言；
- ``validate_dsl``：校验单个查询 DSL，返回编译后 SQL（不执行）；
- ``execute_query``：执行 DSL 或只读 SQL（二选一），结果走内部协议由
  ToolResultMiddleware 落盘，前端按 ``result_id`` 展示；
- ``validate_dashboard``：批量校验完整 dashboard_spec 的所有卡片。

数据源组来自项目绑定（服务端可信）：项目可绑定多个组，模型只能在绑定范围内用
``datasource_group_id`` 选择本次查询落哪个组，不能自由指定任意数据源；未传时只有
单组项目能自动落到唯一组。执行对象范围统一走 ``services.query.member_scope``
收敛到当前用户真实授权清单，与 MCP 工具同一口径。
入参校验复用 ``schema.validate_query_action_payload``：校验放在函数体内而不是
args model validator，是因为 args 层抛出的校验错误会被框架过滤成空白消息，
模型与用户都看不到原因。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import Field

from apps.chat_data_app.services.dashboard.spec_service import validate_dashboard_spec_payload
from apps.chat_data_app.services.query.access import build_query_action_context
from apps.chat_data_app.services.query.actions import QueryActionContext, dispatch_query_action
from apps.chat_data_app.services.query.envelope import json_text, tool_result
from apps.chat_data_app.services.query.member_scope import apply_member_scope
from utils.logger import get_logger

logger = get_logger(__name__)

SEMANTIC_QUERY_TOOL_NAME = "semantic_query_tool"

SemanticQueryAction = Literal[
    "list_execution_targets",
    "validate_dsl",
    "execute_query",
    "validate_dashboard",
]

_ACTION_DESCRIPTION = """本次要执行的查询动作，只能是以下四个之一：
- list_execution_targets：获取当前用户可查询的执行对象清单（含机构名称与 member_datasource_id），同时返回方言 dialect 与业务规则 query_context；查询前先调用本动作。
- validate_dsl：只校验 DSL 并返回编译后的 SQL，不执行查询。
- execute_query：执行查询。action_payload 传 dsl + semantic_config_id（DSL 模式），或只传 sql（SQL 模式），两者只能二选一；member_datasource_ids 可选，必须来自 list_execution_targets。
- validate_dashboard：校验完整 dashboard_spec 的所有卡片并返回逐卡执行结果。"""

_PAYLOAD_DESCRIPTION = """动作参数对象，结构随 action 变化：
- list_execution_targets：传 {}。
- validate_dsl：{"dsl": <完整 DSL 对象>, "semantic_config_id": "<指标集 ID>"}。
- execute_query（DSL 模式）：{"dsl": <完整 DSL 对象>, "semantic_config_id": "<指标集 ID>", "member_datasource_ids": ["<成员 ID>"]}；
  execute_query（SQL 模式）：{"sql": "<单条只读 SQL>", "member_datasource_ids": ["<成员 ID>"]}。
- validate_dashboard：{"dashboard_spec": <完整看板 spec>}。
member_datasource_ids 必须是字符串数组（单个机构也传数组），显式空数组会被拒绝，不传表示按当前用户授权范围选择。"""

_GROUP_DESCRIPTION = """本次查询落在哪个数据源组（项目绑定的多个数据源组之间互不关联，一条 SQL 只落一个组）。
取值必须是当前项目绑定的数据源组 ID；项目只绑定一个数据源组时可省略（自动落到该组），绑定多个组时必须显式指定。"""


def _resolve_datasource_group(requested: str, allowed_group_ids: tuple[str, ...]) -> str:
    """把模型请求的数据源组收敛到项目绑定范围；选择不唯一时要求显式指定。"""
    if not allowed_group_ids:
        raise ValueError("当前项目未绑定数据源组")
    normalized = str(requested or "").strip()
    if not normalized:
        if len(allowed_group_ids) == 1:
            return allowed_group_ids[0]
        raise ValueError(
            f"当前项目绑定多个数据源组，请显式传 datasource_group_id，可选: {', '.join(allowed_group_ids)}"
        )
    if normalized not in allowed_group_ids:
        raise ValueError(f"datasource_group_id 不在项目绑定范围内: {normalized}")
    return normalized


async def _validate_dashboard(context: QueryActionContext, payload: dict[str, Any]) -> str:
    """校验看板 spec：与 MCP 看板工具共用同一个校验实现。"""
    dashboard_spec = payload.get("dashboard_spec")
    if not isinstance(dashboard_spec, dict):
        raise ValueError("action=validate_dashboard 的 action_payload 必须包含 dashboard_spec 对象")
    result = await validate_dashboard_spec_payload(
        dashboard_spec=dashboard_spec,
        datasource_id=context.normalized_datasource_id,
        user_id=context.normalized_user_id,
        username=context.operator_name or context.normalized_user_id,
    )
    return json_text(result)


async def _dispatch(context: QueryActionContext, action: str, payload: dict[str, Any]) -> dict[str, Any]:
    """收敛成员范围后分派查询动作；可纠正错误原样返回，意外异常只给通用文案。"""
    await apply_member_scope(context, payload)
    try:
        result = await dispatch_query_action(action=action, action_payload=payload, context=context)
    except ValueError:
        raise
    except Exception as exc:
        logger.exception("数据查询工具执行失败: action=%s datasource_id=%s", action, context.datasource_id)
        raise ValueError(f"{action} 执行失败，请稍后重试") from exc
    return {"payload": result.payload, "query_mode": result.query_mode}


def _with_group_scope(
    envelope: dict[str, Any],
    *,
    action: str,
    group_id: str,
    allowed_group_ids: tuple[str, ...],
) -> dict[str, Any]:
    """执行对象清单额外带上组信息：模型据此判断还需不需要切换数据源组。"""
    if action != "list_execution_targets":
        return envelope
    payload = dict(envelope.get("payload") or {})
    payload["datasource_group_id"] = group_id
    payload["datasource_groups"] = list(allowed_group_ids)
    return {**envelope, "payload": payload}


def create_semantic_query_tool(
    *,
    datasource_group_ids: list[str],
    user_id: str,
    operator_name: str = "",
    conversation_id: str = "",
    query_text: str = "",
) -> BaseTool:
    """按项目绑定的数据源组与可信身份构建工具；身份字段不接受模型入参。"""
    allowed_group_ids = tuple(
        dict.fromkeys(str(item or "").strip() for item in datasource_group_ids if str(item or "").strip())
    )

    # 入参说明写在 Annotated Field 里，工具描述只保留一句总述与使用前置；
    # 因此不用 parse_docstring（它要求 Google 风格 Args 块）。
    # Annotated 里的描述不能引用闭包变量（pydantic 解析类型注解时看不到闭包），
    # 组清单只能追加到工具描述上。
    @tool(SEMANTIC_QUERY_TOOL_NAME)
    async def semantic_query_tool(
        action: Annotated[SemanticQueryAction, Field(description=_ACTION_DESCRIPTION)],
        action_payload: Annotated[dict[str, Any] | None, Field(description=_PAYLOAD_DESCRIPTION)] = None,
        datasource_group_id: Annotated[str, Field(description=_GROUP_DESCRIPTION)] = "",
        intent: Annotated[
            str, Field(description="一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示")
        ] = "",
    ) -> str:
        """当前项目的语义查询入口：查询执行对象、校验 DSL、执行查询、校验看板。

        使用前先加载 semantic-query 技能，按其标准流程检索项目语义模型并确认口径；
        不确定参数时先查技能里的 references/analysis/query.md，不要猜测字段。
        """
        group_id = _resolve_datasource_group(datasource_group_id, allowed_group_ids)
        context = await build_query_action_context(
            datasource_id=group_id,
            user_id=user_id,
            operator_name=operator_name,
            conversation_id=conversation_id,
            query_text=query_text,
        )
        payload = dict(action_payload or {})
        if action == "validate_dashboard":
            return await _validate_dashboard(context, payload)
        envelope = await _dispatch(context, action, payload)
        return tool_result(
            _with_group_scope(
                envelope,
                action=action,
                group_id=context.datasource_id,
                allowed_group_ids=allowed_group_ids,
            )
        )

    semantic_query_tool.description = (
        f"{semantic_query_tool.description}\n\n当前项目绑定的数据源组（datasource_group_id）："
        f"{'、'.join(allowed_group_ids)}。一条 SQL 只落一个组，组之间不做关联。"
    )
    return semantic_query_tool


__all__ = ["SEMANTIC_QUERY_TOOL_NAME", "create_semantic_query_tool"]
