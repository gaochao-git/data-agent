"""一次性迁移：把旧版评测数据转换到结构化表。

- 评测集：``case_markdown`` → ``chat_data_agent_eval_case``
- 测试记录：``task_result`` 中能识别的逐题行 → ``chat_data_agent_eval_run_result``

新代码以结构化数据为唯一来源；父表 ``case_markdown`` 仅保留为回滚快照。
本脚本只 INSERT/UPDATE，不 DELETE（生产库账号无 DELETE 权限），可重复执行：
已有明细的评测集/测试记录默认跳过，只有子表完全为空的才会迁移。

运行：

    cd server && CHAT_DATA_ENV=dev python scripts/migrate_eval_cases_to_table.py --dry-run
    cd server && CHAT_DATA_ENV=dev python scripts/migrate_eval_cases_to_table.py
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from datetime import datetime
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))

from utils.common_util import load_runtime_env  # noqa: E402

load_runtime_env(SERVER_DIR)

from sqlalchemy import func, select  # noqa: E402

from apps.agent_app.agent_admin.daos.evaluation_dao import EvaluationDao  # noqa: E402
from apps.agent_app.agent_admin.services.evaluation_case_markdown import parse_case_markdown  # noqa: E402
from utils.database import get_session  # noqa: E402
from utils.logger import get_logger  # noqa: E402
from utils.models import (
    ChatDataAgentEvalCase,
    ChatDataAgentEvalCaseSet,
    ChatDataAgentEvalRun,
    ChatDataAgentEvalRunResult,
)

logger = get_logger(__name__)

_OPERATOR_ID = ""
_OPERATOR_NAME = "eval-case-migration"

_PIPE_RESULT_PATTERN = re.compile(
    r"^\s*(case\s*\d+)\s*[|｜]\s*(PASS|PARTIAL|FAIL|ASKED_USER)\s*[|｜]\s*(.*)$",
    re.IGNORECASE,
)
_ICON_RESULT_PATTERN = re.compile(r"^\s*(case\s*\d+)\s*(✅|⚠️|❌)\s*(.*)$")
_RESULT_STATUS_MAP = {
    "PASS": "passed",
    "PARTIAL": "failed",
    "FAIL": "failed",
    "ASKED_USER": "failed",
    "✅": "passed",
    "⚠️": "failed",
    "❌": "failed",
}


def _normalize_case_no(value: str) -> str:
    return re.sub(r"\s+", "", value).lower()


def parse_run_results(task_result: str) -> dict[str, dict[str, str]]:
    """从历史测试记录文本中解析逐题结果。

    支持两种格式：
    - ``case1 | PASS | 2/2 | ...``
    - ``case1 ✅ 5000 笔``
    无法识别的记录返回空字典，保持原样展示。
    """
    parsed: dict[str, dict[str, str]] = {}
    for line in (task_result or "").splitlines():
        matched = _PIPE_RESULT_PATTERN.match(line) or _ICON_RESULT_PATTERN.match(line)
        if not matched:
            continue
        case_no = _normalize_case_no(matched.group(1))
        status = _RESULT_STATUS_MAP.get(matched.group(2).upper(), "failed")
        parsed[case_no] = {"status": status, "detail": matched.group(3).strip()}
    return parsed


async def _existing_case_count(db, case_set_id: str) -> int:
    result = await db.execute(
        select(func.count()).select_from(ChatDataAgentEvalCase).filter_by(case_set_id=case_set_id)
    )
    return int(result.scalar_one() or 0)


async def _existing_run_result_count(db, run_id: str) -> int:
    result = await db.execute(select(func.count()).select_from(ChatDataAgentEvalRunResult).filter_by(run_id=run_id))
    return int(result.scalar_one() or 0)


async def _migrate_case_sets(db, *, dry_run: bool) -> tuple[int, int, int]:
    """返回 (迁移集合数, 迁移用例数, 跳过集合数)。"""
    result = await db.execute(
        select(ChatDataAgentEvalCaseSet).filter_by(delete_flag=0).order_by(ChatDataAgentEvalCaseSet.id.asc())
    )
    case_sets = list(result.scalars().all())
    migrated_sets = 0
    migrated_cases = 0
    skipped_sets = 0
    dao = EvaluationDao()
    for case_set in case_sets:
        if await _existing_case_count(db, case_set.case_set_id):
            skipped_sets += 1
            continue
        cases = parse_case_markdown(case_set.case_markdown or "")
        if not cases:
            if (case_set.case_markdown or "").strip():
                logger.warning("评测集 %s 的 Markdown 未解析出用例，已跳过", case_set.case_set_id)
            skipped_sets += 1
            continue
        for index, case in enumerate(cases):
            case["sort_no"] = index
        if dry_run:
            logger.info("将迁移评测集 %s：%s 条用例", case_set.case_set_id, len(cases))
        else:
            await dao.save_cases(
                db,
                case_set_id=case_set.case_set_id,
                cases=cases,
                operator_id=_OPERATOR_ID,
                operator_name=_OPERATOR_NAME,
                now=datetime.now(),
            )
            logger.info("已迁移评测集 %s：%s 条用例", case_set.case_set_id, len(cases))
        migrated_sets += 1
        migrated_cases += len(cases)
    return migrated_sets, migrated_cases, skipped_sets


async def _migrate_run_results(db, *, dry_run: bool) -> tuple[int, int, int]:
    """返回 (迁移记录数, 迁移结果行数, 跳过记录数)。"""
    result = await db.execute(
        select(ChatDataAgentEvalRun).filter_by(delete_flag=0).order_by(ChatDataAgentEvalRun.id.asc())
    )
    runs = list(result.scalars().all())
    migrated_runs = 0
    migrated_rows = 0
    skipped_runs = 0
    for run in runs:
        if await _existing_run_result_count(db, run.run_id):
            skipped_runs += 1
            continue
        parsed = parse_run_results(run.task_result or "")
        if not parsed:
            logger.info("测试记录 %s 无逐题行，保留原文本展示", run.run_id)
            skipped_runs += 1
            continue
        cases_result = await db.execute(
            select(ChatDataAgentEvalCase)
            .filter_by(case_set_id=run.case_set_id, delete_flag=0)
            .order_by(ChatDataAgentEvalCase.sort_no.asc(), ChatDataAgentEvalCase.id.asc())
        )
        cases = list(cases_result.scalars().all())
        if not cases:
            logger.warning("测试记录 %s 的评测集无结构化用例，已跳过", run.run_id)
            skipped_runs += 1
            continue
        now = datetime.now()
        rows = []
        for index, case in enumerate(cases):
            item = parsed.get(case.case_no)
            status = item["status"] if item else "not_run"
            detail = item["detail"] if item else ""
            rows.append(
                ChatDataAgentEvalRunResult(
                    run_id=run.run_id,
                    case_no=case.case_no,
                    question_text=case.question_text,
                    expected_answer=case.expected_answer,
                    actual_answer=detail,
                    result_status=status,
                    fail_reason=detail if status == "failed" else "",
                    sort_no=index,
                    delete_flag=0,
                    create_time=now,
                    update_time=now,
                    create_by=_OPERATOR_ID,
                    create_by_name=_OPERATOR_NAME,
                    update_by=_OPERATOR_ID,
                    update_by_name=_OPERATOR_NAME,
                )
            )
        if dry_run:
            logger.info("将迁移测试记录 %s：%s 行（识别 %s 题）", run.run_id, len(rows), len(parsed))
        else:
            db.add_all(rows)
            logger.info("已迁移测试记录 %s：%s 行（识别 %s 题）", run.run_id, len(rows), len(parsed))
        migrated_runs += 1
        migrated_rows += len(rows)
    return migrated_runs, migrated_rows, skipped_runs


async def main() -> None:
    parser = argparse.ArgumentParser(description="迁移评测集与历史测试记录到结构化表")
    parser.add_argument("--dry-run", action="store_true", help="只打印将迁移的数量，不写库")
    args = parser.parse_args()
    async with get_session() as db:
        case_sets, cases, skipped_sets = await _migrate_case_sets(db, dry_run=args.dry_run)
        runs, result_rows, skipped_runs = await _migrate_run_results(db, dry_run=args.dry_run)
    action = "待迁移" if args.dry_run else "已迁移"
    logger.info(
        "%s评测集 %s 个、用例 %s 条（跳过 %s 个）；测试记录 %s 条、结果 %s 行（跳过 %s 条）",
        action,
        case_sets,
        cases,
        skipped_sets,
        runs,
        result_rows,
        skipped_runs,
    )


if __name__ == "__main__":
    asyncio.run(main())
