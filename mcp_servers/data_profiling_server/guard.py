"""MCP 只读 SQL 的结构校验。

这里只判断语句是否具备只读形态，不替代数据库只读账号。实际的写权限必须由
MCP 私有 ``.env`` 中配置的数据库只读账号授权兜底。
"""

from __future__ import annotations

import re
from typing import Any

import sqlglot
from sqlglot import exp

_LEADING_COMMENT = re.compile(r"\A(?:\s|--[^\n]*(?:\n|$)|#[^\n]*(?:\n|$)|/\*.*?\*/)*", re.DOTALL)
_ALLOWED_PREFIXES = ("SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN")


def _leading_keyword(sql: str) -> str:
    text = _LEADING_COMMENT.sub("", str(sql or ""), count=1).lstrip()
    match = re.match(r"[A-Za-z]+", text)
    return match.group(0).upper() if match else ""


def _parsed_expressions(sql: str, source_type: str) -> list[Any]:
    dialect = "hive" if source_type == "hive" else "mysql"
    return [
        item for item in sqlglot.parse(sql, read=dialect, error_level=sqlglot.ErrorLevel.IGNORE) if item is not None
    ]


def validate_readonly_sql(sql: str, source_type: str) -> str:
    """校验单条只读 SQL，返回去掉末尾分号的原文。"""
    text = str(sql or "").strip()
    if not text:
        raise ValueError("SQL 不能为空")
    keyword = _leading_keyword(text)
    if keyword not in _ALLOWED_PREFIXES:
        raise ValueError("只允许只读 SQL: SELECT / WITH / SHOW / DESCRIBE / EXPLAIN")
    try:
        expressions = _parsed_expressions(text, source_type)
    except Exception as exc:
        raise ValueError(f"SQL 解析失败: {exc}") from exc
    if len(expressions) != 1:
        raise ValueError("一次只能执行一条 SQL")
    expression = expressions[0]
    if keyword in {"SELECT", "WITH"} and not isinstance(expression, exp.Query):
        raise ValueError("SELECT/WITH 必须产生只读查询")
    if list(expression.find_all(exp.Into)):
        raise ValueError("不允许 SELECT INTO OUTFILE/DUMPFILE 等写出语句")
    if keyword not in {"SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"}:
        raise ValueError("只允许只读 SQL")
    return text.rstrip().rstrip(";").rstrip()
