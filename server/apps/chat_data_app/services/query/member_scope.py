"""查询成员范围收敛：把模型请求的执行对象收敛到当前用户真实授权清单。

机构（成员数据源）范围是防越权的关键口子：MCP 工具与内置工具都必须走同一条
收敛逻辑，否则任一入口漏写就是横向越权。
"""

from __future__ import annotations

from typing import Any

from utils.query_contract import QueryActionContext

from ..datasource.manager import get_datasource_manager
from ..datasource.target_context import get_execution_target_member_id


async def authorized_member_ids(
    context: QueryActionContext,
    requested_member_ids: list[str] | None,
) -> list[str] | None:
    """把模型请求的成员范围收敛到当前用户真实授权清单。"""
    normalized = [str(member_id or "").strip() for member_id in (requested_member_ids or [])]
    normalized = [member_id for member_id in normalized if member_id]
    if requested_member_ids is not None and not normalized:
        raise ValueError("member_datasource_ids 不能为空列表；不传表示按当前用户授权范围选择")
    if not normalized:
        return None
    manager = get_datasource_manager()
    targets = await manager.list_authorized_execution_targets_async(
        context.normalized_datasource_id,
        user_id=context.normalized_user_id,
        username=context.operator_name,
    )
    allowed = {get_execution_target_member_id(target) for target in targets if isinstance(target, dict)}
    allowed.discard("")
    denied = sorted(set(normalized) - allowed)
    if denied:
        raise ValueError(f"无权查询成员: {', '.join(denied)}")
    return list(dict.fromkeys(normalized))


async def apply_member_scope(context: QueryActionContext, payload: dict[str, Any]) -> None:
    """收敛顶层与 ontology params 内的成员范围，防止越权查询。"""
    if "member_datasource_ids" in payload:
        payload["member_datasource_ids"] = await authorized_member_ids(
            context,
            payload.get("member_datasource_ids"),
        )
    params = payload.get("params")
    if not isinstance(params, dict):
        return
    params = dict(params)
    payload["params"] = params
    if "member_datasource_ids" in params:
        params["member_datasource_ids"] = await authorized_member_ids(
            context,
            params.get("member_datasource_ids"),
        )
    single_member_id = str(params.get("member_datasource_id") or "").strip()
    if single_member_id:
        await authorized_member_ids(context, [single_member_id])


__all__ = ["apply_member_scope", "authorized_member_ids"]
