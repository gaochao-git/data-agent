"""通用智能体项目与成员的数据访问层。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime

from sqlalchemy import and_, select
from sqlalchemy import update as sa_update

from utils.database import get_session as default_get_session
from utils.models import ChatDataProject, ChatDataProjectMember

# 与 chat_data_project.project_name / project_directory 的 varchar(128) 对齐
_PROJECT_NAME_MAX_LENGTH = 128


def _project_tombstone_name(value: str, row_id: int, now: datetime) -> str:
    """软删墓碑名：``原名__d<id>_<日期>``，释放原名称且不与其它墓碑冲突。

    同 semantic_config / model_registry 的软删模式：唯一索引包含 ``delete_flag``，
    软删行改写成墓碑名后不再占用业务名称，重建同名项目不会撞唯一键。
    """
    suffix = f"__d{row_id}_{now.strftime('%Y%m%d')}"
    return f"{str(value)[: _PROJECT_NAME_MAX_LENGTH - len(suffix)]}{suffix}"


class ProjectDao:
    """封装项目配置、稳定身份与成员关系持久化。"""

    def __init__(self, session_context: Callable | None = None) -> None:
        self._session_context = session_context or default_get_session

    async def create_project(
        self,
        *,
        project_id: str,
        project_name: str,
        project_directory: str,
        description: str,
        owner_user_id: str,
        owner_user_name: str,
        plugin_names_json: str,
        now: datetime,
    ) -> tuple[ChatDataProject, ChatDataProjectMember]:
        """原子创建项目与 owner 成员。"""
        async with self._session_context() as session:
            project = ChatDataProject(
                project_id=project_id,
                project_name=project_name,
                project_directory=project_directory,
                project_description=description,
                owner_user_id=owner_user_id,
                owner_user_name=owner_user_name,
                plugin_names_json=plugin_names_json,
                delete_flag=0,
                create_time=now,
                update_time=now,
                create_by=owner_user_id,
                create_by_name=owner_user_name,
                update_by=owner_user_id,
                update_by_name=owner_user_name,
            )
            owner = ChatDataProjectMember(
                project_id=project_id,
                user_id=owner_user_id,
                user_name=owner_user_name,
                delete_flag=0,
                create_time=now,
                update_time=now,
                create_by=owner_user_id,
                create_by_name=owner_user_name,
                update_by=owner_user_id,
                update_by_name=owner_user_name,
            )
            session.add_all([project, owner])
            await session.flush()
            return project, owner

    async def list_all_for_user(
        self,
        user_id: str,
    ) -> list[tuple[ChatDataProject, ChatDataProjectMember | None]]:
        """返回后台可见的全部项目，并附带当前用户的成员记录（非成员为 None）。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProject, ChatDataProjectMember)
                .outerjoin(
                    ChatDataProjectMember,
                    and_(
                        ChatDataProjectMember.project_id == ChatDataProject.project_id,
                        ChatDataProjectMember.user_id == user_id,
                        ChatDataProjectMember.delete_flag == 0,
                    ),
                )
                .where(ChatDataProject.delete_flag == 0)
                .order_by(ChatDataProject.update_time.desc(), ChatDataProject.id.desc())
            )
            return [(project, member) for project, member in result.all()]

    async def list_for_member(
        self,
        user_id: str,
    ) -> list[tuple[ChatDataProject, ChatDataProjectMember]]:
        """内连接成员表，只返回当前用户作为成员参与的项目。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProject, ChatDataProjectMember)
                .join(
                    ChatDataProjectMember,
                    and_(
                        ChatDataProjectMember.project_id == ChatDataProject.project_id,
                        ChatDataProjectMember.delete_flag == 0,
                    ),
                )
                .where(
                    ChatDataProject.delete_flag == 0,
                    ChatDataProjectMember.user_id == user_id,
                )
                .order_by(ChatDataProject.update_time.desc(), ChatDataProject.id.desc())
            )
            return [(project, member) for project, member in result.all()]

    async def get_project(self, project_id: str, *, for_update: bool = False) -> ChatDataProject | None:
        async with self._session_context() as session:
            query = select(ChatDataProject).where(
                ChatDataProject.project_id == project_id,
                ChatDataProject.delete_flag == 0,
            )
            if for_update:
                query = query.with_for_update()
            result = await session.execute(query)
            return result.scalar_one_or_none()

    async def get_active_by_name(
        self,
        project_name: str,
        *,
        exclude_project_id: str = "",
    ) -> ChatDataProject | None:
        """按项目名查未删除项目，用于名称唯一校验。"""
        async with self._session_context() as session:
            query = select(ChatDataProject).where(
                ChatDataProject.project_name == project_name,
                ChatDataProject.delete_flag == 0,
            )
            if exclude_project_id:
                query = query.where(ChatDataProject.project_id != exclude_project_id)
            result = await session.execute(query.limit(1))
            return result.scalar_one_or_none()

    async def get_active_by_directory(
        self,
        project_directory: str,
        *,
        exclude_project_id: str = "",
    ) -> ChatDataProject | None:
        """按物理目录名查未删除项目，用于目录唯一校验。"""
        async with self._session_context() as session:
            query = select(ChatDataProject).where(
                ChatDataProject.delete_flag == 0,
                ChatDataProject.project_directory == project_directory,
            )
            if exclude_project_id:
                query = query.where(ChatDataProject.project_id != exclude_project_id)
            result = await session.execute(query.limit(1))
            return result.scalar_one_or_none()

    async def update_project(
        self,
        *,
        project_id: str,
        project_name: str,
        description: str,
        plugin_names_json: str,
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> ChatDataProject | None:
        """更新项目基本信息和当前执行配置。"""
        async with self._session_context() as session:
            await session.execute(
                sa_update(ChatDataProject)
                .where(
                    ChatDataProject.project_id == project_id,
                    ChatDataProject.delete_flag == 0,
                )
                .values(
                    project_name=project_name,
                    project_description=description,
                    plugin_names_json=plugin_names_json,
                    update_time=now,
                    update_by=operator_id,
                    update_by_name=operator_name,
                )
            )
            project_result = await session.execute(
                select(ChatDataProject).where(
                    ChatDataProject.project_id == project_id,
                    ChatDataProject.delete_flag == 0,
                )
            )
            return project_result.scalar_one_or_none()

    async def update_project_directory(
        self,
        *,
        project_id: str,
        project_directory: str,
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> None:
        """项目首次导入目录时，把物理目录/挂载名定为上传的一级目录。"""
        async with self._session_context() as session:
            await session.execute(
                sa_update(ChatDataProject)
                .where(
                    ChatDataProject.project_id == project_id,
                    ChatDataProject.delete_flag == 0,
                )
                .values(
                    project_directory=project_directory,
                    update_time=now,
                    update_by=operator_id,
                    update_by_name=operator_name,
                )
            )

    async def get_member(self, project_id: str, user_id: str) -> ChatDataProjectMember | None:
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProjectMember).where(
                    ChatDataProjectMember.project_id == project_id,
                    ChatDataProjectMember.user_id == user_id,
                    ChatDataProjectMember.delete_flag == 0,
                )
            )
            return result.scalar_one_or_none()

    async def list_members(self, project_id: str) -> list[ChatDataProjectMember]:
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProjectMember)
                .where(
                    ChatDataProjectMember.project_id == project_id,
                    ChatDataProjectMember.delete_flag == 0,
                )
                .order_by(ChatDataProjectMember.id.asc())
            )
            return list(result.scalars().all())

    async def replace_members(
        self,
        *,
        project_id: str,
        owner: ChatDataProjectMember,
        members: Sequence[dict[str, str]],
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> None:
        """整体替换成员；owner 行始终保留，已有行复活并更新用户名，未提交行软删。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProjectMember).where(ChatDataProjectMember.project_id == project_id)
            )
            existing = {row.user_id: row for row in result.scalars().all()}
            desired = {
                item["user_id"]: item for item in members if item.get("user_id") and item["user_id"] != owner.user_id
            }
            desired[owner.user_id] = {
                "user_id": owner.user_id,
                "user_name": owner.user_name,
            }
            for user_id, row in existing.items():
                if user_id not in desired:
                    row.delete_flag = 1
                    row.update_time = now
                    row.update_by = operator_id
                    row.update_by_name = operator_name
            for user_id, item in desired.items():
                user_name = item.get("user_name") or ""
                row = existing.get(user_id)
                if row is None:
                    session.add(
                        ChatDataProjectMember(
                            project_id=project_id,
                            user_id=user_id,
                            user_name=user_name,
                            delete_flag=0,
                            create_time=now,
                            update_time=now,
                            create_by=operator_id,
                            create_by_name=operator_name,
                            update_by=operator_id,
                            update_by_name=operator_name,
                        )
                    )
                    continue
                row.user_name = user_name
                row.delete_flag = 0
                row.update_time = now
                row.update_by = operator_id
                row.update_by_name = operator_name
            await session.flush()

    async def delete_project(
        self,
        *,
        project_id: str,
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> None:
        """软删除项目和全部成员关系；项目行改写墓碑名，释放项目名与目录名占用。"""
        async with self._session_context() as session:
            row = (
                await session.execute(
                    select(ChatDataProject)
                    .where(
                        ChatDataProject.project_id == project_id,
                        ChatDataProject.delete_flag == 0,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is not None:
                row.project_name = _project_tombstone_name(row.project_name, int(row.id), now)
                row.project_directory = _project_tombstone_name(row.project_directory, int(row.id), now)
                row.delete_flag = 1
                row.update_time = now
                row.update_by = operator_id
                row.update_by_name = operator_name
            await session.execute(
                sa_update(ChatDataProjectMember)
                .where(
                    ChatDataProjectMember.project_id == project_id,
                    ChatDataProjectMember.delete_flag == 0,
                )
                .values(
                    delete_flag=1,
                    update_time=now,
                    update_by=operator_id,
                    update_by_name=operator_name,
                )
            )
            await session.flush()


__all__ = ["ProjectDao"]
