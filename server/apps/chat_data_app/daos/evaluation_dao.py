"""智能体评测数据访问层。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, select

from utils.models import (
    ChatDataAgentEvalCase,
    ChatDataAgentEvalCaseSet,
    ChatDataAgentEvalRun,
    ChatDataAgentEvalRunResult,
)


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
        *,
        for_update: bool = False,
    ) -> ChatDataAgentEvalCaseSet | None:
        statement = select(ChatDataAgentEvalCaseSet).filter_by(case_set_id=case_set_id, delete_flag=0)
        if for_update:
            # MySQL 下锁定父行，避免并发保存交叉替换明细；SQLite 测试会自动忽略。
            statement = statement.with_for_update()
        result = await db.execute(statement)
        return result.scalar_one_or_none()

    async def list_cases(self, db: Any, case_set_id: str) -> list[ChatDataAgentEvalCase]:
        result = await db.execute(
            select(ChatDataAgentEvalCase)
            .filter_by(case_set_id=case_set_id, delete_flag=0)
            .order_by(ChatDataAgentEvalCase.sort_no.asc(), ChatDataAgentEvalCase.id.asc())
        )
        return list(result.scalars().all())

    async def count_cases(self, db: Any, case_set_ids: Sequence[str]) -> dict[str, int]:
        """批量统计各评测集的有效用例数，避免列表 N+1。"""
        ids = [str(item) for item in case_set_ids if item]
        if not ids:
            return {}
        result = await db.execute(
            select(ChatDataAgentEvalCase.case_set_id, func.count())
            .where(ChatDataAgentEvalCase.case_set_id.in_(ids), ChatDataAgentEvalCase.delete_flag == 0)
            .group_by(ChatDataAgentEvalCase.case_set_id)
        )
        return {str(case_set_id): int(count) for case_set_id, count in result.all()}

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

    async def save_cases(
        self,
        db: Any,
        *,
        case_set_id: str,
        cases: list[dict[str, Any]],
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> None:
        """按 case_no 对账明细：更新/复活命中行，插入新行，缺失行软删。

        生产库账号无 DELETE 权限，因此这里不物理删除；唯一键 (case_set_id, case_no)
        配合 delete_flag 实现「删除后同编号重新保存」自动复活同一行。
        """
        result = await db.execute(select(ChatDataAgentEvalCase).filter_by(case_set_id=case_set_id))
        existing = {row.case_no: row for row in result.scalars().all()}
        incoming = {str(case.get("case_no") or "") for case in cases}
        for index, case in enumerate(cases):
            case_no = str(case.get("case_no") or "")
            row = existing.get(case_no)
            values = {
                "question_text": str(case.get("question_text") or ""),
                "expected_answer": str(case.get("expected_answer") or ""),
                "remark_text": str(case.get("remark_text") or ""),
                "sort_no": int(case.get("sort_no", index)),
            }
            if row is None:
                db.add(
                    ChatDataAgentEvalCase(
                        case_set_id=case_set_id,
                        case_no=case_no,
                        delete_flag=0,
                        create_time=now,
                        update_time=now,
                        create_by=operator_id,
                        create_by_name=operator_name,
                        update_by=operator_id,
                        update_by_name=operator_name,
                        **values,
                    )
                )
                continue
            for key, value in values.items():
                setattr(row, key, value)
            row.delete_flag = 0
            row.update_time = now
            row.update_by = operator_id
            row.update_by_name = operator_name
        for case_no, row in existing.items():
            if case_no in incoming or row.delete_flag:
                continue
            row.delete_flag = 1
            row.update_time = now
            row.update_by = operator_id
            row.update_by_name = operator_name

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

    async def create_run_results(self, db: Any, rows: list[ChatDataAgentEvalRunResult]) -> None:
        db.add_all(rows)

    async def list_run_results(self, db: Any, run_id: str) -> list[ChatDataAgentEvalRunResult]:
        result = await db.execute(
            select(ChatDataAgentEvalRunResult)
            .filter_by(run_id=run_id, delete_flag=0)
            .order_by(ChatDataAgentEvalRunResult.sort_no.asc(), ChatDataAgentEvalRunResult.id.asc())
        )
        return list(result.scalars().all())

    async def count_run_results(self, db: Any, run_ids: Sequence[str]) -> dict[str, dict[str, int]]:
        """批量统计各测试记录的用例数与通过/不通过数。"""
        ids = [str(item) for item in run_ids if item]
        if not ids:
            return {}
        result = await db.execute(
            select(
                ChatDataAgentEvalRunResult.run_id,
                ChatDataAgentEvalRunResult.result_status,
                func.count(),
            )
            .where(
                ChatDataAgentEvalRunResult.run_id.in_(ids),
                ChatDataAgentEvalRunResult.delete_flag == 0,
            )
            .group_by(ChatDataAgentEvalRunResult.run_id, ChatDataAgentEvalRunResult.result_status)
        )
        stats: dict[str, dict[str, int]] = {}
        for run_id, status, count in result.all():
            bucket = stats.setdefault(str(run_id), {"total": 0, "passed": 0, "failed": 0})
            bucket["total"] += int(count)
            if status in ("passed", "failed"):
                bucket[status] += int(count)
        return stats

    async def save_run_results(
        self,
        db: Any,
        *,
        run_id: str,
        results: list[dict[str, Any]],
        operator_id: str,
        operator_name: str,
        now: datetime,
    ) -> None:
        """按 case_no 更新批次内的用例结果；明细由创建批次时快照生成，不新增行。"""
        existing_result = await db.execute(select(ChatDataAgentEvalRunResult).filter_by(run_id=run_id))
        existing = {row.case_no: row for row in existing_result.scalars().all()}
        for item in results:
            case_no = str(item.get("case_no") or "")
            row = existing.get(case_no)
            if row is None:
                raise ValueError(f"测试记录中不存在用例 {case_no}")
            row.actual_answer = str(item.get("actual_answer") or "")
            row.result_status = str(item.get("result_status") or "not_run")
            row.fail_reason = str(item.get("fail_reason") or "")
            row.update_time = now
            row.update_by = operator_id
            row.update_by_name = operator_name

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
