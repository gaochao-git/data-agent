"""智能体评测数据访问层。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, select

from utils.models import ChatDataAgentEvalCaseSet, ChatDataAgentEvalRun


class EvaluationDao:
    """封装评测集与运行记录的数据库读写。"""

    async def list_case_sets(self, db: Any) -> list[ChatDataAgentEvalCaseSet]:
        result = await db.execute(
            select(ChatDataAgentEvalCaseSet)
            .filter_by(delete_flag=0)
            .order_by(ChatDataAgentEvalCaseSet.update_time.desc(), ChatDataAgentEvalCaseSet.id.desc())
        )
        return list(result.scalars().all())

    async def get_case_set(
        self,
        db: Any,
        case_set_id: str,
    ) -> ChatDataAgentEvalCaseSet | None:
        result = await db.execute(select(ChatDataAgentEvalCaseSet).filter_by(case_set_id=case_set_id, delete_flag=0))
        return result.scalar_one_or_none()

    async def save_case_set(
        self,
        db: Any,
        *,
        case_set_id: str,
        case_set_name: str,
        case_markdown: str,
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> ChatDataAgentEvalCaseSet:
        result = await db.execute(select(ChatDataAgentEvalCaseSet).filter_by(case_set_id=case_set_id))
        row = result.scalar_one_or_none()
        if row is None:
            row = ChatDataAgentEvalCaseSet(
                case_set_id=case_set_id,
                case_set_name=case_set_name,
                case_markdown=case_markdown,
                delete_flag=0,
                create_time=now,
                update_time=now,
                create_by=operator_id,
                create_by_name=operator_name,
                update_by=operator_id,
                update_by_name=operator_name,
            )
            db.add(row)
            return row
        row.case_set_name = case_set_name
        row.case_markdown = case_markdown
        row.delete_flag = 0
        row.update_time = now
        row.update_by = operator_id
        row.update_by_name = operator_name
        return row

    async def mark_case_set_deleted(
        self,
        db: Any,
        *,
        case_set_id: str,
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> bool:
        row = await self.get_case_set(db, case_set_id)
        if row is None:
            return False
        row.delete_flag = 1
        row.update_time = now
        row.update_by = operator_id
        row.update_by_name = operator_name
        return True

    async def create_run(self, db: Any, row: ChatDataAgentEvalRun) -> None:
        db.add(row)

    async def get_run(self, db: Any, run_id: str) -> ChatDataAgentEvalRun | None:
        result = await db.execute(select(ChatDataAgentEvalRun).filter_by(run_id=run_id, delete_flag=0))
        return result.scalar_one_or_none()

    async def list_runs(
        self,
        db: Any,
        *,
        conditions: Sequence[Any],
        page: int,
        page_size: int,
    ) -> tuple[list[ChatDataAgentEvalRun], int]:
        where_clause = and_(*conditions)
        total_result = await db.execute(select(func.count()).select_from(ChatDataAgentEvalRun).where(where_clause))
        result = await db.execute(
            select(ChatDataAgentEvalRun)
            .where(where_clause)
            .order_by(ChatDataAgentEvalRun.create_time.desc(), ChatDataAgentEvalRun.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars().all()), int(total_result.scalar_one() or 0)

    async def update_run(
        self,
        db: Any,
        *,
        run_id: str,
        values: dict[str, Any],
    ) -> bool:
        row = await self.get_run(db, run_id)
        if row is None:
            return False
        for key, value in values.items():
            setattr(row, key, value)
        return True

    async def mark_run_deleted(
        self,
        db: Any,
        *,
        run_id: str,
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> bool:
        row = await self.get_run(db, run_id)
        if row is None:
            return False
        row.delete_flag = 1
        row.update_time = now
        row.update_by = operator_id
        row.update_by_name = operator_name
        return True
