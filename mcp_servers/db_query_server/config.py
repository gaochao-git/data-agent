"""Database query MCP runtime configuration."""

import os
from pathlib import Path

CHAT_DATA_HOME = os.environ["CHAT_DATA_HOME"]


def _env_int(name: str, default: int) -> int:
    raw = str(os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_str(name: str, default: str) -> str:
    return str(os.getenv(name) or "").strip() or default


MCP_DB_QUERY_PORT = _env_int("MCP_DB_QUERY_PORT", 3001)

MCP_DIAG_DB_USER = _env_str("MCP_DIAG_DB_USER", "root")
MCP_DIAG_DB_PASSWORD = os.getenv("MCP_DIAG_DB_PASSWORD", "")

MCP_DIAG_SSH_PORT = _env_int("MCP_DIAG_SSH_PORT", 22)
MCP_DIAG_SSH_USERNAME = _env_str("MCP_DIAG_SSH_USERNAME", "root")
MCP_DIAG_SSH_KEY_FILE = _env_str("MCP_DIAG_SSH_KEY_FILE", "~/.ssh/id_rsa")


def mcp_server_tmp_dir() -> Path:
    """Return the private temporary directory for this server."""
    tmp_dir = Path(CHAT_DATA_HOME) / "tmp" / "mcp_servers" / "db_query_server"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    return tmp_dir
