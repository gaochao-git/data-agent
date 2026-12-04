"""Data Profiling MCP 独立输出截断。"""

from __future__ import annotations


def truncate_output(output: str, *, max_size_kb: int) -> dict[str, object]:
    """按 UTF-8 字节预算截断输出，不依赖主项目数据目录。"""
    max_bytes = max(1, int(max_size_kb)) * 1024
    encoded = output.encode("utf-8")
    if len(encoded) <= max_bytes:
        return {"content": output, "truncated": False, "warning": None}
    content = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return {
        "content": content,
        "truncated": True,
        "warning": f"输出已截断：超过 {max_size_kb}KB 限制，请缩小查询范围或降低 max_rows。",
    }


__all__ = ["truncate_output"]
