"""semantic_query_tool：项目绑定的语义查询工具。

一个工具按 ``action`` 分派，覆盖绑定数据源组的项目所需的全部语义能力：

- ``list_execution_targets``：实时获取当前用户可查询的执行对象与方言；
- ``validate_dsl``：校验单个查询 DSL，返回编译后 SQL（不执行）；
- ``execute_query``：执行 DSL 或只读 SQL（二选一），结果走内部协议由
  ToolResultMiddleware 落盘，前端按 ``result_id`` 展示；
- ``validate_dashboard``：批量校验完整 dashboard_spec 的所有卡片。

数据源组来自项目绑定（服务端可信），模型不可指定；执行对象范围统一走
``services.query.member_scope`` 收敛到当前用户真实授权清单，与 MCP 工具同一口径。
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


async def _dispatch(context: QueryActionContext, action: str, payload: dict[str, Any]) -> str:
    """收敛成员范围后分派查询动作；可纠正错误原样返回，意外异常只给通用文案。"""
    await apply_member_scope(context, payload)
    try:
        result = await dispatch_query_action(action=action, action_payload=payload, context=context)
    except ValueError:
        raise
    except Exception as exc:
        logger.exception("数据查询工具执行失败: action=%s datasource_id=%s", action, context.datasource_id)
        raise ValueError(f"{action} 执行失败，请稍后重试") from exc
    return tool_result({"payload": result.payload, "query_mode": result.query_mode})


def create_semantic_query_tool(
    *,
    datasource_id: str,
    user_id: str,
    operator_name: str = "",
    conversation_id: str = "",
    query_text: str = "",
) -> BaseTool:
    """按项目绑定的数据源组与可信身份构建工具；身份字段不接受模型入参。"""

    # 入参说明写在 Annotated Field 里，工具描述只保留一句总述与使用前置；
    # 因此不用 parse_docstring（它要求 Google 风格 Args 块）。
    @tool(SEMANTIC_QUERY_TOOL_NAME)
    async def semantic_query_tool(
        action: Annotated[SemanticQueryAction, Field(description=_ACTION_DESCRIPTION)],
        action_payload: Annotated[dict[str, Any] | None, Field(description=_PAYLOAD_DESCRIPTION)] = None,
        intent: Annotated[
            str, Field(description="一句中文说明本次调用目的（不超过50字，写目的不写动作），面向用户展示")
        ] = "",
    ) -> str:
        """当前项目的语义查询入口：查询执行对象、校验 DSL、执行查询、校验看板。

        使用前先加载 semantic-query 技能，按其标准流程检索项目语义模型并确认口径；
        不确定参数时先查技能里的 references/analysis/query.md，不要猜测字段。
        """
        context = await build_query_action_context(
            datasource_id=datasource_id,
            user_id=user_id,
            operator_name=operator_name,
            conversation_id=conversation_id,
            query_text=query_text,
        )
        payload = dict(action_payload or {})
        if action == "validate_dashboard":
            return await _validate_dashboard(context, payload)
        return await _dispatch(context, action, payload)

    return semantic_query_tool


__all__ = ["SEMANTIC_QUERY_TOOL_NAME", "create_semantic_query_tool"]
