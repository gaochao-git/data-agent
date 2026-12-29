"""查询动作的公共可信上下文、成员范围与执行对象清单。

数据源权限与元数据实现位于本应用内的 services/datasource；
本模块是 ontology_app 自己的查询访问边界，不再经过 utils 的全局 provider。
"""

from __future__ import annotations

from typing import Any

from utils.execution_target import (
    get_execution_target_member_id,
    get_execution_target_name,
    get_execution_target_org_code,
    source_type_to_dialect,
)
from utils.query_contract import QueryActionContext, QueryActionResult

from ..datasource.manager import get_datasource_manager


async def build_query_action_context(
    *,
    datasource_id: str,
    user_id: str,
    operator_name: str = "",
    conversation_id: str = "",
    query_text: str = "",
    ontology_id: int | None = None,
) -> QueryActionContext:
    """校验调用者对数据源组的访问权限，返回可信的查询上下文。"""
    normalized = str(datasource_id or "").strip()
    if not normalized:
        raise ValueError("datasource_id is required")
    manager = get_datasource_manager()
    allowed = await manager.can_access_datasource_async(
        normalized,
        user_id=str(user_id or ""),
        username=operator_name or None,
    )
    if not allowed:
        raise ValueError(f"无权访问数据源: {normalized}")
    return QueryActionContext(
        datasource_id=normalized,
        user_id=str(user_id or ""),
        operator_name=operator_name or None,
        conversation_id=str(conversation_id or "").strip() or None,
        query_text=str(query_text or "").strip(),
        ontology_id=ontology_id,
    )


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


def _execution_target_entry(target: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "member_name": get_execution_target_name(target, index),
        "member_datasource_id": get_execution_target_member_id(target),
        "org_code": get_execution_target_org_code(target),
    }


async def list_execution_targets(*, context: QueryActionContext) -> QueryActionResult:
    """List execution members authorized for the current user and datasource group."""
    datasource_id = context.normalized_datasource_id
    manager = get_datasource_manager()
    targets = await manager.list_authorized_execution_targets_async(
        datasource_id,
        user_id=context.normalized_user_id,
        username=context.operator_name,
    )
    meta = await manager.get_datasource_meta_async(datasource_id) or {}
    source_type = str(meta.get("source_type") or "").strip().lower()
    entries = [_execution_target_entry(target, index) for index, target in enumerate(targets, start=1)]
    payload = {
        "success": True,
        "source_type": source_type,
        "dialect": source_type_to_dialect(source_type),
        "query_context": str(meta.get("query_context") or "").strip(),
        "count": len(entries),
        "execution_targets": entries,
    }
    return QueryActionResult(action="list_execution_targets", payload=payload)


__all__ = [
    "apply_member_scope",
    "authorized_member_ids",
    "build_query_action_context",
    "list_execution_targets",
]
