"""Agent runtime environment configuration.

This module owns generic Agent defaults and environment parsing. It must not
import concrete business services or DAOs.
"""

from __future__ import annotations

import math
import os
from typing import Literal, cast

from utils.logger import get_logger

logger = get_logger(__name__)


def read_positive_int_env(name: str, default: int) -> int:
    """读取正整数环境变量，非法时回退默认值。"""
    raw_value = str(os.getenv(name) or "").strip()
    if not raw_value:
        return default
    try:
        value = int(raw_value)
    except ValueError:
        logger.warning("环境变量 %s=%r 不是合法整数，回退默认值 %s", name, raw_value, default)
        return default
    if value < 1:
        logger.warning("环境变量 %s=%s 小于 1，回退默认值 %s", name, value, default)
        return default
    return value


def read_optional_positive_int_env(name: str) -> int | None:
    """读取可选的正整数环境变量；未设置或非法时返回 None。"""
    raw_value = str(os.getenv(name) or "").strip()
    if not raw_value:
        return None
    try:
        value = int(raw_value)
    except ValueError:
        logger.warning("环境变量 %s=%r 不是合法整数，忽略该覆盖配置", name, raw_value)
        return None
    if value < 1:
        logger.warning("环境变量 %s=%s 小于 1，忽略该覆盖配置", name, value)
        return None
    return value


def read_bool_env(name: str, default: bool = False) -> bool:
    """读取布尔环境变量，仅接受 true/false。"""
    raw_value = str(os.getenv(name) or "").strip().lower()
    if not raw_value:
        return default
    if raw_value == "true":
        return True
    if raw_value == "false":
        return False
    raise ValueError(
        f"环境变量 {name}={raw_value!r} 不是合法布尔值（仅接受 true/false，"
        "大小写不敏感）。安全相关开关不允许静默回退默认值，请修正配置后重启。"
    )


DEFAULT_ROW_LIMIT = read_positive_int_env("CHATDATA_ROW_LIMIT", 100)
MAX_QUERY_TIMEOUT_SECONDS = 3600
TOOL_RESULT_OFFLOAD_SIZE = read_positive_int_env("CHAT_DATA_TOOL_RESULT_OFFLOAD_SIZE", 32000)
SUBAGENT_RESULT_PREVIEW_MAX_CHARS = TOOL_RESULT_OFFLOAD_SIZE
AGENT_RECURSION_LIMIT = read_positive_int_env("CHAT_DATA_AGENT_RECURSION_LIMIT", 40)
FILE_READ_MAX_CHARS = max(4096, read_positive_int_env("CHAT_DATA_FILE_READ_MAX_CHARS", 25000))
TEXT_PREVIEW_MAX_MB = read_positive_int_env("CHAT_DATA_TEXT_PREVIEW_MAX_MB", 5)
OFFICE_PREVIEW_SOURCE_MAX_MB = read_positive_int_env("CHAT_DATA_OFFICE_PREVIEW_SOURCE_MAX_MB", 50)
WORKSPACE_ARCHIVE_MAX_MB = read_positive_int_env("CHAT_DATA_WORKSPACE_ARCHIVE_MAX_MB", 50)
DEFAULT_CONTEXT_WINDOW = 128000

_raw_workspace_backend = str(os.getenv("CHAT_DATA_DEFAULT_WORKSPACE_BACKEND") or "local").strip().lower() or "local"
if _raw_workspace_backend not in ("local", "sandbox"):
    logger.warning(
        "CHAT_DATA_DEFAULT_WORKSPACE_BACKEND=%r 非法，回退 local",
        _raw_workspace_backend,
    )
    _raw_workspace_backend = "local"
CHAT_DATA_DEFAULT_WORKSPACE_BACKEND = cast('Literal["local", "sandbox"]', _raw_workspace_backend)
CHAT_DATA_DEFAULT_EXPLORE_SUBAGENT_ENABLED = read_bool_env("CHAT_DATA_DEFAULT_EXPLORE_SUBAGENT_ENABLED", False)
CHAT_DATA_DEFAULT_GENERAL_SUBAGENT_ENABLED = read_bool_env("CHAT_DATA_DEFAULT_GENERAL_SUBAGENT_ENABLED", False)
SEMANTIC_MODEL_DISCOVERY_HINT = "按当前查询技能的说明检索并确认语义模型"

CONTEXT_COMPRESSION_ENABLED = read_bool_env("CHAT_DATA_CONTEXT_COMPRESSION_ENABLED", True)
CONTEXT_COMPRESSION_DEFAULT_TRIGGER_RATIO = 0.70
CONTEXT_COMPRESSION_MAX_TRIGGER_RATIO = 0.95
CONTEXT_USAGE_SHOW_SYSTEM_PROMPT = read_bool_env("CHAT_DATA_CONTEXT_USAGE_SHOW_SYSTEM_PROMPT", False)
LLM_FIRST_TOKEN_TIMEOUT_SECONDS = read_positive_int_env("CHAT_DATA_LLM_FIRST_TOKEN_TIMEOUT_SECONDS", 60)


def read_bounded_float_env(name: str, default: float, *, minimum: float, maximum: float) -> float:
    """读取并限制浮点环境变量。"""
    raw = str(os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return min(max(value, minimum), maximum)


def read_compression_trigger_ratio_env() -> float:
    """读取上下文压缩触发比例，非法值直接拒绝启动。"""
    name = "CHAT_DATA_CONTEXT_COMPRESSION_TRIGGER_RATIO"
    raw = str(os.getenv(name) or "").strip()
    if not raw:
        return CONTEXT_COMPRESSION_DEFAULT_TRIGGER_RATIO
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} 必须是 0 到 {CONTEXT_COMPRESSION_MAX_TRIGGER_RATIO} 之间的数字") from exc
    if not math.isfinite(value) or value <= 0 or value > CONTEXT_COMPRESSION_MAX_TRIGGER_RATIO:
        raise RuntimeError(f"{name} 必须大于 0 且不超过 {CONTEXT_COMPRESSION_MAX_TRIGGER_RATIO}，当前值: {value}")
    return value


def get_context_compression_config() -> dict:
    """读取智能问数上下文压缩配置。"""
    return {
        "enabled": CONTEXT_COMPRESSION_ENABLED,
        "trigger_ratio": read_compression_trigger_ratio_env(),
    }


def is_context_usage_system_prompt_visible() -> bool:
    """是否在上下文预算明细中展示 system prompt 原文。"""
    return CONTEXT_USAGE_SHOW_SYSTEM_PROMPT


def normalize_row_limit(limit: int | None, max_rows: int | None = None) -> int:
    """读取请求行数限制，未传时使用全局配置。"""
    effective_max = DEFAULT_ROW_LIMIT if max_rows is None else max_rows
    if limit is None:
        return effective_max
    if not isinstance(limit, int) or limit < 1:
        raise ValueError(f"查询结果行数限制必须为正整数，当前值：{limit}")
    if limit > effective_max:
        raise ValueError(f"查询结果最多返回 {effective_max} 条，请调整查询条件")
    return limit


__all__ = [
    "AGENT_RECURSION_LIMIT",
    "CHAT_DATA_DEFAULT_EXPLORE_SUBAGENT_ENABLED",
    "CHAT_DATA_DEFAULT_GENERAL_SUBAGENT_ENABLED",
    "CHAT_DATA_DEFAULT_WORKSPACE_BACKEND",
    "CONTEXT_COMPRESSION_DEFAULT_TRIGGER_RATIO",
    "CONTEXT_COMPRESSION_ENABLED",
    "CONTEXT_COMPRESSION_MAX_TRIGGER_RATIO",
    "CONTEXT_USAGE_SHOW_SYSTEM_PROMPT",
    "DEFAULT_CONTEXT_WINDOW",
    "DEFAULT_ROW_LIMIT",
    "FILE_READ_MAX_CHARS",
    "LLM_FIRST_TOKEN_TIMEOUT_SECONDS",
    "MAX_QUERY_TIMEOUT_SECONDS",
    "OFFICE_PREVIEW_SOURCE_MAX_MB",
    "SEMANTIC_MODEL_DISCOVERY_HINT",
    "SUBAGENT_RESULT_PREVIEW_MAX_CHARS",
    "TEXT_PREVIEW_MAX_MB",
    "TOOL_RESULT_OFFLOAD_SIZE",
    "WORKSPACE_ARCHIVE_MAX_MB",
    "get_context_compression_config",
    "is_context_usage_system_prompt_visible",
    "normalize_row_limit",
    "read_bool_env",
    "read_bounded_float_env",
    "read_compression_trigger_ratio_env",
    "read_optional_positive_int_env",
    "read_positive_int_env",
]
