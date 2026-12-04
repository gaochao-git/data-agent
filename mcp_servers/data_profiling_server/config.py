"""Data Profiling MCP 独立配置。

一个 MCP 进程只连接一个物理库。连接信息只来自
``mcp_servers/data_profiling_server/.env`` 或该 MCP 进程环境，不读取主项目数据源目录。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

_SOURCE_TYPES = frozenset({"mysql", "hive"})
_DEFAULT_PORTS = {"mysql": 3306, "hive": 10000}


def env_value(name: str) -> str:
    """读取 MCP 自有环境变量。"""
    return str(os.getenv(name) or "").strip()


def env_int(name: str, default: int) -> int:
    raw = env_value(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


@dataclass(frozen=True)
class DatabaseConfig:
    """当前 MCP 实例唯一连接的物理数据库。"""

    datasource_group_name: str
    source_type: str
    host: str = field(repr=False)
    port: int
    database: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    connect_timeout_seconds: int

    def to_public_dict(self) -> dict[str, str]:
        """只暴露建模联动所需的非敏感信息。"""
        return {
            "datasource_group_name": self.datasource_group_name,
            "source_type": self.source_type,
            "database": self.database,
        }


def _split_address(address: str, default_port: int) -> tuple[str, int]:
    raw = str(address or "").strip()
    if not raw:
        raise RuntimeError("MCP_DATA_PROFILING_ADDRESS is required")
    if raw.startswith("["):
        closing = raw.find("]")
        if closing < 0:
            raise RuntimeError("MCP_DATA_PROFILING_ADDRESS has an invalid IPv6 address")
        host = raw[1:closing]
        suffix = raw[closing + 1 :]
        if not suffix:
            return host, default_port
        if not suffix.startswith(":"):
            raise RuntimeError("MCP_DATA_PROFILING_ADDRESS has an invalid port")
        port_text = suffix[1:]
    elif raw.count(":") == 1:
        host, port_text = raw.rsplit(":", 1)
    else:
        return raw, default_port
    try:
        port = int(port_text)
    except ValueError as exc:
        raise RuntimeError("MCP_DATA_PROFILING_ADDRESS has an invalid port") from exc
    if not host or port <= 0:
        raise RuntimeError("MCP_DATA_PROFILING_ADDRESS must be host[:port]")
    return host, port


def load_database_config() -> DatabaseConfig:
    """读取当前 MCP 唯一物理库连接；配置变更在下次工具调用生效。"""
    datasource_group_name = env_value("MCP_DATA_PROFILING_DATASOURCE_GROUP")
    if not datasource_group_name:
        raise RuntimeError("MCP_DATA_PROFILING_DATASOURCE_GROUP is required")
    if len(datasource_group_name) > 128:
        raise RuntimeError("MCP_DATA_PROFILING_DATASOURCE_GROUP cannot exceed 128 characters")

    source_type = env_value("MCP_DATA_PROFILING_SOURCE_TYPE").lower()
    if source_type not in _SOURCE_TYPES:
        raise RuntimeError("MCP_DATA_PROFILING_SOURCE_TYPE must be mysql or hive")

    database = env_value("MCP_DATA_PROFILING_DATABASE")
    if not database:
        raise RuntimeError("MCP_DATA_PROFILING_DATABASE is required")
    host, port = _split_address(
        env_value("MCP_DATA_PROFILING_ADDRESS"),
        _DEFAULT_PORTS[source_type],
    )
    username = env_value("MCP_DATA_PROFILING_USERNAME")
    if source_type == "mysql" and not username:
        raise RuntimeError("MCP_DATA_PROFILING_USERNAME is required for MySQL")

    return DatabaseConfig(
        datasource_group_name=datasource_group_name,
        source_type=source_type,
        host=host,
        port=port,
        database=database,
        username=username,
        password=str(os.getenv("MCP_DATA_PROFILING_PASSWORD") or ""),
        connect_timeout_seconds=env_int("MCP_DATA_PROFILING_CONNECT_TIMEOUT_SECONDS", 10),
    )


def server_settings() -> tuple[str, int]:
    """返回 MCP HTTP 启动参数。鉴权由 JWT verifier 独立负责。"""
    host = env_value("MCP_HOST") or "0.0.0.0"
    port = env_int("MCP_PORT", 3003)
    return host, port
