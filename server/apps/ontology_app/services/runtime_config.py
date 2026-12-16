"""本体独立运行时的配置读取辅助。

仅保留数据源与查询运行时需要的环境变量解析函数，不引入智能体/LLM 依赖。
"""

from __future__ import annotations

import os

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
    """读取可选的正整数环境变量；未设置返回 None，非法时告警并按未设置处理。"""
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
    """读取布尔环境变量，仅接受 true/false（大小写不敏感），非法值直接报错。"""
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


# 查询结果行数上限的同步签名兜底值；运行期热值以 get_runtime_setting("CHATDATA_ROW_LIMIT")
# 为准（表 > env > 注册表默认），async 调用方解析后经 max_rows 参数下传。
DEFAULT_ROW_LIMIT = read_positive_int_env("CHATDATA_ROW_LIMIT", 100)
# 单条查询超时的硬上限（秒）：请求显式传参超过该值一律封顶，防止实质关闭超时。
MAX_QUERY_TIMEOUT_SECONDS = 3600


def normalize_row_limit(limit: int | None, max_rows: int | None = None) -> int:
    """读取请求行数限制，未传时使用全局配置；校验上限默认同全局配置，可由调用方传入热值覆盖。"""
    effective_max = DEFAULT_ROW_LIMIT if max_rows is None else max_rows
    if limit is None:
        return effective_max
    if not isinstance(limit, int) or limit < 1:
        raise ValueError(f"查询结果行数限制必须为正整数，当前值：{limit}")
    if limit > effective_max:
        raise ValueError(f"查询结果最多返回 {effective_max} 条，请调整查询条件")
    return limit


__all__ = [
    "DEFAULT_ROW_LIMIT",
    "MAX_QUERY_TIMEOUT_SECONDS",
    "normalize_row_limit",
    "read_bool_env",
    "read_optional_positive_int_env",
    "read_positive_int_env",
]
