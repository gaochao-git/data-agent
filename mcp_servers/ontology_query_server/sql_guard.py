"""Read-only SQL validation for the ontology query MCP server."""

from __future__ import annotations

import re

import sqlparse
from sqlparse import tokens as T

_MAX_SQL_CHARS = 100_000
_FORBIDDEN_SYNTAX = (
    re.compile(r"\bINTO\s+(OUTFILE|DUMPFILE)\b", re.IGNORECASE),
    re.compile(r"\bFOR\s+UPDATE\b", re.IGNORECASE),
    re.compile(r"\bLOCK\s+IN\s+SHARE\s+MODE\b", re.IGNORECASE),
)


class SQLValidationError(ValueError):
    """The supplied SQL is not a single read-only query."""


def _statements(sql: str):
    return [statement for statement in sqlparse.parse(sql) if str(statement).strip()]


def _executable_text(statement) -> str:
    pieces: list[str] = []
    for token in statement.flatten():
        if token.ttype in T.Comment or token.ttype in T.Literal.String:
            pieces.append(" ")
            continue
        pieces.append(str(token.value))
    return " ".join(pieces)


def _reject_write_keywords(statement) -> None:
    for token in statement.flatten():
        keyword = str(token.value).upper()
        if token.ttype in T.Keyword.DML and keyword != "SELECT":
            raise SQLValidationError(f"只允许 SELECT 查询，检测到: {keyword}")
        if token.ttype in T.Keyword.DDL:
            raise SQLValidationError(f"不允许 DDL，检测到: {keyword}")


def validate_readonly_sql(sql: str) -> str:
    """Return normalized SQL when it is exactly one read-only SELECT/WITH statement."""
    normalized = str(sql or "").strip()
    if not normalized:
        raise SQLValidationError("SQL 不能为空")
    if len(normalized) > _MAX_SQL_CHARS:
        raise SQLValidationError(f"SQL 超过 {_MAX_SQL_CHARS} 字符上限")
    if "/*!" in normalized:
        raise SQLValidationError("不允许 MySQL 可执行注释 /*! ... */")
    statements = _statements(normalized)
    if len(statements) != 1:
        raise SQLValidationError("一次只能执行一条 SQL")
    statement = statements[0]
    if statement.get_type() != "SELECT":
        raise SQLValidationError("只允许 SELECT 或 WITH ... SELECT 查询")
    _reject_write_keywords(statement)
    executable = _executable_text(statement)
    for pattern in _FORBIDDEN_SYNTAX:
        if pattern.search(executable):
            raise SQLValidationError(f"SQL 包含不允许的写入/锁语法: {pattern.pattern}")
    return normalized


__all__ = ["SQLValidationError", "validate_readonly_sql"]
