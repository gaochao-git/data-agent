from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

from fastapi import HTTPException, Request, status
from fastapi.security import APIKeyHeader

from utils.crypto import decrypt_env_value

SERVICE_AUTH_HEADER = "X-Service-Token"
SERVICE_USER_ID_HEADER = "X-User-Id"
SERVICE_USERNAME_HEADER = "X-Username"
SERVICE_AUTH_TOKEN = decrypt_env_value("SERVICE_AUTH_TOKEN")
service_token_header = APIKeyHeader(
    name=SERVICE_AUTH_HEADER,
    scheme_name="ServiceToken",
    auto_error=False,
)


class AuthenticationError(Exception):
    """Raised when service-forward authentication fails."""

    def __init__(self, message: str, status_code: int = status.HTTP_401_UNAUTHORIZED) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str
    username: str


def _normalize_header_text(value: str | None) -> str:
    if not value:
        return ""
    try:
        normalized = value.encode("latin-1").decode("utf-8")
    except UnicodeError:
        normalized = value
    return unquote(normalized).strip()


def validate_service_token(token: str | None) -> None:
    """Validate a service-to-service token value."""
    if not SERVICE_AUTH_TOKEN:
        raise AuthenticationError("Missing or invalid service token.", status_code=status.HTTP_401_UNAUTHORIZED)
    if not token or token != SERVICE_AUTH_TOKEN:
        raise AuthenticationError("Missing or invalid service token.", status_code=status.HTTP_401_UNAUTHORIZED)


def get_forwarded_user(req: Request) -> AuthenticatedUser:
    """Resolve the end-user identity forwarded by the trusted service."""
    user_id = _normalize_header_text(req.headers.get(SERVICE_USER_ID_HEADER))
    username = _normalize_header_text(req.headers.get(SERVICE_USERNAME_HEADER))
    if not user_id or not username:
        raise AuthenticationError("Missing forwarded user headers.", status_code=status.HTTP_401_UNAUTHORIZED)

    return AuthenticatedUser(user_id=user_id, username=username)


def get_current_user(request: Request) -> AuthenticatedUser:
    """解析可信代理转发的当前用户，不负责 service token 校验。"""
    try:
        user = get_forwarded_user(request)
    except AuthenticationError as err:
        raise HTTPException(status_code=err.status_code, detail=err.message) from err
    user_id = str(user.user_id or "").strip()
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing user_id in token")
    return user


def current_user_names(user: Any) -> dict[str, str]:
    """构造当前用户 ID 到用户名的映射。"""
    user_id = str(getattr(user, "user_id", "") or "").strip()
    username = str(getattr(user, "username", "") or "").strip()
    return {user_id: username} if user_id and username else {}


__all__ = [
    "AuthenticatedUser",
    "AuthenticationError",
    "current_user_names",
    "get_current_user",
    "service_token_header",
    "validate_service_token",
    "get_forwarded_user",
]
