"""会话历史游标：服务端编码实际翻页位置。"""

from __future__ import annotations


class SessionHistoryCursorError(ValueError):
    """历史游标格式非法。"""


def encode_cursor(before: int) -> str:
    return str(int(before))


def decode_cursor(cursor: str | None) -> int | None:
    """返回历史内部的翻页位置；来源由调用方路由决定。未传游标表示首屏。"""
    if cursor is None or cursor == "":
        return None
    try:
        before = int(cursor)
    except ValueError as exc:
        raise SessionHistoryCursorError("历史游标无效") from exc
    if before < 0:
        raise SessionHistoryCursorError("历史游标无效")
    return before
