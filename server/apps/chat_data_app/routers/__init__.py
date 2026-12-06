"""ChatData routers 共享 OpenAPI 响应声明（权威定义在 utils.response）。"""

from __future__ import annotations

from utils.response import BINARY_RESPONSES, JSON_API_RESPONSES, SSE_RESPONSES

__all__ = ["BINARY_RESPONSES", "JSON_API_RESPONSES", "SSE_RESPONSES"]
