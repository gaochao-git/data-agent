"""智能体评测集与人工测试记录业务服务。"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from utils.database import get_session as default_get_session
from utils.models import ChatDataAgentEvalCaseSet, ChatDataAgentEvalRun

from ..daos.evaluation_dao import EvaluationDao

_CASE_SET_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class EvaluationNotFoundError(ValueError):
    """评测集或测试记录不存在。"""


def format_datetime(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else None


class EvaluationService:
    """编排评测集 CRUD 与测试人员人工结果记录。"""

    def __init__(self, dao: EvaluationDao | None = None, session_context: Callable | None = None) -> None:
        self.dao = dao or EvaluationDao()
        self._session_context = session_context or default_get_session

    async def list_case_sets(self) -> list[dict[str, Any]]:
        async with self._session_context() as db:
            rows = await self.dao.list_case_sets(db)
        return [self._case_set_payload(row, include_markdown=False) for row in rows]

    async def get_case_set(self, case_set_id: str) -> dict[str, Any] | None:
        async with self._session_context() as db:
            row = await self.dao.get_case_set(db, case_set_id)
        return self._case_set_payload(row, include_markdown=True) if row else None

    async def save_case_set(
        self,
        *,
        case_set_id: str | None,
        case_set_name: str,
        case_markdown: str,
        user_id: str,
        username: str,
    ) -> dict[str, Any]:
        normalized_id = self._normalize_case_set_id(case_set_id)
        now = datetime.now()
        async with self._session_context() as db:
            row = await self.dao.save_case_set(
                db,
                case_set_id=normalized_id,
                case_set_name=case_set_name.strip(),
                case_markdown=case_markdown.strip(),
                operator_id=user_id,
                operator_name=username,
                now=now,
            )
            payload = self._case_set_payload(row, include_markdown=True)
        return payload

    async def delete_case_set(self, *, case_set_id: str, user_id: str, username: str) -> bool:
        async with self._session_context() as db:
            return await self.dao.mark_case_set_deleted(
                db,
                case_set_id=case_set_id,
                operator_id=user_id,
                operator_name=username,
                now=datetime.now(),
            )

    async def create_run(
        self,
        *,
        case_set_id: str,
        task_description: str,
        user_id: str,
        username: str,
    ) -> dict[str, Any]:
        case_set = await self.get_case_set(case_set_id)
        if case_set is None:
            raise EvaluationNotFoundError("评测集不存在")
        now = datetime.now()
        row = ChatDataAgentEvalRun(
            run_id=uuid.uuid4().hex,
            case_set_id=case_set_id,
            task_description=task_description.strip(),
            env_description="",
            task_status="not_started",
            task_result="",
            delete_flag=0,
            create_time=now,
            update_time=now,
            create_by=user_id,
            create_by_name=username,
            update_by=user_id,
            update_by_name=username,
        )
        async with self._session_context() as db:
            await self.dao.create_run(db, row)
        return self._run_payload(row)

    async def save_run(
        self,
        *,
        run_id: str,
        task_description: str,
        env_description: str,
        task_status: str,
        task_result: str,
        user_id: str,
        username: str,
    ) -> dict[str, Any] | None:
        async with self._session_context() as db:
            row = await self.dao.get_run(db, run_id)
            if row is None:
                raise EvaluationNotFoundError("测试记录不存在")
            values = {
                "task_description": task_description.strip(),
                "env_description": env_description.strip(),
                "task_status": task_status,
                "task_result": task_result.strip(),
                "update_time": datetime.now(),
                "update_by": user_id,
                "update_by_name": username,
            }
            await self.dao.update_run(db, run_id=run_id, values=values)
            return self._run_payload(row)

    async def update_task_status(
        self,
        *,
        run_id: str,
        task_status: str,
        user_id: str,
        username: str,
    ) -> dict[str, Any] | None:
        async with self._session_context() as db:
            row = await self.dao.get_run(db, run_id)
            if row is None:
                raise EvaluationNotFoundError("测试记录不存在")
            values = {
                "task_status": task_status,
                "update_time": datetime.now(),
                "update_by": user_id,
                "update_by_name": username,
            }
            await self.dao.update_run(db, run_id=run_id, values=values)
            return self._run_payload(row)

    async def list_runs(
        self,
        *,
        case_set_id: str | None,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        normalized_page = max(1, int(page or 1))
        normalized_size = min(100, max(1, int(page_size or 20)))
        conditions = [ChatDataAgentEvalRun.delete_flag == 0]
        if case_set_id:
            conditions.append(ChatDataAgentEvalRun.case_set_id == case_set_id)
        async with self._session_context() as db:
            rows, total = await self.dao.list_runs(
                db,
                conditions=conditions,
                page=normalized_page,
                page_size=normalized_size,
            )
        return {
            "runs": [self._run_payload(row) for row in rows],
            "total": total,
            "page": normalized_page,
            "page_size": normalized_size,
        }

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        async with self._session_context() as db:
            row = await self.dao.get_run(db, run_id)
        return self._run_payload(row) if row else None

    async def delete_run(self, *, run_id: str, user_id: str, username: str) -> bool:
        async with self._session_context() as db:
            return await self.dao.mark_run_deleted(
                db,
                run_id=run_id,
                operator_id=user_id,
                operator_name=username,
                now=datetime.now(),
            )

    @staticmethod
    def _normalize_case_set_id(case_set_id: str | None) -> str:
        normalized = str(case_set_id or "").strip() or uuid.uuid4().hex
        if not _CASE_SET_ID_PATTERN.fullmatch(normalized):
            raise ValueError("评测集 ID 只能包含字母、数字、下划线和中划线，且不超过 64 个字符")
        return normalized

    @staticmethod
    def _case_set_payload(
        row: ChatDataAgentEvalCaseSet,
        *,
        include_markdown: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "case_set_id": row.case_set_id,
            "case_set_name": row.case_set_name,
            "create_by": row.create_by,
            "create_by_name": row.create_by_name,
            "update_by": row.update_by,
            "update_by_name": row.update_by_name,
            "create_time": format_datetime(row.create_time),
            "update_time": format_datetime(row.update_time),
        }
        if include_markdown:
            payload["case_markdown"] = row.case_markdown
        return payload

    @staticmethod
    def _run_payload(row: ChatDataAgentEvalRun) -> dict[str, Any]:
        return {
            "run_id": row.run_id,
            "case_set_id": row.case_set_id,
            "task_description": row.task_description,
            "env_description": row.env_description,
            "task_status": row.task_status,
            "task_result": row.task_result,
            "create_by": row.create_by,
            "create_by_name": row.create_by_name,
            "update_by": row.update_by,
            "update_by_name": row.update_by_name,
            "create_time": format_datetime(row.create_time),
            "update_time": format_datetime(row.update_time),
        }


def build_evaluation_service(session_context: Callable | None = None) -> EvaluationService:
    """构建评测服务。"""
    return EvaluationService(session_context=session_context or default_get_session)
