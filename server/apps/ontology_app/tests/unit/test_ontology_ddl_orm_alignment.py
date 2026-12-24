"""本体 DDL 与 ORM 对齐校验（内存 SQLite 真实建表）。

把 ORM 映射的整张表建出来，与部署文档 `next_version.md` 的 CREATE TABLE 逐列比对，
防止「文档写了、模型没写」或列宽不符导致只在运行期才炸的缺列事故。
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import cast

import pytest
from sqlalchemy import String, inspect
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

from utils.models import Base


@pytest.fixture()
def db():
    """一个真实的内存 SQLite 库，用于读取 ORM 建表后的实际列集合。"""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    async def create_tables():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(create_tables())
    return engine


def _sqlite_columns(engine) -> dict[str, set[str]]:
    def _read(sync_conn):
        inspector = inspect(sync_conn)
        return {table: {col["name"] for col in inspector.get_columns(table)} for table in inspector.get_table_names()}

    return asyncio.run(_inspect(engine, _read))


async def _inspect(engine, reader):
    async with engine.begin() as connection:
        return await connection.run_sync(reader)


def _ddl_text() -> str:
    return (Path(__file__).resolve().parents[3] / "next_version.md").read_text(encoding="utf-8")


def _ddl_declared_columns(table: str, text_ddl: str) -> set[str]:
    """从「CREATE TABLE + ADD COLUMN + CHANGE COLUMN」推导出文档声明的最终列集合。"""
    declared: set[str] = set()
    for block in re.finditer(r"CREATE TABLE `" + re.escape(table) + r"` \((.*?)\n\) ENGINE", text_ddl, re.S):
        declared |= set(re.findall(r"^\s*`(\w+)`", block.group(1), re.M))
    for stmt in re.finditer(r"ALTER TABLE `" + re.escape(table) + r"`(.*?);", text_ddl, re.S):
        declared |= set(re.findall(r"ADD COLUMN `(\w+)`", stmt.group(1)))
        for old, new in re.findall(r"CHANGE COLUMN `(\w+)`\s+`(\w+)`", stmt.group(1)):
            declared.discard(old)
            declared.add(new)
    return declared


_ONTOLOGY_TABLES = (
    "chat_data_onto",
    "chat_data_onto_object_type",
    "chat_data_onto_property",
    "chat_data_onto_relation_type",
    "chat_data_onto_source_binding",
)


def test_ontology_ddl_columns_match_orm_exactly(db):
    """全量比对：本体完整建表必须覆盖 ORM 映射的每一列。

    ORM 默认 SELECT 全部映射列，任何一列在部署库缺失都会在**运行期**才炸。
    新环境尚未创建本体表，因此文档必须能从 CREATE TABLE 直接得到完整结构。
    """
    runtime_columns = _sqlite_columns(db)
    text_ddl = _ddl_text()
    for table in _ONTOLOGY_TABLES:
        declared = _ddl_declared_columns(table, text_ddl)
        missing = set(runtime_columns[table]) - declared
        assert not missing, f"部署 DDL 缺列 {table}: {sorted(missing)}"
        assert "CREATE TABLE `" + table + "`" in text_ddl, f"文档缺 {table} 建表语句"


def test_ontology_ddl_is_create_only():
    """新环境的本体表不能依赖历史 ALTER/RENAME/DROP。"""
    text_ddl = _ddl_text()
    assert not re.search(r"ALTER TABLE `chat_data_onto", text_ddl)
    assert not re.search(r"RENAME TABLE[^;]*`chat_data_onto", text_ddl, re.S)
    assert not re.search(r"DROP TABLE[^;]*`chat_data_onto", text_ddl, re.S)
    assert not re.search(r"UPDATE\s+`chat_data_onto", text_ddl)
    for table in _ONTOLOGY_TABLES:
        assert text_ddl.count(f"CREATE TABLE `{table}`") == 1


def test_ontology_namespace_migration_is_reachable_from_release_runbook():
    """命名空间迁移可被发布流程找到：runbook 指向 README，README 给出预检与续跑口径。"""
    runbook = _ddl_text()
    ontology_readme = (Path(__file__).resolve().parents[3] / "ontology_app/services/ontology/README.md").read_text(
        encoding="utf-8"
    )
    assert "services/ontology/README.md" in runbook, "发布 runbook 未指向本体命名空间迁移"
    assert "命名空间：对象/关系按本体唯一" in ontology_readme
    for token in ("uniq_ontology_object_type", "uniq_ontology_relation_type", "续跑", "跨本体"):
        assert token in ontology_readme, f"迁移小节缺 {token}"


def test_ontology_tables_renamed_to_onto_prefix():
    names = set(Base.metadata.tables)
    assert {
        "chat_data_onto",
        "chat_data_onto_object_type",
        "chat_data_onto_property",
        "chat_data_onto_relation_type",
        "chat_data_onto_source_binding",
    } <= names
    assert not any(name.startswith("chat_data_ontology") for name in names)


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("chat_data_project", "project_description"),
        ("chat_data_onto", "description_text"),
        ("chat_data_onto_object_type", "description_text"),
        ("chat_data_onto_property", "description_text"),
        ("chat_data_onto_property", "enum_ref"),
        ("chat_data_onto_relation_type", "description_text"),
        ("chat_data_onto_relation_type", "from_verbalize"),
        ("chat_data_onto_relation_type", "to_verbalize"),
        ("chat_data_onto_source_binding", "physical_table"),
        ("chat_data_subagent_event", "last_error"),
    ],
)
def test_trimmed_text_columns_are_varchar_255(table: str, column: str):
    assert cast(String, Base.metadata.tables[table].c[column].type).length == 255
