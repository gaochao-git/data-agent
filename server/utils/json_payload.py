"""Normalize JSON-like payloads received from models or external services."""

from __future__ import annotations

import json
from typing import Any

_JSON_DECODE_FAILED = object()


def _normalize_one_json_layer(current: Any, original_value: Any) -> Any:
    if not isinstance(current, str):
        return current
    text = current.strip()
    if not text:
        return current
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return _JSON_DECODE_FAILED


def json_dumps(payload: Any) -> str:
    """Serialize tool-style JSON payloads with stable human-readable indentation."""
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def normalize_json_like_payload(value: Any) -> Any:
    """Parse JSON strings, double-encoded JSON strings, and fenced JSON blocks."""
    current = value
    for _ in range(2):
        decoded = _normalize_one_json_layer(current, value)
        if decoded is _JSON_DECODE_FAILED:
            return value
        current = decoded
    return current


__all__ = ["json_dumps", "normalize_json_like_payload"]
