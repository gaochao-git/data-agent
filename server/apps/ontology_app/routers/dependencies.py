"""本体路由依赖：沿用 ChatData 相同的 service-to-service token 口径。"""

from __future__ import annotations

from fastapi import Depends, HTTPException

from auth import AuthenticationError, service_token_header, validate_service_token


async def require_service_token(service_token: str | None = Depends(service_token_header)) -> None:
    """统一校验服务间调用 token。"""
    try:
        validate_service_token(service_token)
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


__all__ = ["require_service_token"]
