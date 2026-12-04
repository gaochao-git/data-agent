from pathlib import Path

from dotenv import load_dotenv

# 独立进程：只加载本 server 自己的 .env。
load_dotenv(Path(__file__).resolve().parent / ".env")

from .server import main

main()
