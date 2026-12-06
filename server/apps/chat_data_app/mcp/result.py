"""MCP 工具结果信封：与历史 Query MCP 保持同一返回结构。"""

from __future__ import annotations

import json
from typing import Any


def json_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


def query_result(result: dict[str, Any]) -> str:
    """把查询结果包装成统一的 query_result 信封。"""
    return json_text(
        {
            "type": "chatdata_internal_tool_result",
            "version": 1,
            "kind": "query_result",
            "payload": result["payload"],
            "meta": {"query_mode": result.get("query_mode") or ""},
        }
    )


def tool_result(result: dict[str, Any]) -> str:
    """有 query_mode 的查询走 query_result 信封，普通 JSON 结果原样返回。"""
    query_mode = str(result.get("query_mode") or "")
    return query_result(result) if query_mode else json_text(result["payload"])


__all__ = ["json_text", "query_result", "tool_result"]
