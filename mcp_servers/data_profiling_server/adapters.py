"""MySQL / Hive 只读元数据与 SQL 执行适配器。"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pymysql
from config import DatabaseConfig
from guard import validate_readonly_sql
from pyhive import hive

logger = logging.getLogger(__name__)
JS_SAFE_INTEGER_MAX = 2**53 - 1
IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _env_int(name: str, default: int) -> int:
    raw = str(os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _connect_timeout() -> int:
    return _env_int("MCP_DATA_PROFILING_CONNECT_TIMEOUT_SECONDS", 10)


def default_max_rows() -> int:
    return _env_int("MCP_DATA_PROFILING_DEFAULT_MAX_ROWS", 2000)


def hard_max_rows() -> int:
    return max(default_max_rows(), _env_int("MCP_DATA_PROFILING_MAX_ROWS", 10000))


def _source_query_timeout(source_type: str) -> int:
    if source_type == "hive":
        return _env_int("MCP_DATA_PROFILING_HIVE_QUERY_TIMEOUT_SECONDS", 600)
    return _env_int("MCP_DATA_PROFILING_MYSQL_QUERY_TIMEOUT_SECONDS", 60)


def normalize_timeout(source_type: str, requested: Any) -> int:
    """使用数据源类型默认超时；调用方显式值优先。"""
    default = _source_query_timeout(source_type)
    if requested is None or requested == "":
        return default
    try:
        value = int(requested)
    except (TypeError, ValueError) as exc:
        raise ValueError("timeout_seconds 必须是正整数") from exc
    if value <= 0:
        raise ValueError("timeout_seconds 必须是正整数")
    return value


def normalize_max_rows(requested: Any) -> int:
    if requested is None or requested == "":
        return default_max_rows()
    try:
        value = int(requested)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_rows 必须是正整数") from exc
    if value <= 0:
        raise ValueError("max_rows 必须是正整数")
    return min(value, hard_max_rows())


def validate_identifier(value: Any, field_name: str, *, allow_database: bool = True) -> str:
    text = str(value or "").strip()
    parts = text.split(".")
    if (
        not text
        or len(parts) > (2 if allow_database else 1)
        or any(not IDENTIFIER_PATTERN.fullmatch(part) for part in parts)
    ):
        raise ValueError(f"{field_name} 不是合法标识符: {text!r}")
    return text


def quote_identifier(value: str) -> str:
    validated = validate_identifier(value, "identifier")
    return ".".join(f"`{part}`" for part in validated.split("."))


def _quote_literal(value: str) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def _serialize(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > JS_SAFE_INTEGER_MAX:
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _unique_columns(description: Any) -> list[str]:
    columns: list[str] = []
    counts: dict[str, int] = {}
    for item in description or []:
        raw_name = item[0] if isinstance(item, (tuple, list)) and item else getattr(item, "name", "")
        name = str(raw_name or f"column_{len(columns) + 1}")
        counts[name] = counts.get(name, 0) + 1
        columns.append(name if counts[name] == 1 else f"{name}_{counts[name]}")
    return columns


def _rows_as_dicts(rows: list[Any], columns: list[str]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            result.append({str(key): _serialize(value) for key, value in row.items()})
        else:
            result.append(
                {column: _serialize(row[index] if index < len(row) else None) for index, column in enumerate(columns)}
            )
    return result


def _success_result(
    *,
    target: DatabaseConfig,
    sql: str,
    columns: list[str],
    rows: list[Any],
    truncated: bool,
    elapsed_ms: int,
    max_rows: int,
) -> dict[str, Any]:
    return {
        "status": "succeeded",
        "datasource_group_name": target.datasource_group_name,
        "source_type": target.source_type,
        "database": target.database,
        "sql": sql,
        "columns": columns,
        "data": _rows_as_dicts(rows, columns),
        "returned_rows": len(rows),
        "max_rows": max_rows,
        "truncated": truncated,
        "execution_time_ms": elapsed_ms,
    }


def _connect_mysql(target: DatabaseConfig, timeout_seconds: int) -> pymysql.Connection:
    connection = pymysql.connect(
        host=target.host,
        port=target.port,
        database=target.database,
        user=target.username,
        password=target.password,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.Cursor,
        autocommit=False,
        connect_timeout=target.connect_timeout_seconds or _connect_timeout(),
        read_timeout=timeout_seconds,
        write_timeout=timeout_seconds,
    )
    return connection


def _start_mysql_readonly_transaction(cursor: pymysql.cursors.Cursor) -> None:
    try:
        cursor.execute("START TRANSACTION READ ONLY")
    except pymysql.MySQLError as exc:
        # 老版本 MySQL 不支持 READ ONLY 事务语法；数据库只读账号仍是最终权限边界。
        logger.warning("目标 MySQL 不支持 READ ONLY 事务，继续依赖只读账号授权: %s", exc)
        cursor.execute("START TRANSACTION")


def execute_mysql_readonly(
    target: DatabaseConfig,
    sql: str,
    max_rows: int,
    timeout_seconds: int,
) -> dict[str, Any]:
    safe_sql = validate_readonly_sql(sql, "mysql")
    started = time.monotonic()
    connection = _connect_mysql(target, timeout_seconds)
    try:
        with connection.cursor() as cursor:
            _start_mysql_readonly_transaction(cursor)
            cursor.execute(safe_sql)
            columns = _unique_columns(cursor.description)
            rows = list(cursor.fetchmany(max_rows + 1)) if cursor.description else []
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
    finally:
        connection.rollback()
        connection.close()
    return _success_result(
        target=target,
        sql=safe_sql,
        columns=columns,
        rows=rows,
        truncated=truncated,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        max_rows=max_rows,
    )


def _apply_hive_socket_timeout(transport: Any, timeout_seconds: int) -> None:
    visited: set[int] = set()
    stack = [transport]
    while stack:
        current = stack.pop()
        if current is None or id(current) in visited:
            continue
        visited.add(id(current))
        set_timeout = getattr(current, "setTimeout", None)
        if callable(set_timeout):
            try:
                set_timeout(timeout_seconds * 1000)
            except Exception:
                logger.debug("设置 Hive transport 超时失败", exc_info=True)
        handle = getattr(current, "handle", None)
        if handle is not None and hasattr(handle, "settimeout"):
            try:
                handle.settimeout(timeout_seconds)
            except Exception:
                logger.debug("设置 Hive socket 超时失败", exc_info=True)
        for attribute in ("_trans", "_transport", "_sock", "sock", "_TSaslClientTransport__trans"):
            nested = getattr(current, attribute, None)
            if nested is not None:
                stack.append(nested)


def _connect_hive(target: DatabaseConfig, timeout_seconds: int) -> hive.Connection:
    params: dict[str, Any] = {
        "host": target.host,
        "port": target.port,
        "database": target.database,
    }
    if target.username:
        params["username"] = target.username
    if target.password:
        params["password"] = target.password
    connection = hive.connect(**params)
    _apply_hive_socket_timeout(getattr(connection, "_transport", None), timeout_seconds)
    return connection


def execute_hive_readonly(target: DatabaseConfig, sql: str, max_rows: int, timeout_seconds: int) -> dict[str, Any]:
    safe_sql = validate_readonly_sql(sql, "hive")
    started = time.monotonic()
    connection = _connect_hive(target, timeout_seconds)
    try:
        cursor = connection.cursor()
        cursor.execute(safe_sql)
        columns = _unique_columns(cursor.description)
        rows = list(cursor.fetchmany(max_rows + 1)) if cursor.description else []
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
    finally:
        connection.close()
    return _success_result(
        target=target,
        sql=safe_sql,
        columns=columns,
        rows=rows,
        truncated=truncated,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        max_rows=max_rows,
    )


def execute_readonly_query(
    target: DatabaseConfig,
    *,
    sql: str,
    requested_max_rows: Any = None,
    requested_timeout_seconds: Any = None,
) -> dict[str, Any]:
    max_rows = normalize_max_rows(requested_max_rows)
    timeout_seconds = normalize_timeout(target.source_type, requested_timeout_seconds)
    if target.source_type == "mysql":
        return execute_mysql_readonly(target, sql, max_rows, timeout_seconds)
    if target.source_type == "hive":
        return execute_hive_readonly(target, sql, max_rows, timeout_seconds)
    raise ValueError(f"不支持的数据源类型: {target.source_type}")


def list_schemas(target: DatabaseConfig) -> dict[str, Any]:
    return execute_readonly_query(target, sql="SHOW DATABASES", requested_max_rows=hard_max_rows())


def list_tables(target: DatabaseConfig, *, database: str = "") -> dict[str, Any]:
    selected_database = validate_identifier(database or target.database, "database", allow_database=False)
    if target.source_type == "mysql":
        sql = f"""
            SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE, TABLE_COMMENT
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = {_quote_literal(selected_database)}
            ORDER BY TABLE_NAME
        """
    else:
        sql = f"SHOW TABLES IN {quote_identifier(selected_database)}"
    return execute_readonly_query(target, sql=sql, requested_max_rows=hard_max_rows())


def describe_table(target: DatabaseConfig, *, table_name: str, database: str = "") -> dict[str, Any]:
    name = validate_identifier(table_name, "table_name")
    if target.source_type == "mysql":
        qualified = quote_identifier(name if "." in name else f"{database or target.database}.{name}")
        sql = f"SHOW FULL COLUMNS FROM {qualified}"
    else:
        qualified = quote_identifier(name if "." in name else f"{database or target.database}.{name}")
        sql = f"DESCRIBE FORMATTED {qualified}"
    return execute_readonly_query(target, sql=sql)
