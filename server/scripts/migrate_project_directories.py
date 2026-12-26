#!/usr/bin/env python3
"""把项目文件目录从 ``project_id`` 迁移到 ``project_directory`` 并规范非法目录名。

新版本物理目录为 ``CHAT_DATA_HOME/projects/<project_directory>``，其中
``project_directory`` 取项目创建时的项目名或来源目录名。存量数据仍是
``projects/<project_id>``，需要本脚本改名；脚本同时回填数据库的
``project_directory`` 列（为空时），并把含冒号等 Docker 挂载不支持字符的
历史目录名规范为安全名称（与新建项目同一规则）。

默认只做 dry-run，确认映射后加 ``--apply``。脚本可重复执行：目录已迁移或
数据库已回填时会跳过。项目名/目录在未删除项目内必须唯一，发现重复会直接
中止，需人工处理后再执行。

用法：
    cd server
    CHAT_DATA_HOME=/path/to/chat_data python scripts/migrate_project_directories.py
    CHAT_DATA_HOME=/path/to/chat_data python scripts/migrate_project_directories.py --apply
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from utils.common_util import load_runtime_env  # noqa: E402

load_runtime_env(SERVER_DIR)

from sqlalchemy import select  # noqa: E402

from utils.database import close_database, get_session  # noqa: E402
from utils.models import ChatDataProject  # noqa: E402
from utils.storage_paths import PROJECTS_DIR  # noqa: E402
from utils.workspace_system_paths import sanitize_project_directory_name  # noqa: E402


@dataclass(frozen=True)
class ProjectPlan:
    """单个项目的迁移计划。"""

    project_id: str
    project_name: str
    project_directory: str
    old_path: Path
    new_path: Path
    needs_db_update: bool


def _normalize_directory(row: ChatDataProject) -> str:
    """目标目录名：优先已有 project_directory，否则取创建时的项目名；并规范非法字符。"""
    return sanitize_project_directory_name(row.project_directory or row.project_name)


async def _load_projects() -> list[ChatDataProject]:
    async with get_session() as session:
        result = await session.execute(
            select(ChatDataProject).where(ChatDataProject.delete_flag == 0).order_by(ChatDataProject.project_id.asc())
        )
        return list(result.scalars().all())


def _build_plans(rows: list[ChatDataProject]) -> tuple[list[ProjectPlan], list[str]]:
    plans: list[ProjectPlan] = []
    errors: list[str] = []
    name_counts: dict[str, int] = {}
    directory_counts: dict[str, int] = {}
    for row in rows:
        try:
            target = _normalize_directory(row)
        except ValueError as err:
            errors.append(f"{row.project_id}: 项目目录名非法: {err}")
            continue
        name_counts[row.project_name] = name_counts.get(row.project_name, 0) + 1
        directory_counts[target] = directory_counts.get(target, 0) + 1
        plans.append(
            ProjectPlan(
                project_id=row.project_id,
                project_name=row.project_name,
                project_directory=target,
                old_path=PROJECTS_DIR / (row.project_directory or row.project_id),
                new_path=PROJECTS_DIR / target,
                needs_db_update=row.project_directory != target,
            )
        )
    for name, count in sorted(name_counts.items()):
        if count > 1:
            errors.append(f"项目名重复: {name}（{count} 个未删除项目），请先人工处理")
    for directory, count in sorted(directory_counts.items()):
        if count > 1:
            errors.append(f"项目目录重复: {directory}（{count} 个未删除项目），请先人工处理")
    return plans, errors


def _apply_one(plan: ProjectPlan) -> tuple[str, str]:
    """迁移单个项目目录，返回 (状态, 说明)。"""
    if plan.old_path.name == plan.new_path.name:
        return "skip", "目录名已符合要求"
    if plan.old_path.exists() and not plan.old_path.is_dir():
        return "conflict", f"项目路径不是目录: {plan.old_path.name}"
    if plan.old_path.is_dir() and plan.new_path.exists():
        return "conflict", f"旧目录和目标目录同时存在: {plan.old_path.name} -> {plan.new_path.name}"
    if plan.old_path.is_dir():
        plan.old_path.rename(plan.new_path)
        return "renamed", f"{plan.old_path.name} -> {plan.new_path.name}"
    if plan.new_path.is_dir():
        return "skip", "目录已迁移"
    return "empty", "没有项目文件目录（项目可能没有文件）"


def _print_plans(plans: list[ProjectPlan]) -> None:
    for plan in plans:
        action = "rename" if plan.old_path.is_dir() and plan.old_path.name != plan.new_path.name else "keep"
        db_action = "update" if plan.needs_db_update else "keep"
        print(
            f"  {plan.project_id}  name={plan.project_name!r} current={plan.old_path.name!r} "
            f"directory={plan.project_directory!r} dir={action} db={db_action}"
        )


async def _update_db(plans: list[ProjectPlan], ready: set[str]) -> None:
    """回填 project_directory；只更新目录迁移没有冲突的项目。"""
    async with get_session() as session:
        for plan in plans:
            if not plan.needs_db_update or plan.project_id not in ready:
                continue
            result = await session.execute(
                select(ChatDataProject).where(
                    ChatDataProject.project_id == plan.project_id,
                    ChatDataProject.delete_flag == 0,
                )
            )
            row = result.scalar_one_or_none()
            if row is not None:
                row.project_directory = plan.project_directory


async def migrate(*, apply: bool) -> int:
    rows = await _load_projects()
    plans, errors = _build_plans(rows)
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"[{mode}] CHAT_DATA_HOME/projects={PROJECTS_DIR}")
    print(f"未删除项目数: {len(rows)}")
    _print_plans(plans)

    if errors:
        print("\n发现阻断项，未做任何修改：")
        for error in errors:
            print(f"  - {error}")
        return 2
    if not apply:
        print("\n未修改任何文件或数据库；确认后加 --apply。")
        return 0

    failed = False
    ready: set[str] = set()
    for plan in plans:
        status, detail = _apply_one(plan)
        print(f"  [{status}] {plan.project_id}: {detail}")
        if status == "conflict":
            failed = True
        else:
            ready.add(plan.project_id)
    try:
        await _update_db(plans, ready)
    except Exception as err:  # noqa: BLE001 - 迁移脚本需要打印完整失败信息
        print(f"数据库回填失败: {err}", file=sys.stderr)
        print("目录已改名但数据库未更新，请修正后重新执行本脚本。", file=sys.stderr)
        return 1
    if failed:
        print("\n部分项目未迁移，请处理上面的 conflict 后重跑。")
        return 1
    print("\n迁移完成。")
    return 0


async def _run(apply: bool) -> int:
    try:
        return await migrate(apply=apply)
    finally:
        await close_database()


def main() -> int:
    parser = argparse.ArgumentParser(description="迁移 ChatData 项目目录到 project_directory")
    parser.add_argument("--apply", action="store_true", help="真正执行改名与数据库回填；默认只 dry-run")
    args = parser.parse_args()
    return asyncio.run(_run(apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
