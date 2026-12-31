"""migrate_datasource_id 脚本的迁移规则测试。"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from utils.models import Base, ChatDataProject, ChatDataProjectPermission, UserThread

_SCRIPT_PATH = Path(__file__).resolve().parents[4] / "scripts" / "migrate_datasource_id.py"


def _load_script() -> Any:
    spec = spec_from_file_location("migrate_datasource_id_under_test", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _load_script()


def _bindings_json(group_ids: list[str]) -> str:
    return json.dumps({"datasource_group_id": json.dumps(group_ids)}, ensure_ascii=False)


def _project(
    *,
    project_id: str = "p1",
    owner_user_id: str = "owner",
    owner_user_name: str = "",
    groups: list[str] | None = None,
    delete_flag: int = 0,
) -> ChatDataProject:
    return ChatDataProject(
        project_id=project_id,
        project_name=f"项目-{project_id}",
        project_directory=f"project_{project_id}",
        owner_user_id=owner_user_id,
        owner_user_name=owner_user_name,
        bindings_json=_bindings_json(groups if groups is not None else ["ds_old"]),
        delete_flag=delete_flag,
    )


def _thread(
    thread_id: str,
    *,
    user_id: str = "owner",
    agent_id: str = "chat_data",
    datasource_id: str = "ds_old",
    delete_flag: int = 0,
    update_time: datetime | None = None,
) -> UserThread:
    now = datetime(2026, 1, 1, 0, 0, 0)
    return UserThread(
        user_id=user_id,
        thread_id=thread_id,
        agent_id=agent_id,
        datasource_id=datasource_id,
        delete_flag=delete_flag,
        create_time=now,
        update_time=update_time or now,
    )


@pytest.fixture()
def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)

    async def create_tables() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(create_tables())
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    asyncio.run(engine.dispose())


@pytest.mark.asyncio
async def test_dry_run_reports_counts_without_updating(session_factory):
    async with session_factory() as session:
        session.add(_project())
        session.add_all(
            [
                _thread("owner-live"),
                _thread("other-live", user_id="other"),
                _thread("owner-deleted", delete_flag=1),
                _thread("other-agent", agent_id="other_agent"),
                _thread("new-ds", datasource_id="ds_new"),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        result = await script.migrate_datasource_id(
            session,
            new_project_id="p1",
            old_datasource_id="ds_old",
            apply=False,
        )
        assert result.total_rows == 3
        assert result.eligible_rows == 1
        assert result.updated_rows == 0
        assert result.member_count == 0
        assert result.owner_has_permission is False

    async with session_factory() as session:
        rows = (await session.execute(select(UserThread))).scalars().all()
        assert {row.thread_id: row.datasource_id for row in rows}["owner-live"] == "ds_old"


@pytest.mark.asyncio
async def test_apply_updates_only_owner_live_chat_data(session_factory):
    old_update_time = datetime(2024, 5, 6, 7, 8, 9)
    async with session_factory() as session:
        session.add(_project())
        session.add_all(
            [
                _thread("owner-live", update_time=old_update_time),
                _thread("other-live", user_id="other"),
                _thread("owner-deleted", delete_flag=1),
                _thread("other-agent", agent_id="other_agent"),
                _thread("new-ds", datasource_id="ds_new"),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        result = await script.migrate_datasource_id(
            session,
            new_project_id="p1",
            old_datasource_id="ds_old",
            apply=True,
        )
        await session.commit()
        assert result.updated_rows == 1

    async with session_factory() as session:
        rows = (await session.execute(select(UserThread))).scalars().all()
        by_thread = {row.thread_id: row for row in rows}
        assert by_thread["owner-live"].datasource_id == "p1"
        assert by_thread["owner-live"].update_time == old_update_time
        assert by_thread["other-live"].datasource_id == "ds_old"
        assert by_thread["owner-deleted"].datasource_id == "ds_old"
        assert by_thread["other-agent"].datasource_id == "ds_old"
        assert by_thread["new-ds"].datasource_id == "ds_new"


@pytest.mark.asyncio
async def test_include_flags_widen_scope(session_factory):
    async with session_factory() as session:
        session.add(_project())
        session.add_all(
            [
                _thread("owner-live"),
                _thread("other-live", user_id="other"),
                _thread("owner-deleted", delete_flag=1),
                _thread("other-agent", agent_id="other_agent"),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        result = await script.migrate_datasource_id(
            session,
            new_project_id="p1",
            old_datasource_id="ds_old",
            apply=True,
            include_deleted=True,
            include_non_owner=True,
        )
        await session.commit()
        assert result.eligible_rows == 3
        assert result.updated_rows == 3

    async with session_factory() as session:
        rows = (await session.execute(select(UserThread))).scalars().all()
        by_thread = {row.thread_id: row for row in rows}
        assert by_thread["owner-live"].datasource_id == "p1"
        assert by_thread["other-live"].datasource_id == "p1"
        assert by_thread["owner-deleted"].datasource_id == "p1"
        assert by_thread["other-agent"].datasource_id == "ds_old"


@pytest.mark.asyncio
async def test_agent_id_scopes_update_and_multiple_bindings_are_parsed(session_factory):
    async with session_factory() as session:
        session.add(_project(groups=["ds_old", "ds_other"]))
        session.add_all(
            [
                _thread("chat-data-thread"),
                _thread("other-agent-thread", agent_id="other_agent"),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        result = await script.migrate_datasource_id(
            session,
            new_project_id="p1",
            old_datasource_id="ds_old",
            agent_id="other_agent",
            apply=True,
        )
        await session.commit()
        assert result.bound_groups == ("ds_old", "ds_other")
        assert result.updated_rows == 1

    async with session_factory() as session:
        rows = (await session.execute(select(UserThread))).scalars().all()
        by_thread = {row.thread_id: row for row in rows}
        assert by_thread["chat-data-thread"].datasource_id == "ds_old"
        assert by_thread["other-agent-thread"].datasource_id == "p1"


@pytest.mark.asyncio
async def test_reports_owner_membership(session_factory):
    async with session_factory() as session:
        session.add(_project(owner_user_name="owner-user"))
        session.add(ChatDataProjectPermission(project_id="p1", user_name="owner-user", delete_flag=0))
        session.add(_thread("owner-live"))
        await session.commit()

    async with session_factory() as session:
        result = await script.migrate_datasource_id(
            session,
            new_project_id="p1",
            old_datasource_id="ds_old",
        )
        assert result.owner_user_name == "owner-user"
        assert result.member_count == 1
        assert result.owner_has_permission is True


@pytest.mark.asyncio
async def test_rejects_unbound_datasource_group_unless_force(session_factory):
    async with session_factory() as session:
        session.add(_project(groups=["ds_other"]))
        session.add(_thread("owner-live"))
        await session.commit()

        with pytest.raises(script.MigrationError, match="未绑定到项目"):
            await script.migrate_datasource_id(
                session,
                new_project_id="p1",
                old_datasource_id="ds_old",
            )

        result = await script.migrate_datasource_id(
            session,
            new_project_id="p1",
            old_datasource_id="ds_old",
            apply=True,
            force=True,
        )
        await session.commit()
        assert result.bound_groups == ("ds_other",)
        assert result.updated_rows == 1


@pytest.mark.asyncio
async def test_rejects_missing_or_deleted_project(session_factory):
    async with session_factory() as session:
        with pytest.raises(script.MigrationError, match="未找到未删除项目"):
            await script.migrate_datasource_id(
                session,
                new_project_id="missing",
                old_datasource_id="ds_old",
            )

        session.add(_project(project_id="deleted", delete_flag=1))
        await session.commit()
        with pytest.raises(script.MigrationError, match="未找到未删除项目"):
            await script.migrate_datasource_id(
                session,
                new_project_id="deleted",
                old_datasource_id="ds_old",
            )


@pytest.mark.asyncio
async def test_owner_scope_requires_project_owner(session_factory):
    async with session_factory() as session:
        session.add(_project(owner_user_id=""))
        session.add(_thread("owner-live"))
        await session.commit()

        with pytest.raises(script.MigrationError, match="缺少 owner_user_id"):
            await script.migrate_datasource_id(
                session,
                new_project_id="p1",
                old_datasource_id="ds_old",
            )

        result = await script.migrate_datasource_id(
            session,
            new_project_id="p1",
            old_datasource_id="ds_old",
            apply=True,
            include_non_owner=True,
        )
        await session.commit()
        assert result.updated_rows == 1
