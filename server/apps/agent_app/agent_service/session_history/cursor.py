"""会话历史游标：对前端不透明，服务端编码实际翻页位置。"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

_CURSOR_VERSION = 1


class SessionHistoryCursorError(ValueError):
    """历史游标格式非法、版本不符或不属于当前来源。"""


def encode_cursor(kind: str, before: int) -> str:
    payload = {"v": _CURSOR_VERSION, "kind": kind, "before": int(before)}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None, *, kind: str) -> int | None:
    """返回当前来源内部的翻页位置；未传游标表示首屏。"""
    if cursor is None or cursor == "":
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload: Any = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, binascii.Error, UnicodeError) as exc:
        raise SessionHistoryCursorError("历史游标无效") from exc
    if not isinstance(payload, dict) or payload.get("v") != _CURSOR_VERSION:
        raise SessionHistoryCursorError("历史游标无效")
    if payload.get("kind") != kind:
        raise SessionHistoryCursorError("历史游标与来源不匹配")
    before = payload.get("before")
    if not isinstance(before, int) or isinstance(before, bool) or before < 0:
        raise SessionHistoryCursorError("历史游标无效")
    return before
