"""智能体评测集与人工测试记录业务服务。"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from utils.database import get_session as default_get_session
from utils.models import ChatDataAgentEvalCaseSet, ChatDataAgentEvalRun, ChatDataAgentEvalRunResult

from ..daos.evaluation_dao import EvaluationDao
from .evaluation_case_markdown import render_case_markdown

_CASE_SET_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_CASES = 1000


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
            counts = await self.dao.count_cases(db, [row.case_set_id for row in rows])
        return [self._case_set_payload(row, case_count=counts.get(row.case_set_id, 0)) for row in rows]

    async def get_case_set(self, case_set_id: str) -> dict[str, Any] | None:
        async with self._session_context() as db:
            row = await self.dao.get_case_set(db, case_set_id)
            cases = await self.dao.list_cases(db, case_set_id) if row else []
        if row is None:
            return None
        return self._case_set_payload(
            row,
            cases=[self._case_payload(item) for item in cases],
            case_count=len(cases),
        )

    async def save_case_set(
        self,
        *,
        case_set_id: str | None,
        case_set_name: str,
        cases: list[dict[str, Any]],
        user_id: str,
        username: str,
    ) -> dict[str, Any]:
        normalized_id = self._normalize_case_set_id(case_set_id)
        normalized_name = case_set_name.strip()
        if not normalized_name:
            raise ValueError("评测集名称不能为空")
        normalized_cases = self._normalize_cases(cases)
        now = datetime.now()
        async with self._session_context() as db:
            # 锁父行，避免并发保存交叉替换明细（SQLite 测试自动忽略 FOR UPDATE）。
            await self.dao.get_case_set(db, normalized_id, for_update=True)
            row = await self.dao.save_case_set(
                db,
                case_set_id=normalized_id,
                case_set_name=normalized_name,
                case_markdown=render_case_markdown(normalized_name, normalized_cases),
                operator_id=user_id,
                operator_name=username,
                now=now,
            )
            await self.dao.save_cases(
                db,
                case_set_id=normalized_id,
                cases=normalized_cases,
                operator_id=user_id,
                operator_name=username,
                now=now,
            )
            saved_cases = await self.dao.list_cases(db, normalized_id)
        return self._case_set_payload(
            row,
            cases=[self._case_payload(item) for item in saved_cases],
            case_count=len(saved_cases),
        )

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
        now = datetime.now()
        async with self._session_context() as db:
            case_set = await self.dao.get_case_set(db, case_set_id)
            if case_set is None:
                raise EvaluationNotFoundError("评测集不存在")
            cases = await self.dao.list_cases(db, case_set_id)
            if not cases:
                raise ValueError("评测集暂无用例，请先编辑并保存评测集")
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
            await self.dao.create_run(db, row)
            result_rows = [
                ChatDataAgentEvalRunResult(
                    run_id=row.run_id,
                    case_no=case.case_no,
                    question_text=case.question_text,
                    expected_answer=case.expected_answer,
                    actual_answer="",
                    result_status="not_run",
                    fail_reason="",
                    sort_no=case.sort_no,
                    delete_flag=0,
                    create_time=now,
                    update_time=now,
                    create_by=user_id,
                    create_by_name=username,
                    update_by=user_id,
                    update_by_name=username,
                )
                for case in cases
            ]
            await self.dao.create_run_results(db, result_rows)
        return self._run_payload(
            row,
            stats={"total": len(result_rows), "passed": 0, "failed": 0},
            results=[self._run_result_payload(item) for item in result_rows],
        )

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
        results: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        normalized_results = self._normalize_run_results(results) if results is not None else None
        now = datetime.now()
        async with self._session_context() as db:
            row = await self.dao.get_run(db, run_id)
            if row is None:
                raise EvaluationNotFoundError("测试记录不存在")
            values = {
                "task_description": task_description.strip(),
                "env_description": env_description.strip(),
                "task_status": task_status,
                "task_result": task_result.strip(),
                "update_time": now,
                "update_by": user_id,
                "update_by_name": username,
            }
            await self.dao.update_run(db, run_id=run_id, values=values)
            if normalized_results is not None:
                await self.dao.save_run_results(
                    db,
                    run_id=run_id,
                    results=normalized_results,
                    operator_id=user_id,
                    operator_name=username,
                    now=now,
                )
            result_rows = await self.dao.list_run_results(db, run_id)
            stats = (await self.dao.count_run_results(db, [run_id])).get(run_id)
        return self._run_payload(
            row,
            stats=stats,
            results=[self._run_result_payload(item) for item in result_rows],
        )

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
            result_rows = await self.dao.list_run_results(db, run_id)
            stats = (await self.dao.count_run_results(db, [run_id])).get(run_id)
        return self._run_payload(
            row,
            stats=stats,
            results=[self._run_result_payload(item) for item in result_rows],
        )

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
            stats = await self.dao.count_run_results(db, [row.run_id for row in rows])
        return {
            "runs": [self._run_payload(row, stats=stats.get(row.run_id)) for row in rows],
            "total": total,
            "page": normalized_page,
            "page_size": normalized_size,
        }

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        async with self._session_context() as db:
            row = await self.dao.get_run(db, run_id)
            if row is None:
                return None
            result_rows = await self.dao.list_run_results(db, run_id)
            stats = (await self.dao.count_run_results(db, [run_id])).get(run_id)
        return self._run_payload(
            row,
            stats=stats,
            results=[self._run_result_payload(item) for item in result_rows],
        )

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
    def _declared_case_numbers(cases: list[dict[str, Any]]) -> tuple[list[str], set[str]]:
        declared = [str(case.get("case_no") or "").strip() for case in cases]
        explicit = [case_no for case_no in declared if case_no]
        if len(explicit) != len(set(explicit)):
            raise ValueError("评测用例编号重复，请检查 case_no")
        return declared, set(explicit)

    @staticmethod
    def _next_case_no(used: set[str]) -> str:
        counter = 1
        while f"case{counter}" in used:
            counter += 1
        case_no = f"case{counter}"
        used.add(case_no)
        return case_no

    @classmethod
    def _normalize_case(
        cls,
        case: dict[str, Any],
        index: int,
        explicit_no: str,
        used: set[str],
    ) -> dict[str, Any]:
        case_no = explicit_no or cls._next_case_no(used)
        question_text = str(case.get("question_text") or "").strip()
        expected_answer = str(case.get("expected_answer") or "").strip()
        if not question_text:
            raise ValueError(f"用例 {case_no} 的问题不能为空")
        if not expected_answer:
            raise ValueError(f"用例 {case_no} 的标准答案不能为空")
        return {
            "case_no": case_no,
            "question_text": question_text,
            "expected_answer": expected_answer,
            "remark_text": str(case.get("remark_text") or "").strip(),
            "sort_no": index,
        }

    @classmethod
    def _normalize_cases(cls, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """校验并补齐用例：空编号按位置生成，编号必须唯一，问题与答案必填。"""
        if not cases:
            raise ValueError("至少需要一条评测用例")
        if len(cases) > _MAX_CASES:
            raise ValueError(f"单个评测集最多 {_MAX_CASES} 条用例")
        declared, used = cls._declared_case_numbers(cases)
        return [cls._normalize_case(case, index, declared[index], used) for index, case in enumerate(cases)]

    @staticmethod
    def _case_payload(row: Any) -> dict[str, Any]:
        return {
            "case_no": row.case_no,
            "question_text": row.question_text,
            "expected_answer": row.expected_answer,
            "remark_text": row.remark_text,
            "sort_no": row.sort_no,
        }

    @staticmethod
    def _case_set_payload(
        row: ChatDataAgentEvalCaseSet,
        *,
        cases: list[dict[str, Any]] | None = None,
        case_count: int = 0,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "case_set_id": row.case_set_id,
            "case_set_name": row.case_set_name,
            "case_count": case_count,
            "create_by": row.create_by,
            "create_by_name": row.create_by_name,
            "update_by": row.update_by,
            "update_by_name": row.update_by_name,
            "create_time": format_datetime(row.create_time),
            "update_time": format_datetime(row.update_time),
        }
        if cases is not None:
            payload["cases"] = cases
        return payload

    @staticmethod
    def _normalize_run_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """校验逐条结果：编号不重复、状态合法、已测用例必须填写实际结果。"""
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in results:
            case_no = str(item.get("case_no") or "").strip()
            if not case_no:
                raise ValueError("用例编号不能为空")
            if case_no in seen:
                raise ValueError(f"用例结果重复：{case_no}")
            seen.add(case_no)
            result_status = str(item.get("result_status") or "not_run")
            if result_status not in ("not_run", "passed", "failed"):
                raise ValueError(f"用例 {case_no} 的结果状态无效")
            actual_answer = str(item.get("actual_answer") or "").strip()
            if result_status != "not_run" and not actual_answer:
                raise ValueError(f"用例 {case_no} 未填写实际结果")
            normalized.append(
                {
                    "case_no": case_no,
                    "actual_answer": actual_answer,
                    "result_status": result_status,
                    "fail_reason": str(item.get("fail_reason") or "").strip(),
                }
            )
        return normalized

    @staticmethod
    def _run_result_payload(row: ChatDataAgentEvalRunResult) -> dict[str, Any]:
        return {
            "case_no": row.case_no,
            "question_text": row.question_text,
            "expected_answer": row.expected_answer,
            "actual_answer": row.actual_answer,
            "result_status": row.result_status,
            "fail_reason": row.fail_reason,
            "sort_no": row.sort_no,
        }

    @staticmethod
    def _run_payload(
        row: ChatDataAgentEvalRun,
        *,
        stats: dict[str, int] | None = None,
        results: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        total = int((stats or {}).get("total", 0))
        passed = int((stats or {}).get("passed", 0))
        failed = int((stats or {}).get("failed", 0))
        tested = passed + failed
        payload: dict[str, Any] = {
            "run_id": row.run_id,
            "case_set_id": row.case_set_id,
            "task_description": row.task_description,
            "env_description": row.env_description,
            "task_status": row.task_status,
            "task_result": row.task_result,
            "case_total": total,
            "case_tested": tested,
            "case_passed": passed,
            "case_failed": failed,
            "accuracy_rate": round(passed / tested, 4) if tested else None,
            "create_by": row.create_by,
            "create_by_name": row.create_by_name,
            "update_by": row.update_by,
            "update_by_name": row.update_by_name,
            "create_time": format_datetime(row.create_time),
            "update_time": format_datetime(row.update_time),
        }
        if results is not None:
            payload["results"] = results
        return payload


def build_evaluation_service(session_context: Callable | None = None) -> EvaluationService:
    """构建评测服务。"""
    return EvaluationService(session_context=session_context or default_get_session)
