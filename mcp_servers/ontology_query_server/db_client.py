"""Independent MySQL/Hive client for ontology metadata and read-only queries."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pymysql
from pymysql.cursors import Cursor, DictCursor

from .config import Settings

logger = logging.getLogger(__name__)
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_]+$")


class DatabaseClient:
    """One request-scoped database client with no global connection state."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        if self.settings.db_type == "mysql":
            connection = pymysql.connect(
                host=self.settings.db_host,
                port=self.settings.db_port,
                user=self.settings.db_user,
                password=self.settings.db_password,
                database=self.settings.db_name,
                charset=self.settings.db_charset,
                cursorclass=DictCursor,
                autocommit=True,
                connect_timeout=self.settings.connect_timeout_seconds,
                read_timeout=self.settings.query_timeout_seconds,
                write_timeout=self.settings.query_timeout_seconds,
            )
        else:
            from pyhive import hive

            params: dict[str, Any] = {
                "host": self.settings.db_host,
                "port": self.settings.db_port,
                "database": self.settings.db_name,
            }
            if self.settings.db_user:
                params["username"] = self.settings.db_user
            if self.settings.db_password:
                params["password"] = self.settings.db_password
            connection = hive.connect(**params)
            transport = getattr(connection, "_transport", None)
            if transport is not None and hasattr(transport, "setTimeout"):
                transport.setTimeout(self.settings.query_timeout_seconds * 1000)
        try:
            yield connection
        finally:
            connection.close()

    def list_tables(self, keyword: str = "", limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), self.settings.metadata_max_tables))
        if self.settings.db_type == "mysql":
            return self._mysql_list_tables(keyword, limit)
        return self._hive_list_tables(keyword, limit)

    def _mysql_list_tables(self, keyword: str, limit: int) -> list[dict[str, Any]]:
        where = ["TABLE_SCHEMA = %s"]
        params: list[Any] = [self.settings.db_name]
        if keyword:
            where.append("TABLE_NAME LIKE %s")
            params.append(f"%{keyword}%")
        params.append(limit)
        sql = (
            "SELECT TABLE_NAME AS table_name, TABLE_TYPE AS table_type, "
            "TABLE_COMMENT AS table_comment "
            "FROM information_schema.TABLES "
            f"WHERE {' AND '.join(where)} "
            "ORDER BY TABLE_NAME LIMIT %s"
        )
        with self._connection() as connection, connection.cursor() as cursor:
            cursor.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]

    def _hive_list_tables(self, keyword: str, limit: int) -> list[dict[str, Any]]:
        with self._connection() as connection, connection.cursor() as cursor:
            cursor.execute("SHOW TABLES")
            names = [str(row[0]) for row in cursor.fetchall() if row and row[0]]
        if keyword:
            lowered = keyword.lower()
            names = [name for name in names if lowered in name.lower()]
        return [{"table_name": name, "table_type": "TABLE", "table_comment": ""} for name in names[:limit]]

    def describe_table(self, table_name: str) -> dict[str, Any]:
        name = str(table_name or "").strip()
        if not _IDENTIFIER_PATTERN.fullmatch(name):
            raise ValueError("table_name 只能包含字母、数字和下划线")
        if self.settings.db_type == "mysql":
            return self._mysql_describe_table(name)
        return self._hive_describe_table(name)

    def _mysql_describe_table(self, table_name: str) -> dict[str, Any]:
        table_sql = (
            "SELECT TABLE_NAME AS table_name, TABLE_TYPE AS table_type, TABLE_COMMENT AS table_comment "
            "FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s"
        )
        column_sql = (
            "SELECT COLUMN_NAME AS column_name, DATA_TYPE AS data_type, COLUMN_TYPE AS column_type, "
            "IS_NULLABLE AS is_nullable, COLUMN_DEFAULT AS column_default, COLUMN_KEY AS column_key, "
            "EXTRA AS extra, COLUMN_COMMENT AS column_comment "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
            "ORDER BY ORDINAL_POSITION"
        )
        with self._connection() as connection, connection.cursor() as cursor:
            cursor.execute(table_sql, (self.settings.db_name, table_name))
            table = cursor.fetchone()
            if not table:
                raise ValueError(f"表不存在或当前账号不可见: {table_name}")
            cursor.execute(column_sql, (self.settings.db_name, table_name))
            columns = [
                {
                    "name": row["column_name"],
                    "data_type": row["data_type"],
                    "column_type": row["column_type"],
                    "nullable": row["is_nullable"] == "YES",
                    "default": row["column_default"],
                    "key": row["column_key"],
                    "extra": row["extra"],
                    "comment": row["column_comment"],
                    "is_partition": False,
                }
                for row in cursor.fetchall()
            ]
        return {**dict(table), "columns": columns}

    def _hive_describe_table(self, table_name: str) -> dict[str, Any]:
        with self._connection() as connection, connection.cursor() as cursor:
            cursor.execute(f"DESCRIBE FORMATTED `{table_name}`")
            rows = cursor.fetchall()
        columns: list[dict[str, Any]] = []
        table_comment = ""
        section = "columns"
        seen: set[str] = set()
        for raw_row in rows:
            row = list(raw_row or [])
            name = str(row[0] if row else "").strip()
            data_type = str(row[1] if len(row) > 1 and row[1] else "").strip()
            comment = str(row[2] if len(row) > 2 and row[2] else "").strip()
            if name == "# Partition Information":
                section = "partition"
                continue
            if name.startswith("#"):
                section = "details" if name == "# Detailed Table Information" else section
                continue
            if section == "details":
                table_comment = self._hive_table_comment(name, data_type, comment) or table_comment
                continue
            if not name or name in seen:
                continue
            seen.add(name)
            columns.append(
                {
                    "name": name,
                    "data_type": data_type,
                    "column_type": data_type,
                    "nullable": True,
                    "default": None,
                    "key": "",
                    "extra": "",
                    "comment": comment,
                    "is_partition": section == "partition",
                }
            )
        return {
            "table_name": table_name,
            "table_type": "TABLE",
            "table_comment": table_comment,
            "columns": columns,
        }

    @staticmethod
    def _hive_table_comment(name: str, data_type: str, comment: str) -> str:
        if not name and data_type.lower() == "comment":
            return comment
        if name.lower() == "comment":
            return data_type
        return ""

    def query(self, sql: str, max_rows: int) -> dict[str, Any]:
        started = time.perf_counter()
        with self._connection() as connection:
            # Query rows use tuple cursor so duplicate selected aliases are not overwritten.
            cursor = connection.cursor(Cursor) if self.settings.db_type == "mysql" else connection.cursor()
            try:
                if self.settings.db_type == "mysql":
                    self._configure_mysql_timeout(cursor)
                    self._configure_mysql_read_only(cursor)
                cursor.execute(sql)
                columns = [str(item[0]) for item in (cursor.description or [])]
                raw_rows = cursor.fetchmany(max_rows + 1)
            finally:
                cursor.close()
        truncated = len(raw_rows) > max_rows
        visible_rows = raw_rows[:max_rows]
        rows = [self._row_to_dict(row, columns) for row in visible_rows]
        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        }

    def _configure_mysql_timeout(self, cursor: Any) -> None:
        timeout_ms = self.settings.query_timeout_seconds * 1000
        try:
            cursor.execute("SET SESSION MAX_EXECUTION_TIME = %s", (timeout_ms,))
        except Exception as exc:  # noqa: BLE001 - 兼容不支持该变量的 MySQL/MariaDB
            logger.warning("设置 MySQL MAX_EXECUTION_TIME 失败: %s", exc)

    @staticmethod
    def _configure_mysql_read_only(cursor: Any) -> None:
        try:
            cursor.execute("SET SESSION TRANSACTION READ ONLY")
        except Exception as exc:  # noqa: BLE001 - 只读账号仍是最终边界
            logger.warning("设置 MySQL 只读事务失败，请确认连接账号本身为只读账号: %s", exc)

    @staticmethod
    def _row_to_dict(row: Any, columns: list[str]) -> dict[str, Any]:
        if isinstance(row, dict):
            return dict(row)
        return dict(zip(columns, row, strict=False))


__all__ = ["DatabaseClient"]
