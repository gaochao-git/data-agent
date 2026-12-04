"""Private audit log owned by the ontology query MCP server."""

from __future__ import annotations

import threading
from datetime import datetime

from .config import get_settings

_LOG_LOCK = threading.Lock()


def diagnostic_log(message: str) -> None:
    """Append one audit line under this server's private log directory."""
    now = datetime.now()
    settings = get_settings()
    log_dir = settings.chat_data_home / "logs" / "mcp_servers" / "ontology_query_server"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{now:%Y-%m-%d}.log"
    line = f"{now:%Y-%m-%d %H:%M:%S} {message}\n"
    with _LOG_LOCK, log_path.open("a", encoding="utf-8") as handle:
        handle.write(line)


__all__ = ["diagnostic_log"]
