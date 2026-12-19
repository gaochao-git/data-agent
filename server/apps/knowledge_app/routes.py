"""Knowledge 独立服务的 HTTP 路由聚合。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from auth import AuthenticationError, service_token_header, validate_service_token

from .routers.knowledge import router as knowledge_router

__all__ = ["api_router"]


async def require_service_token(service_token: str | None = Depends(service_token_header)) -> None:
    """与主应用一致的服务间鉴权，不依赖 chat_data_app 的依赖模块。"""
    try:
        validate_service_token(service_token)
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


api_router = APIRouter(prefix="/api/chatdata", dependencies=[Depends(require_service_token)])
api_router.include_router(knowledge_router)
