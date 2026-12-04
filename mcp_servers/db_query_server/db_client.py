"""Read-only MySQL client owned by the database query server."""

import pymysql

from .config import MCP_DIAG_DB_PASSWORD, MCP_DIAG_DB_USER
from .output import debug_log


class DBClient:
    def __init__(
        self,
        host: str,
        port: int = 3306,
        user: str | None = None,
        password: str | None = None,
        database: str = "",
    ):
        self.host = host
        self.port = port
        self.user = user if user is not None else MCP_DIAG_DB_USER
        self.password = password if password is not None else MCP_DIAG_DB_PASSWORD
        self.database = database
        self._conn = None

    def connect(self):
        if self._conn is not None:
            return self._conn

        self._conn = pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=15,
        )
        return self._conn

    def execute(self, sql: str, params=None) -> list:
        debug_log(f"[MySQL {self.host}:{self.port}] {sql}")
        conn = self.connect()
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


def get_db_client(db_host: str, port: int = 3306) -> DBClient:
    return DBClient(db_host, port=port)
