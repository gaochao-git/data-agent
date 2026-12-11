"""工具结果信封：查询结果统一走内部协议交给 ToolResultMiddleware 落盘。

MCP 工具与内置 ``semantic_query_tool`` 必须返回同一结构——``chatdata_internal_tool_result``
信封。两个入口各写一份会让中间件识别、前端渲染和结果文件命名口径漂移。
"""

from __future__ import annotations

import json
from typing import Any


def json_text(data: Any) -> str:
    """普通 JSON 结果：缩进 2 空格、保留中文。"""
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
