"""ChatData Agent 运行收件箱数据访问。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from utils.models import ChatDataAgentInbox, UserThread


class AgentInboxDao:
    """只负责事务内的运行记录和追加消息读写。"""

    async def now(self, session: AsyncSession) -> datetime:
        """租约统一使用数据库时钟，避免多进程 / 多机时钟漂移造成误判。

        非 MySQL（单测 SQLite）回退应用时钟：SQLite CURRENT_TIMESTAMP 为 UTC，
        与测试内 datetime.now() 基准不一致。
        """
        bind = session.get_bind()
        if bind is None or bind.dialect.name != "mysql":
            return datetime.now()
        value = (await session.execute(select(func.now()))).scalar()
        return value if isinstance(value, datetime) else datetime.now()

    async def lock_thread(self, session: AsyncSession, conversation_id: str, user_id: str) -> UserThread | None:
        result = await session.execute(
            select(UserThread)
            .where(
                UserThread.thread_id == conversation_id,
                UserThread.user_id == user_id,
                UserThread.delete_flag == 0,
            )
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def get_active_run(
        self,
        session: AsyncSession,
        conversation_id: str,
        user_id: str,
    ) -> ChatDataAgentInbox | None:
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.conversation_id == conversation_id,
                ChatDataAgentInbox.user_id == user_id,
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.record_status.in_(
                    ("pending", "active", "cancelling", "interrupting", "waiting_user")
                ),
                ChatDataAgentInbox.delete_flag == 0,
            )
            .order_by(ChatDataAgentInbox.id.desc())
            .limit(1)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def get_active_run_snapshot(
        self,
        session: AsyncSession,
        conversation_id: str,
        user_id: str,
    ) -> ChatDataAgentInbox | None:
        """读取活跃 Run，不加锁，供会话详情返回恢复信息。"""
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.conversation_id == conversation_id,
                ChatDataAgentInbox.user_id == user_id,
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.record_status.in_(
                    ("pending", "active", "cancelling", "interrupting", "waiting_user")
                ),
                ChatDataAgentInbox.delete_flag == 0,
            )
            .order_by(ChatDataAgentInbox.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_latest_run(
        self,
        session: AsyncSession,
        conversation_id: str,
        user_id: str,
    ) -> ChatDataAgentInbox | None:
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.conversation_id == conversation_id,
                ChatDataAgentInbox.user_id == user_id,
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.delete_flag == 0,
            )
            .order_by(ChatDataAgentInbox.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_runs(
        self,
        session: AsyncSession,
        conversation_id: str,
        user_id: str,
        limit: int = 10,
    ) -> list[ChatDataAgentInbox]:
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.conversation_id == conversation_id,
                ChatDataAgentInbox.user_id == user_id,
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.delete_flag == 0,
            )
            .order_by(ChatDataAgentInbox.id.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def claim_messages(
        self,
        session: AsyncSession,
        run_id: str,
        now: datetime,
        lease_expire_time: datetime,
        queue_type: str | None = None,
        limit: int | None = None,
    ) -> list[ChatDataAgentInbox]:
        conditions = [
            ChatDataAgentInbox.run_id == run_id,
            ChatDataAgentInbox.record_type == "message",
            ChatDataAgentInbox.delete_flag == 0,
            or_(
                ChatDataAgentInbox.record_status == "pending",
                (ChatDataAgentInbox.record_status == "claimed") & (ChatDataAgentInbox.lease_expire_time < now),
            ),
        ]
        if queue_type:
            conditions.append(ChatDataAgentInbox.queue_type == queue_type)
        statement = (
            select(ChatDataAgentInbox).where(*conditions).order_by(ChatDataAgentInbox.id.asc()).with_for_update()
        )
        if limit is not None:
            statement = statement.limit(limit)
        result = await session.execute(statement)
        messages = list(result.scalars().all())
        for message in messages:
            message.record_status = "claimed"
            message.claimed_time = now
            message.lease_expire_time = lease_expire_time
            message.update_time = now
        return messages

    async def get_message_by_id(
        self,
        session: AsyncSession,
        conversation_id: str,
        user_id: str,
        message_id: str,
    ) -> ChatDataAgentInbox | None:
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.conversation_id == conversation_id,
                ChatDataAgentInbox.user_id == user_id,
                ChatDataAgentInbox.message_id == message_id,
                ChatDataAgentInbox.record_type == "message",
                ChatDataAgentInbox.delete_flag == 0,
            )
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def list_run_messages(
        self,
        session: AsyncSession,
        run_id: str,
    ) -> list[ChatDataAgentInbox]:
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.run_id == run_id,
                ChatDataAgentInbox.record_type == "message",
            )
            .order_by(ChatDataAgentInbox.id.asc())
        )
        return list(result.scalars().all())

    async def get_claimed_messages(
        self,
        session: AsyncSession,
        run_id: str,
        message_ids: list[str],
    ) -> list[ChatDataAgentInbox]:
        result = await session.execute(
            select(ChatDataAgentInbox).where(
                ChatDataAgentInbox.run_id == run_id,
                ChatDataAgentInbox.message_id.in_(message_ids),
                ChatDataAgentInbox.record_type == "message",
                ChatDataAgentInbox.record_status == "claimed",
                ChatDataAgentInbox.delete_flag == 0,
            )
        )
        return list(result.scalars().all())

    async def requeue_messages(self, session: AsyncSession, run_id: str, now: datetime) -> None:
        """将终止运行尚未确认消费的消息恢复为待处理。"""
        await session.execute(
            update(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.run_id == run_id,
                ChatDataAgentInbox.record_type == "message",
                ChatDataAgentInbox.record_status == "claimed",
                ChatDataAgentInbox.delete_flag == 0,
            )
            .values(
                record_status="pending",
                lease_expire_time=None,
                update_time=now,
            )
        )

    async def cancel_messages_for_run(self, session: AsyncSession, run_id: str, now: datetime) -> None:
        """取消 pending Run 尚未消费的消息，避免过期 Run 的消息被后续 Run 接管。"""
        await session.execute(
            update(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.run_id == run_id,
                ChatDataAgentInbox.record_type == "message",
                ChatDataAgentInbox.record_status.in_(("pending", "claimed")),
                ChatDataAgentInbox.delete_flag == 0,
            )
            .values(
                record_status="cancelled",
                lease_expire_time=None,
                update_time=now,
            )
        )

    async def adopt_pending_messages(
        self,
        session: AsyncSession,
        conversation_id: str,
        user_id: str,
        run_id: str,
        now: datetime,
    ) -> None:
        """让新运行接管该会话此前运行遗留的待处理消息。

        单条 UPDATE：UPDATE 走当前读，能立即看到并发 requeue 刚提交的
        pending 行（REPEATABLE READ 快照读会漏掉，导致延迟接管）；
        归属校验由调用方已持有的 thread/run 行锁保证。
        """
        await session.execute(
            update(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.conversation_id == conversation_id,
                ChatDataAgentInbox.user_id == user_id,
                ChatDataAgentInbox.record_type == "message",
                ChatDataAgentInbox.record_status == "pending",
                ChatDataAgentInbox.delete_flag == 0,
            )
            .values(
                run_id=run_id,
                update_time=now,
            )
        )

    async def has_pending_messages(
        self,
        session: AsyncSession,
        conversation_id: str,
        user_id: str,
    ) -> bool:
        result = await session.execute(
            select(ChatDataAgentInbox.id)
            .where(
                ChatDataAgentInbox.conversation_id == conversation_id,
                ChatDataAgentInbox.user_id == user_id,
                ChatDataAgentInbox.record_type == "message",
                ChatDataAgentInbox.record_status == "pending",
                ChatDataAgentInbox.delete_flag == 0,
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def renew_run_lease(
        self,
        session: AsyncSession,
        run_id: str,
        owner_token: str | None,
        lease_expire_time: datetime,
        now: datetime,
    ) -> int:
        """按当前 owner 原子续租 Run，返回匹配到的行数。"""
        result = await session.execute(
            update(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.run_id == run_id,
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.record_status == "active",
                ChatDataAgentInbox.owner_token.is_not(None),
                ChatDataAgentInbox.owner_token == owner_token,
                ChatDataAgentInbox.delete_flag == 0,
            )
            .values(
                lease_expire_time=lease_expire_time,
                update_time=now,
            )
        )
        return int(cast(CursorResult[Any], result).rowcount or 0)

    async def get_run_by_id(
        self,
        session: AsyncSession,
        run_id: str,
    ) -> ChatDataAgentInbox | None:
        result = await session.execute(
            select(ChatDataAgentInbox).where(
                ChatDataAgentInbox.run_id == run_id,
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.delete_flag == 0,
            )
        )
        return result.scalar_one_or_none()

    async def list_runnable_runs(
        self,
        session: AsyncSession,
        now: datetime,
        limit: int = 20,
    ) -> list[ChatDataAgentInbox]:
        # 这里只返回 pending；过期 active/cancelling 由 list_expired_runs
        # 提供给后台回收器收口，不自动续跑。
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.record_status == "pending",
                ChatDataAgentInbox.delete_flag == 0,
            )
            .order_by(ChatDataAgentInbox.id.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_stale_pending_runs(
        self,
        session: AsyncSession,
        cutoff: datetime,
        limit: int = 20,
    ) -> list[ChatDataAgentInbox]:
        """扫描等待过久的 pending Run，供 Active 节点失败收口。"""
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.record_status == "pending",
                ChatDataAgentInbox.update_time < cutoff,
                ChatDataAgentInbox.delete_flag == 0,
            )
            .order_by(ChatDataAgentInbox.id.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_expired_runs(
        self,
        session: AsyncSession,
        now: datetime,
        limit: int = 20,
    ) -> list[ChatDataAgentInbox]:
        """无锁扫描租约已过期的执行 Run，供回收器逐个复查收口。"""
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.record_status.in_(("active", "cancelling", "interrupting")),
                ChatDataAgentInbox.lease_expire_time.is_not(None),
                ChatDataAgentInbox.lease_expire_time < now,
                ChatDataAgentInbox.delete_flag == 0,
            )
            .order_by(ChatDataAgentInbox.id.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_claimed_messages(
        self,
        session: AsyncSession,
        run_id: str,
    ) -> list[ChatDataAgentInbox]:
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.run_id == run_id,
                ChatDataAgentInbox.record_type == "message",
                ChatDataAgentInbox.record_status == "claimed",
                ChatDataAgentInbox.delete_flag == 0,
            )
            .order_by(ChatDataAgentInbox.id.asc())
        )
        return list(result.scalars().all())

    async def get_run_by_id_for_update(
        self,
        session: AsyncSession,
        run_id: str,
    ) -> ChatDataAgentInbox | None:
        result = await session.execute(
            select(ChatDataAgentInbox)
            .where(
                ChatDataAgentInbox.run_id == run_id,
                ChatDataAgentInbox.record_type == "run",
                ChatDataAgentInbox.delete_flag == 0,
            )
            # populate_existing：同事务内此前可能已普通读过该行（身份映射缓存了
            # 旧属性），锁定读必须强制刷新，否则锁内状态校验读到的是加锁前的
            # 过期值，多进程并发 prepare 会全部放行（REPEATABLE READ 下同样
            # 看不到他事务已提交的 status=active）。
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()


agent_inbox_dao = AgentInboxDao()
