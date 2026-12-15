"""MCP 工具结果信封：与历史 Query MCP 保持同一返回结构。

实现已收敛到 ``services/query/envelope.py``，本模块只做 re-export：
MCP 工具与内置工具共用同一份信封，避免结构漂移。
"""

from __future__ import annotations

from apps.chat_data_app.services.query.envelope import json_text, query_result, tool_result

__all__ = ["json_text", "query_result", "tool_result"]
