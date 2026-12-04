"""Internal query API consumed by the standalone Query MCP server."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response

from ..services.agent_run.conversation_workspace import read_conversation_workspace_file
from ..services.query.actions import QueryActionContext, dispatch_query_action
from .dependencies import _get_current_user, require_service_token

logger = get_logger(__name__)

router = APIRouter(
    prefix="/internal/query",
    tags=["ChatData Internal Query"],
    dependencies=[Depends(require_service_token)],
)


class InternalQueryActionRequest(BaseModel):
    """Trusted action request forwarded by the Query MCP server."""

    action: str = Field(..., min_length=1, max_length=64)
    action_payload: dict[str, Any] = Field(default_factory=dict)
    datasource_id: str = Field(..., min_length=1, max_length=128)
    conversation_id: str | None = Field(default=None, max_length=128)
    query_text: str = ""


async def _read_yaml_for_action(
    *,
    action: str,
    action_payload: dict[str, Any],
    conversation_id: str | None,
    user_id: str,
) -> str | None:
    if action != "check_yaml":
        return None
    file_path = str(action_payload.get("file_path") or "").strip()
    if not file_path:
        raise ValueError("check_yaml 缺少 file_path")
    if not conversation_id:
        raise ValueError("check_yaml 需要可信 conversation_id")
    file_payload = await read_conversation_workspace_file(
        conversation_id,
        user_id=user_id,
        path=file_path,
        max_bytes=2 * 1024 * 1024,
    )
    return str(file_payload.get("content") or "")


@router.post("/actions")
async def execute_query_action(payload: InternalQueryActionRequest, request: Request) -> JSONResponse:
    """Execute one trusted ChatData query action for the Query MCP server."""
    try:
        user = _get_current_user(request)
        yaml_content = await _read_yaml_for_action(
            action=payload.action,
            action_payload=payload.action_payload,
            conversation_id=payload.conversation_id,
            user_id=user.user_id,
        )
        result = await dispatch_query_action(
            action=payload.action,
            action_payload=payload.action_payload,
            context=QueryActionContext(
                datasource_id=payload.datasource_id,
                user_id=user.user_id,
                operator_name=user.username,
                conversation_id=payload.conversation_id,
                query_text=payload.query_text,
            ),
            yaml_content=yaml_content,
        )
        return business_response(data=result.to_dict(), msg="执行成功")
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_NOT_FOUND,
            status="error",
            http_status_code=status.HTTP_404_NOT_FOUND,
        )
    except ValueError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=status.HTTP_400_BAD_REQUEST,
        )
    except Exception as exc:
        logger.error(
            "Internal query action failed: action=%s datasource_id=%s error=%s",
            payload.action,
            payload.datasource_id,
            exc,
            exc_info=True,
        )
        return business_response(
            msg="查询执行失败，请稍后重试",
            code=ErrorCode.CHATDATA_QUERY_FAILED,
            status="error",
            http_status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


__all__ = ["router"]
