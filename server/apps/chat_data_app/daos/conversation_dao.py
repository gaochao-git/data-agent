"""对话历史数据访问层。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, and_, func, or_, select
from sqlalchemy import update as sa_update

from utils.database import get_session as default_get_session
from utils.models import ChatDataAgentInbox, UserThread


class ConversationDao:
    """封装 user_threads 表读写。"""

    def __init__(self, session_context: Callable | None = None) -> None:
        self._session_context = session_context or default_get_session

    @staticmethod
    def _thread_conditions(conversation_id: str, user_id: str | None = None) -> list[Any]:
        conditions = [UserThread.thread_id == conversation_id, UserThread.delete_flag == 0]
        if user_id:
            conditions.append(UserThread.user_id == user_id)
        return conditions

    async def get_thread(self, conversation_id: str, user_id: str | None = None) -> UserThread | None:
        async with self._session_context() as session:
            result = await session.execute(select(UserThread).where(*self._thread_conditions(conversation_id, user_id)))
            return result.scalar_one_or_none()

    async def get_thread_by_id_any_status(self, conversation_id: str) -> UserThread | None:
        async with self._session_context() as session:
            result = await session.execute(select(UserThread).where(UserThread.thread_id == conversation_id))
            return result.scalar_one_or_none()

    async def create_thread(
        self,
        *,
        user_id: str,
        thread_id: str,
        agent_id: str,
        title: str | None = None,
        datasource_id: str = "",
        project_id: str = "",
        now: datetime,
    ) -> UserThread:
        async with self._session_context() as session:
            # 项目制通用智能体暂复用 datasource_id 列保存 project_id，避免上线前改表。
            binding_id = str(project_id or datasource_id or "").strip()
            thread = UserThread(
                user_id=user_id,
                thread_id=thread_id,
                thread_title=title or "未命名会话",
                agent_id=agent_id,
                datasource_id=binding_id,
                delete_flag=0,
                create_time=now,
                update_time=now,
                create_by=user_id,
            )
            session.add(thread)
            await session.flush()
            return thread

    async def list_threads(
        self,
        *,
        agent_id: str,
        user_id: str | None,
        limit: int,
        offset: int,
    ) -> list[UserThread]:
        async with self._session_context() as session:
            query = select(UserThread).where(UserThread.agent_id == agent_id, UserThread.delete_flag == 0)
            if user_id:
                query = query.where(UserThread.user_id == user_id)
            query = (
                query.order_by(UserThread.is_favorited.desc(), UserThread.update_time.desc(), UserThread.id.desc())
                .offset(max(offset, 0))
                .limit(limit)
            )
            result = await session.execute(query)
            return list(result.scalars().all())

    async def list_threads_by_agent_ids(
        self,
        *,
        agent_ids: list[str],
        user_id: str | None,
        limit: int,
        offset: int,
    ) -> list[UserThread]:
        async with self._session_context() as session:
            query = select(UserThread).where(UserThread.agent_id.in_(agent_ids), UserThread.delete_flag == 0)
            if user_id:
                query = query.where(UserThread.user_id == user_id)
            query = (
                query.order_by(UserThread.is_favorited.desc(), UserThread.update_time.desc(), UserThread.id.desc())
                .offset(max(offset, 0))
                .limit(limit)
            )
            result = await session.execute(query)
            return list(result.scalars().all())

    async def list_active_run_statuses(
        self,
        conversation_ids: list[str],
        user_id: str | None,
    ) -> dict[str, str]:
        """批量读取会话的有效运行状态，避免历史列表产生 N+1 查询。"""
        if not conversation_ids:
            return {}
        now = datetime.now()
        conditions = [
            ChatDataAgentInbox.conversation_id.in_(conversation_ids),
            ChatDataAgentInbox.record_type == "run",
            ChatDataAgentInbox.delete_flag == 0,
            or_(
                ChatDataAgentInbox.record_status.in_(("pending", "waiting_user")),
                and_(
                    ChatDataAgentInbox.record_status.in_(("active", "cancelling")),
                    ChatDataAgentInbox.lease_expire_time > now,
                ),
            ),
        ]
        if user_id:
            conditions.append(ChatDataAgentInbox.user_id == user_id)
        async with self._session_context() as session:
            result = await session.execute(
                select(ChatDataAgentInbox.conversation_id, ChatDataAgentInbox.record_status).where(*conditions)
            )
            statuses: dict[str, str] = {}
            priority = {"cancelling": 4, "waiting_user": 3, "active": 2, "pending": 1}
            for conversation_id, status in result.all():
                current = statuses.get(conversation_id)
                if current is None or priority.get(status, 0) > priority.get(current, 0):
                    statuses[conversation_id] = status
            return statuses

    async def list_latest_finished_run_times(
        self,
        conversation_ids: list[str],
        user_id: str | None,
    ) -> dict[str, datetime]:
        """批量读取会话最近一次成功完成的 Run 时间。"""
        if not conversation_ids:
            return {}
        conditions = [
            ChatDataAgentInbox.conversation_id.in_(conversation_ids),
            ChatDataAgentInbox.record_type == "run",
            ChatDataAgentInbox.record_status == "finished",
            ChatDataAgentInbox.delete_flag == 0,
        ]
        if user_id:
            conditions.append(ChatDataAgentInbox.user_id == user_id)
        async with self._session_context() as session:
            result = await session.execute(
                select(
                    ChatDataAgentInbox.conversation_id,
                    func.max(ChatDataAgentInbox.update_time),
                )
                .where(*conditions)
                .group_by(ChatDataAgentInbox.conversation_id)
            )
            return {
                conversation_id: finished_at
                for conversation_id, finished_at in result.all()
                if conversation_id and finished_at is not None
            }

    @staticmethod
    def _list_conditions(agent_id: str, user_id: str | None) -> list[Any]:
        conditions = [UserThread.agent_id == agent_id, UserThread.delete_flag == 0]
        if user_id:
            conditions.append(UserThread.user_id == user_id)
        return conditions

    async def list_thread_group_first_pages(
        self,
        *,
        agent_id: str,
        user_id: str | None,
        limit_per_group: int,
    ) -> list[UserThread]:
        """返回每个历史会话分组的首屏，每组多取一条用于判断 has_more。

        MySQL 5.7 不支持窗口函数（row_number() OVER），改为先查出分组清单，
        再逐组复用 list_threads_in_group 取前 N 条，最后在应用层按
        is_favorited DESC, update_time DESC, id DESC 归并，排序结果与原
        窗口函数版本一致。
        """
        datasource_group = func.trim(func.coalesce(UserThread.datasource_id, "")).label("datasource_group")
        async with self._session_context() as session:
            result = await session.execute(
                select(datasource_group).distinct().where(*self._list_conditions(agent_id, user_id))
            )
            datasource_ids = {value for value in result.scalars().all() if value is not None}

        groups: list[tuple[str, str | None]] = [("pinned", None)]
        if "" in datasource_ids:
            groups.append(("unclassified", None))
        groups.extend(("datasource", datasource_id) for datasource_id in sorted(datasource_ids) if datasource_id)

        rows: list[UserThread] = []
        for group_type, datasource_id in groups:
            rows.extend(
                await self.list_threads_in_group(
                    agent_id=agent_id,
                    user_id=user_id,
                    group_type=group_type,
                    datasource_id=datasource_id,
                    limit=limit_per_group,
                )
            )
        # 先按组内排序键（update_time/id 倒序）全局归并，再稳定排序把置顶提到最前，
        # 等价于原窗口函数版本的外层 ORDER BY is_favorited DESC, update_time DESC, id DESC。
        rows.sort(key=lambda thread: (thread.update_time, thread.id), reverse=True)
        rows.sort(key=lambda thread: thread.is_favorited or 0, reverse=True)
        return rows

    async def list_threads_in_group(
        self,
        *,
        agent_id: str,
        user_id: str | None,
        group_type: str,
        datasource_id: str | None,
        limit: int,
        cursor_update_time: datetime | None = None,
        cursor_id: int | None = None,
    ) -> list[UserThread]:
        """按稳定分组筛选会话；收藏会话只属于 pinned 分组。"""
        conditions = self._list_conditions(agent_id, user_id)
        normalized_datasource = func.trim(func.coalesce(UserThread.datasource_id, ""))
        if group_type == "pinned":
            conditions.append(UserThread.is_favorited == 1)
        else:
            conditions.append(func.coalesce(UserThread.is_favorited, 0) != 1)
            if group_type == "unclassified":
                conditions.append(normalized_datasource == "")
            else:
                conditions.append(normalized_datasource == datasource_id)
        if cursor_update_time is not None and cursor_id is not None:
            conditions.append(
                or_(
                    UserThread.update_time < cursor_update_time,
                    and_(UserThread.update_time == cursor_update_time, UserThread.id < cursor_id),
                )
            )
        async with self._session_context() as session:
            result = await session.execute(
                select(UserThread)
                .where(*conditions)
                .order_by(UserThread.update_time.desc(), UserThread.id.desc())
                .limit(limit)
            )
            return list(result.scalars().all())

    async def update_title(self, *, conversation_id: str, title: str, user_id: str | None) -> bool:
        async with self._session_context() as session:
            result = await session.execute(select(UserThread).where(*self._thread_conditions(conversation_id, user_id)))
            if not result.scalar_one_or_none():
                return False
            update_conditions = [UserThread.thread_id == conversation_id]
            if user_id:
                update_conditions.append(UserThread.user_id == user_id)
            await session.execute(
                sa_update(UserThread)
                .where(*update_conditions)
                .values(thread_title=title, update_time=datetime.now(), update_by=user_id or "")
            )
            return True

    async def update_title_if_placeholder(
        self,
        *,
        conversation_id: str,
        title: str,
        user_id: str | None,
        placeholders: tuple[str, ...],
    ) -> bool:
        """仅在标题仍为占位符时更新，避免迟到的自动标题覆盖用户改名。"""
        async with self._session_context() as session:
            update_conditions = [
                *self._thread_conditions(conversation_id, user_id),
                or_(UserThread.thread_title.is_(None), UserThread.thread_title.in_(placeholders)),
            ]
            result = await session.execute(
                sa_update(UserThread)
                .where(*update_conditions)
                .values(thread_title=title, update_time=datetime.now(), update_by=user_id or "")
            )
            return bool(cast(CursorResult[Any], result).rowcount)

    async def toggle_favorite(self, *, conversation_id: str, user_id: str | None) -> bool | None:
        async with self._session_context() as session:
            result = await session.execute(select(UserThread).where(*self._thread_conditions(conversation_id, user_id)))
            thread = result.scalar_one_or_none()
            if not thread:
                return None
            new_favorited = 0 if (thread.is_favorited if thread.is_favorited is not None else 0) else 1
            update_conditions = [UserThread.thread_id == conversation_id]
            if user_id:
                update_conditions.append(UserThread.user_id == user_id)
            await session.execute(sa_update(UserThread).where(*update_conditions).values(is_favorited=new_favorited))
            return bool(new_favorited)

    async def get_agent_id(self, *, conversation_id: str, user_id: str | None) -> str | None:
        async with self._session_context() as session:
            result = await session.execute(
                select(UserThread.agent_id).where(*self._thread_conditions(conversation_id, user_id))
            )
            return result.scalar_one_or_none()

    async def get_datasource_id(self, *, conversation_id: str, user_id: str) -> str | None:
        """读取会话绑定的数据源组。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(UserThread.datasource_id).where(*self._thread_conditions(conversation_id, user_id))
            )
            datasource_id = result.scalar_one_or_none()
            return str(datasource_id or "").strip() or None

    async def get_project_binding(self, *, conversation_id: str, user_id: str) -> str | None:
        """从临时复用列读取会话绑定的项目；项目为空时返回 None。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(UserThread.datasource_id).where(*self._thread_conditions(conversation_id, user_id))
            )
            project_id = str(result.scalar_one_or_none() or "").strip()
            if not project_id:
                return None
            return project_id

    async def list_unbound_threads(self, *, limit: int) -> list[UserThread]:
        """列出仍需从旧 checkpoint 回填数据源绑定的有效会话。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(UserThread)
                .where(
                    UserThread.datasource_id == "",
                    UserThread.delete_flag == 0,
                )
                .order_by(UserThread.id.asc())
                .limit(limit)
            )
            return list(result.scalars().all())

    async def backfill_datasource_binding(
        self,
        *,
        conversation_id: str,
        user_id: str,
        datasource_id: str,
    ) -> bool:
        """仅在绑定仍为空时回填，避免覆盖迁移期间产生的新绑定。"""
        async with self._session_context() as session:
            result = await session.execute(
                sa_update(UserThread)
                .where(
                    UserThread.thread_id == conversation_id,
                    UserThread.user_id == user_id,
                    UserThread.datasource_id == "",
                    UserThread.delete_flag == 0,
                )
                .values(
                    datasource_id=datasource_id,
                    update_time=datetime.now(),
                    update_by=user_id,
                )
            )
            return bool(cast(CursorResult[Any], result).rowcount)

    async def resolve_datasource_binding(
        self,
        *,
        conversation_id: str,
        user_id: str,
        requested_datasource_id: str,
    ) -> str | None:
        """在行锁内读取绑定，未绑定时写入请求值。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(UserThread).where(*self._thread_conditions(conversation_id, user_id)).with_for_update()
            )
            thread = result.scalar_one_or_none()
            if thread is None:
                return None
            bound_datasource_id = str(thread.datasource_id or "").strip()
            if not bound_datasource_id and requested_datasource_id:
                bound_datasource_id = requested_datasource_id
                await session.execute(
                    sa_update(UserThread)
                    .where(UserThread.id == thread.id)
                    .values(
                        datasource_id=bound_datasource_id,
                        update_time=datetime.now(),
                        update_by=user_id,
                    )
                )
            return bound_datasource_id or None

    async def get_user_agent_thread(
        self,
        *,
        conversation_id: str,
        user_id: str,
        agent_id: str,
    ) -> UserThread | None:
        """读取当前用户可访问的 ChatData 会话快照。"""
        async with self._session_context() as session:
            result = await session.execute(
                select(UserThread).where(
                    *self._thread_conditions(conversation_id, user_id),
                    UserThread.agent_id == agent_id,
                )
            )
            return result.scalar_one_or_none()

    async def exists_user_agent_thread(self, *, conversation_id: str, user_id: str, agent_id: str) -> bool:
        thread = await self.get_user_agent_thread(
            conversation_id=conversation_id,
            user_id=user_id,
            agent_id=agent_id,
        )
        return thread is not None
