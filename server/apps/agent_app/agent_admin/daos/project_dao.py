"""通用智能体项目与成员的数据访问层。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy import update as sa_update

from utils.database import get_session as default_get_session
from utils.models import ChatDataProject, ChatDataProjectPermission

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
        bindings_json: str = "{}",
    ) -> ChatDataProject:
        """原子创建项目；负责人只是元信息，不自动授予成员权限。"""
        async with self._session_context() as session:
            project = ChatDataProject(
                project_id=project_id,
                project_name=project_name,
                project_directory=project_directory,
                project_description=description,
                owner_user_id=owner_user_id,
                owner_user_name=owner_user_name,
                plugin_names_json=plugin_names_json,
                bindings_json=bindings_json,
                delete_flag=0,
                create_time=now,
                update_time=now,
                create_by=owner_user_id,
                create_by_name=owner_user_name,
                update_by=owner_user_id,
                update_by_name=owner_user_name,
            )
            session.add(project)
            await session.flush()
            return project

    async def list_all_for_user(
        self,
        user_name: str,
    ) -> list[tuple[ChatDataProject, ChatDataProjectPermission | None]]:
        """返回后台可见的全部项目，并附带当前用户的授权记录（未授权为 None）。"""
        if not str(user_name or "").strip():
            return await self._list_projects_without_permission()
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProject, ChatDataProjectPermission)
                .outerjoin(
                    ChatDataProjectPermission,
                    and_(
                        ChatDataProjectPermission.project_id == ChatDataProject.project_id,
                        ChatDataProjectPermission.user_name == user_name,
                        ChatDataProjectPermission.delete_flag == 0,
                    ),
                )
                .where(ChatDataProject.delete_flag == 0)
                .order_by(ChatDataProject.update_time.desc(), ChatDataProject.id.desc())
            )
            return [(project, permission) for project, permission in result.all()]

    async def _list_projects_without_permission(
        self,
    ) -> list[tuple[ChatDataProject, ChatDataProjectPermission | None]]:
        """用户名缺失时只返回项目本身，不匹配任何授权关系。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProject)
                .where(ChatDataProject.delete_flag == 0)
                .order_by(ChatDataProject.update_time.desc(), ChatDataProject.id.desc())
            )
            return [(project, None) for project in result.scalars().all()]

    async def list_for_permission(
        self,
        user_name: str,
    ) -> list[tuple[ChatDataProject, ChatDataProjectPermission]]:
        """内连接授权表，只返回当前用户已获授权的项目。"""
        if not str(user_name or "").strip():
            return []
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProject, ChatDataProjectPermission)
                .join(
                    ChatDataProjectPermission,
                    and_(
                        ChatDataProjectPermission.project_id == ChatDataProject.project_id,
                        ChatDataProjectPermission.delete_flag == 0,
                    ),
                )
                .where(
                    ChatDataProject.delete_flag == 0,
                    ChatDataProjectPermission.user_name == user_name,
                )
                .order_by(ChatDataProject.update_time.desc(), ChatDataProject.id.desc())
            )
            return [(project, permission) for project, permission in result.all()]

    async def get_project(
        self, project_id: str, *, for_update: bool = False, include_deleted: bool = False
    ) -> ChatDataProject | None:
        """按 ID 读取项目；``include_deleted`` 用于识别已软删项目的残留绑定。"""
        async with self._session_context() as session:
            conditions = [ChatDataProject.project_id == project_id]
            if not include_deleted:
                conditions.append(ChatDataProject.delete_flag == 0)
            query = select(ChatDataProject).where(*conditions)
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

    async def list_active_binding_rows(self) -> list[tuple[str, str, str]]:
        """未删除项目的 ``(project_id, project_name, bindings_json)``。

        来源独占校验按绑定键解析比对：绑定存的是 JSON 文本，无法走列等值查询，
        由服务层解析后判断占用。项目数量有上限，全表扫可接受。
        """
        async with self._session_context() as session:
            result = await session.execute(
                select(
                    ChatDataProject.project_id,
                    ChatDataProject.project_name,
                    ChatDataProject.bindings_json,
                ).where(ChatDataProject.delete_flag == 0)
            )
            return [(row[0], row[1], row[2]) for row in result.all()]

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
        bindings_json: str | None = None,
    ) -> ChatDataProject | None:
        """更新项目基本信息和当前执行配置。

        ``bindings_json`` 为空表示不改动绑定：来源键创建后不可换，但同一键内的
        来源值允许增删，由服务层校验后传入新值。
        """
        values: dict[str, Any] = {
            "project_name": project_name,
            "project_description": description,
            "plugin_names_json": plugin_names_json,
            "update_time": now,
            "update_by": operator_id,
            "update_by_name": operator_name,
        }
        if bindings_json is not None:
            values["bindings_json"] = bindings_json
        async with self._session_context() as session:
            await session.execute(
                sa_update(ChatDataProject)
                .where(
                    ChatDataProject.project_id == project_id,
                    ChatDataProject.delete_flag == 0,
                )
                .values(**values)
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

    async def get_permission(self, project_id: str, user_name: str) -> ChatDataProjectPermission | None:
        # 空用户名必须视为非成员，避免匹配到历史空用户名行造成越权。
        if not str(user_name or "").strip():
            return None
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProjectPermission).where(
                    ChatDataProjectPermission.project_id == project_id,
                    ChatDataProjectPermission.user_name == user_name,
                    ChatDataProjectPermission.delete_flag == 0,
                )
            )
            return result.scalar_one_or_none()

    async def list_permissions(self, project_id: str) -> list[ChatDataProjectPermission]:
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProjectPermission)
                .where(
                    ChatDataProjectPermission.project_id == project_id,
                    ChatDataProjectPermission.delete_flag == 0,
                )
                .order_by(ChatDataProjectPermission.id.asc())
            )
            return list(result.scalars().all())

    async def replace_permissions(
        self,
        *,
        project_id: str,
        permissions: Sequence[dict[str, str]],
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> None:
        """整体替换授权；已有行复活，未提交行软删，负责人没有保留特权。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataProjectPermission).where(ChatDataProjectPermission.project_id == project_id)
            )
            # 唯一键依赖 MySQL 默认大小写不敏感 collation，这里同样按 casefold
            # 归一，避免仅大小写不同的用户名被当成两行写入后撞唯一键。
            existing = {row.user_name.casefold(): row for row in result.scalars().all()}
            desired: dict[str, dict[str, str]] = {}
            for item in permissions:
                user_name = str(item.get("user_name") or "").strip()
                if user_name:
                    desired.setdefault(
                        user_name.casefold(),
                        {
                            "user_name": user_name,
                            "remark_text": str(item.get("remark_text") or "").strip(),
                        },
                    )
            for key, row in existing.items():
                if key not in desired:
                    row.delete_flag = 1
                    row.update_time = now
                    row.update_by = operator_id
                    row.update_by_name = operator_name
            for key, item in desired.items():
                user_name = item["user_name"]
                row = existing.get(key)
                if row is None:
                    session.add(
                        ChatDataProjectPermission(
                            project_id=project_id,
                            user_name=user_name,
                            remark_text=item["remark_text"],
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
                row.remark_text = item["remark_text"]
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
                sa_update(ChatDataProjectPermission)
                .where(
                    ChatDataProjectPermission.project_id == project_id,
                    ChatDataProjectPermission.delete_flag == 0,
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
