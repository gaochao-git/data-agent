"""项目内置 MCP 入口的 JWT 验签。

MCP 客户端使用 ChatData 签发的短时 RS256 JWT，audience 绑定具体 server id
（``semantic`` / ``ontology`` / ``dashboard``）。本模块只验签，不签发。

验签公钥统一走**目录配置**：``MCP_IDENTITY_PUBLIC_KEY_DIR`` 下每个 ``*.pem``
一把公钥，文件名（去扩展名）即 ``kid``；验签按 JWT header 的 ``kid`` 选公钥，
并按 ``MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS``（默认 60s）热加载，新增/下线
公钥无需重启进程。

公钥首次需要时才加载：主进程启动阶段不因为 MCP 配置缺失而阻塞其它 API；
真正收到 MCP 请求时才校验配置，缺配置会记录明确错误并拒绝该请求。
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

from utils.logger import get_logger

logger = get_logger(__name__)

MCP_IDENTITY_PUBLIC_KEY_DIR_ENV = "MCP_IDENTITY_PUBLIC_KEY_DIR"
MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV = "MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS"
MCP_IDENTITY_ISSUER = "chatdata"
MCP_IDENTITY_ALGORITHM = "RS256"

_DEFAULT_REFRESH_SECONDS = 60
_PUBLIC_KEY_SUFFIXES = (".pem",)


def _refresh_seconds() -> int:
    raw = str(os.getenv(MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV) or "").strip()
    if not raw:
        return _DEFAULT_REFRESH_SECONDS
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV} must be an integer") from exc
    if value < 0:
        raise RuntimeError(f"{MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV} must be >= 0")
    return value


def _safe_refresh_seconds() -> int:
    """初始化时读取刷新区间；非法配置只告警并回退默认，避免阻塞 import。"""
    try:
        return _refresh_seconds()
    except RuntimeError as exc:
        logger.warning("MCP 公钥刷新区间配置非法，回退默认 %ss: %s", _DEFAULT_REFRESH_SECONDS, exc)
        return _DEFAULT_REFRESH_SECONDS


def _load_public_keys() -> dict[str, str]:
    """目录下每个 ``*.pem`` 一把公钥，``kid`` 取文件名去扩展名。"""
    raw_dir = str(os.getenv(MCP_IDENTITY_PUBLIC_KEY_DIR_ENV) or "").strip()
    if not raw_dir:
        raise RuntimeError(f"{MCP_IDENTITY_PUBLIC_KEY_DIR_ENV} is required")
    directory = Path(raw_dir)
    if not directory.is_dir():
        raise RuntimeError(f"{MCP_IDENTITY_PUBLIC_KEY_DIR_ENV} is not a directory: {raw_dir}")
    keys: dict[str, str] = {}
    try:
        entries = sorted(directory.iterdir())
    except OSError as exc:
        raise RuntimeError(f"Failed to list {MCP_IDENTITY_PUBLIC_KEY_DIR_ENV}: {exc}") from exc
    for entry in entries:
        if not entry.is_file() or entry.suffix.lower() not in _PUBLIC_KEY_SUFFIXES:
            continue
        kid = entry.stem
        if not kid:
            continue
        try:
            keys[kid] = entry.read_text(encoding="utf-8")
        except OSError as exc:
            raise RuntimeError(f"Failed to read public key {entry}: {exc}") from exc
    if not keys:
        raise RuntimeError(f"No *.pem public key found in {MCP_IDENTITY_PUBLIC_KEY_DIR_ENV}: {raw_dir}")
    return keys


class JwtAccessTokenVerifier(TokenVerifier):
    """校验签名与 claims；按 JWT header 的 kid 选择公钥，并短 TTL 热加载目录。"""

    def __init__(
        self,
        *,
        audience: str,
        keys_provider: Callable[[], dict[str, str]] = _load_public_keys,
        refresh_seconds: int | None = None,
    ) -> None:
        self._audience = audience
        self._keys_provider = keys_provider
        self._refresh_seconds = refresh_seconds if refresh_seconds is not None else _safe_refresh_seconds()
        self._keys: dict[str, str] = {}
        self._loaded_at = 0.0

    def _ensure_keys(self) -> None:
        now = time.monotonic()
        if self._keys and (now - self._loaded_at) < self._refresh_seconds:
            return
        try:
            new_keys = self._keys_provider()
            if new_keys != self._keys:
                logger.info(
                    "MCP 验签公钥已刷新: count=%s kids=%s",
                    len(new_keys),
                    sorted(new_keys),
                )
            self._keys = new_keys
        except RuntimeError:
            # 刷新失败时保留上一版公钥继续服务；初次加载失败则向上抛，由调用方拒绝请求
            if not self._keys:
                raise
            logger.error("MCP 验签公钥刷新失败，继续使用上一版公钥", exc_info=True)
        self._loaded_at = now

    def _select_key(self, kid: str | None) -> str | None:
        if kid:
            return self._keys.get(kid)
        # 无 kid（单公钥部署或迁移期旧 token）时，目录只有一把公钥才可唯一确定
        return next(iter(self._keys.values())) if len(self._keys) == 1 else None

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.strip():
            return None
        try:
            self._ensure_keys()
        except RuntimeError:
            logger.error("MCP JWT 验签公钥未配置，拒绝请求", exc_info=True)
            return None
        try:
            header = jwt.get_unverified_header(token)
        except (jwt.PyJWTError, TypeError, ValueError):
            return None
        kid = str(header.get("kid") or "").strip() or None
        public_key = self._select_key(kid)
        if not public_key:
            logger.warning("MCP JWT kid 未匹配到公钥，拒绝请求: kid=%s", kid or "-")
            return None
        try:
            claims = jwt.decode(
                token,
                public_key,
                algorithms=[MCP_IDENTITY_ALGORITHM],
                issuer=MCP_IDENTITY_ISSUER,
                audience=self._audience,
                options={"require": ["iss", "sub", "aud", "iat", "exp", "jti"]},
            )
        except (jwt.PyJWTError, TypeError, ValueError):
            return None
        subject = str(claims.get("sub") or "").strip()
        if not subject:
            return None
        return AccessToken(
            token=token,
            client_id="chatdata-mcp",
            scopes=[],
            expires_at=int(claims["exp"]),
            resource=self._audience,
            subject=subject,
            claims=dict(claims),
        )


def build_bearer_auth(audience: str) -> tuple[AuthSettings, TokenVerifier]:
    """按 MCP server id 构建鉴权配置；audience 必须与插件 manifest 的 id 一致。"""
    auth = AuthSettings(
        issuer_url=AnyHttpUrl("https://chatdata.local"),
        resource_server_url=AnyHttpUrl("http://localhost"),
        required_scopes=[],
        validate_token_resource=False,
    )
    return auth, JwtAccessTokenVerifier(audience=audience)


def validate_auth_configuration() -> None:
    """启动时快速暴露配置缺失；公钥本身仍按需加载（目录模式校验可用）。"""
    _load_public_keys()


__all__ = [
    "JwtAccessTokenVerifier",
    "MCP_IDENTITY_ISSUER",
    "MCP_IDENTITY_PUBLIC_KEY_DIR_ENV",
    "MCP_IDENTITY_PUBLIC_KEY_REFRESH_SECONDS_ENV",
    "build_bearer_auth",
    "validate_auth_configuration",
]
