"""Runtime configuration for the independent ontology query server."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_DATABASE_TYPES = frozenset({"mysql", "hive"})
SERVER_DIR = Path(__file__).resolve().parent


def _env_str(name: str, default: str = "") -> str:
    return str(os.getenv(name) or "").strip() or default


def _env_int(name: str, default: int) -> int:
    raw = _env_str(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} 必须是整数") from exc


def _server_path(raw: str, default: str) -> Path:
    value = Path(raw or default).expanduser()
    return value if value.is_absolute() else SERVER_DIR / value


@dataclass(frozen=True)
class Settings:
    mcp_host: str
    mcp_port: int
    mcp_auth_token: str
    db_type: str
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str
    db_charset: str
    connect_timeout_seconds: int
    query_timeout_seconds: int
    query_max_rows: int
    metadata_max_tables: int
    log_dir: Path

    @property
    def target_label(self) -> str:
        return f"{self.db_type}:{self.db_host}:{self.db_port}/{self.db_name}"

    def validate(self) -> None:
        if self.db_type not in SUPPORTED_DATABASE_TYPES:
            raise RuntimeError(
                f"ONTOLOGY_DB_TYPE 只支持 {', '.join(sorted(SUPPORTED_DATABASE_TYPES))}，当前: {self.db_type!r}"
            )
        missing = [
            name
            for name, value in (
                ("ONTOLOGY_DB_HOST", self.db_host),
                ("ONTOLOGY_DB_NAME", self.db_name),
                ("ONTOLOGY_DB_USER", self.db_user),
            )
            if not value
        ]
        if missing:
            raise RuntimeError(f"缺少数据库配置: {', '.join(missing)}")
        if self.mcp_port < 1 or self.db_port < 1:
            raise RuntimeError("MCP 端口和数据库端口必须大于 0")
        if self.query_timeout_seconds < 1:
            raise RuntimeError("ONTOLOGY_QUERY_TIMEOUT_SECONDS 必须大于 0")
        if not 1 <= self.query_max_rows <= 10000:
            raise RuntimeError("ONTOLOGY_QUERY_MAX_ROWS 必须在 1 到 10000 之间")
        if not 1 <= self.metadata_max_tables <= 10000:
            raise RuntimeError("ONTOLOGY_METADATA_MAX_TABLES 必须在 1 到 10000 之间")


def get_settings() -> Settings:
    settings = Settings(
        mcp_host=_env_str("ONTOLOGY_MCP_HOST", "127.0.0.1"),
        mcp_port=_env_int("ONTOLOGY_MCP_PORT", 3005),
        mcp_auth_token=_env_str("MCP_AUTH_TOKEN"),
        db_type=_env_str("ONTOLOGY_DB_TYPE", "mysql").lower(),
        db_host=_env_str("ONTOLOGY_DB_HOST"),
        db_port=_env_int("ONTOLOGY_DB_PORT", 3306),
        db_name=_env_str("ONTOLOGY_DB_NAME"),
        db_user=_env_str("ONTOLOGY_DB_USER"),
        db_password=os.getenv("ONTOLOGY_DB_PASSWORD", ""),
        db_charset=_env_str("ONTOLOGY_DB_CHARSET", "utf8mb4"),
        connect_timeout_seconds=_env_int("ONTOLOGY_DB_CONNECT_TIMEOUT_SECONDS", 10),
        query_timeout_seconds=_env_int("ONTOLOGY_QUERY_TIMEOUT_SECONDS", 60),
        query_max_rows=_env_int("ONTOLOGY_QUERY_MAX_ROWS", 1000),
        metadata_max_tables=_env_int("ONTOLOGY_METADATA_MAX_TABLES", 1000),
        log_dir=_server_path(_env_str("ONTOLOGY_LOG_DIR", ".run/logs"), ".run/logs"),
    )
    settings.validate()
    return settings


__all__ = ["SUPPORTED_DATABASE_TYPES", "Settings", "get_settings"]
