"""Internal dashboard API consumed by the standalone Dashboard MCP server."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response

from ..services.dashboard.spec_service import validate_dashboard_spec_payload
from .dependencies import _get_current_user, require_service_token

logger = get_logger(__name__)

router = APIRouter(
    prefix="/internal/dashboard",
    tags=["ChatData Internal Dashboard"],
    dependencies=[Depends(require_service_token)],
)


class InternalDashboardValidationRequest(BaseModel):
    """Trusted SQL dashboard validation request forwarded by Dashboard MCP."""

    model_config = ConfigDict(extra="forbid")

    dashboard_spec: dict[str, Any] = Field(..., description="包含 dashboard_name 与 cards 的 SQL 看板规格")
    datasource_id: str = Field(..., min_length=1, max_length=128)


@router.post("/validate")
async def validate_dashboard(payload: InternalDashboardValidationRequest, request: Request) -> JSONResponse:
    """Validate a SQL dashboard specification for the Dashboard MCP server."""
    try:
        user = _get_current_user(request)
        result = await validate_dashboard_spec_payload(
            dashboard_spec=payload.dashboard_spec,
            datasource_id=payload.datasource_id,
            user_id=user.user_id,
            username=user.username,
        )
        return business_response(data=result, msg="校验完成")
    except HTTPException:
        raise
    except ValueError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_BAD_REQUEST,
            status="error",
            http_status_code=status.HTTP_400_BAD_REQUEST,
        )
    except Exception as exc:
        logger.error(
            "Dashboard validation failed: datasource_id=%s error=%s",
            payload.datasource_id,
            exc,
            exc_info=True,
        )
        return business_response(
            msg="看板校验失败，请稍后重试",
            code=ErrorCode.CHATDATA_QUERY_FAILED,
            status="error",
            http_status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


__all__ = ["router"]
