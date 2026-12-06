"""ChatData router dependencies."""

from __future__ import annotations

from fastapi import Depends, HTTPException

from auth import (
    AuthenticationError,
    service_token_header,
    validate_service_token,
)
from auth import (
    current_user_names as _current_user_names,
)
from auth import (
    get_current_user as _get_current_user,
)

__all__ = ["_current_user_names", "_get_current_user", "require_service_token"]


async def require_service_token(service_token: str | None = Depends(service_token_header)) -> None:
    """统一校验 ChatData service-to-service token。"""
    try:
        validate_service_token(service_token)
    except AuthenticationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
