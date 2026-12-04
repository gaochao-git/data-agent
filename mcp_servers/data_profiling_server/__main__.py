"""独立启动入口：只加载数据剖析 MCP 自己的环境和物理连接配置。"""

from __future__ import annotations

import sys
from pathlib import Path

from dotenv import load_dotenv

SERVER_DIR = Path(__file__).resolve().parent
MCP_ENV_FILE = SERVER_DIR / ".env"

# 不加载 server/.env 或 server/conf/.env-*；物理库连接由 MCP 自己的 .env 维护。
load_dotenv(MCP_ENV_FILE, override=True)
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from server import main  # noqa: E402

main()
