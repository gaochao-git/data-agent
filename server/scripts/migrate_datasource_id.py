#!/usr/bin/env python3
"""把旧数据源组的会话回填为项目会话。

项目制复用 ``user_threads.datasource_id`` 列：新项目会话存 project_id，旧会话存
datasource_group_id。本脚本把指定 agent 的旧会话绑定从 old_datasource_id 改为
new_project_id，只更新 ``user_threads`` 表。

默认只处理项目 owner 的未删除会话，并校验 old_datasource_id 确实绑定在目标项目的
``bindings_json.datasource_group_id`` 中；默认 dry-run，确认后加 ``--apply``。
脚本幂等，可以重复执行。

注意：项目 owner 只是元信息，不会自动成为项目成员；迁移后要能分组显示并继续对话，
还需要对应用户在 ``chat_data_project_permission`` 中有有效成员授权（按 username）。

用法：
    cd server
    CHAT_DATA_ENV=dev python scripts/migrate_datasource_id.py \
        --new_project_id <project_id> \
        --old_datasource_id <old_datasource_group_id> \
        --agent_id chat_data
    CHAT_DATA_ENV=dev python scripts/migrate_datasource_id.py \
        --new_project_id <project_id> \
        --old_datasource_id <old_datasource_group_id> \
        --agent_id chat_data --apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from sqlalchemy import ColumnElement, CursorResult, func, select, update  # noqa: E402

from apps.chat_data_app.services.project_bindings import bound_datasource_group_ids  # noqa: E402
from utils.models import ChatDataProject, ChatDataProjectPermission, UserThread  # noqa: E402

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class MigrationError(ValueError):
    """迁移参数或前置条件不满足。"""


@dataclass(frozen=True)
class MigrationResult:
    """一次迁移或预览的结果。"""

    new_project_id: str
    project_name: str
    owner_user_id: str
    owner_user_name: str
    old_datasource_id: str
    agent_id: str
    bound_groups: tuple[str, ...]
    member_count: int
    owner_has_permission: bool
    total_rows: int
    eligible_rows: int
    updated_rows: int
    applied: bool
    include_deleted: bool
    include_non_owner: bool


def _load_project_bindings(project: ChatDataProject) -> dict[str, str]:
    """解析项目 bindings_json；空值视为空映射。"""
    raw = str(project.bindings_json or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise MigrationError(f"项目绑定 JSON 非法: {exc}") from exc
    if not isinstance(data, dict):
        raise MigrationError("项目绑定必须是键值对象")
    return {str(key).strip(): str(value).strip() for key, value in data.items() if str(key).strip()}


def _normalize_inputs(new_project_id: str, old_datasource_id: str, agent_id: str) -> tuple[str, str, str]:
    """校验并归一化三个必填/默认参数。"""
    normalized_new = str(new_project_id or "").strip()
    normalized_old = str(old_datasource_id or "").strip()
    normalized_agent = str(agent_id or "").strip()
    if not normalized_new:
        raise MigrationError("new_project_id 不能为空")
    if not normalized_old:
        raise MigrationError("old_datasource_id 不能为空")
    if not normalized_agent:
        raise MigrationError("agent_id 不能为空")
    if normalized_new == normalized_old:
        raise MigrationError("new_project_id 与 old_datasource_id 相同，无需迁移")
    return normalized_new, normalized_old, normalized_agent


async def _count_rows(session: AsyncSession, conditions: Sequence[ColumnElement[bool]]) -> int:
    result = await session.execute(select(func.count()).select_from(UserThread).where(*conditions))
    return int(result.scalar_one() or 0)


async def migrate_datasource_id(
    session: AsyncSession,
    *,
    new_project_id: str,
    old_datasource_id: str,
    agent_id: str = "chat_data",
    apply: bool = False,
    include_deleted: bool = False,
    include_non_owner: bool = False,
    force: bool = False,
) -> MigrationResult:
    """把旧数据源组会话绑定迁移为项目会话绑定；不提交事务，由调用方处理。"""
    new_project_id, old_datasource_id, agent_id = _normalize_inputs(new_project_id, old_datasource_id, agent_id)
    project_result = await session.execute(
        select(ChatDataProject).where(
            ChatDataProject.project_id == new_project_id,
            ChatDataProject.delete_flag == 0,
        )
    )
    project = project_result.scalar_one_or_none()
    if project is None:
        raise MigrationError(f"未找到未删除项目: {new_project_id}")

    bindings = _load_project_bindings(project)
    bound_groups = tuple(bound_datasource_group_ids(bindings))
    if old_datasource_id not in bound_groups and not force:
        detail = ", ".join(bound_groups) or "无"
        raise MigrationError(
            f"数据源组 {old_datasource_id} 未绑定到项目 {new_project_id}（当前绑定: {detail}）；确认无误可加 --force"
        )

    owner_user_id = str(project.owner_user_id or "").strip()
    if not include_non_owner and not owner_user_id:
        raise MigrationError(
            f"项目 {new_project_id} 缺少 owner_user_id，无法按 owner 回填；如确认全量回填可加 --include-non-owner"
        )
    owner_user_name = str(project.owner_user_name or "").strip()
    permission_result = await session.execute(
        select(ChatDataProjectPermission.user_name).where(
            ChatDataProjectPermission.project_id == new_project_id,
            ChatDataProjectPermission.delete_flag == 0,
        )
    )
    member_user_names = tuple(
        sorted({str(name).strip() for name in permission_result.scalars().all() if str(name).strip()})
    )
    owner_has_permission = bool(owner_user_name) and owner_user_name.casefold() in {
        name.casefold() for name in member_user_names
    }

    base_conditions: list[ColumnElement[bool]] = [
        UserThread.agent_id == agent_id,
        UserThread.datasource_id == old_datasource_id,
    ]
    conditions = list(base_conditions)
    if not include_deleted:
        conditions.append(UserThread.delete_flag == 0)
    if not include_non_owner:
        conditions.append(UserThread.user_id == owner_user_id)

    total_rows = await _count_rows(session, base_conditions)
    eligible_rows = await _count_rows(session, conditions) if total_rows else 0
    updated_rows = 0
    if apply and eligible_rows:
        update_result = await session.execute(
            update(UserThread)
            .where(*conditions)
            .values(
                datasource_id=new_project_id,
                # 迁移不应把旧会话顶到会话列表最前；显式保留原更新时间。
                update_time=UserThread.update_time,
            )
            .execution_options(synchronize_session=False)
        )
        updated_rows = int(cast(CursorResult[Any], update_result).rowcount or 0)
    return MigrationResult(
        new_project_id=new_project_id,
        project_name=str(project.project_name or "").strip(),
        owner_user_id=owner_user_id,
        owner_user_name=owner_user_name,
        old_datasource_id=old_datasource_id,
        agent_id=agent_id,
        bound_groups=bound_groups,
        member_count=len(member_user_names),
        owner_has_permission=owner_has_permission,
        total_rows=total_rows,
        eligible_rows=eligible_rows,
        updated_rows=updated_rows,
        applied=apply,
        include_deleted=include_deleted,
        include_non_owner=include_non_owner,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="把 user_threads.datasource_id 从旧数据源组回填为项目 ID")
    parser.add_argument(
        "--new_project_id",
        "--new-project-id",
        dest="new_project_id",
        required=True,
        help="目标项目 ID",
    )
    parser.add_argument(
        "--old_datasource_id",
        "--old-datasource-id",
        dest="old_datasource_id",
        required=True,
        help="旧数据源组 ID",
    )
    parser.add_argument(
        "--agent_id",
        "--agent-id",
        dest="agent_id",
        default="chat_data",
        help="只迁移该 agent 的会话；默认 chat_data",
    )
    parser.add_argument("--apply", action="store_true", help="真正执行更新；默认只 dry-run")
    parser.add_argument(
        "--include-deleted",
        action="store_true",
        help="连同已删除会话一起回填；默认只处理未删除会话",
    )
    parser.add_argument(
        "--include-non-owner",
        action="store_true",
        help="连同非项目 owner 的会话一起回填；默认只处理项目 owner 的会话",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="跳过“旧数据源组必须绑定到目标项目”的校验",
    )
    return parser


def _print_result(result: MigrationResult) -> None:
    mode = "APPLY" if result.applied else "DRY-RUN"
    filters: list[str] = []
    if not result.include_non_owner:
        filters.append("仅项目 owner")
    if not result.include_deleted:
        filters.append("仅未删除")
    print(f"[{mode}] project={result.new_project_id} ({result.project_name or '未命名'})")
    print(f"  old_datasource_id={result.old_datasource_id} agent_id={result.agent_id}")
    print(f"  project_owner={result.owner_user_id or '(空)'} ({result.owner_user_name or '用户名未记录'})")
    print(f"  project_bound_datasource_groups={', '.join(result.bound_groups) or '(无)'}")
    print(f"  活跃项目成员数={result.member_count}，owner 有成员权限={'是' if result.owner_has_permission else '否'}")
    if not result.owner_has_permission:
        print("  ⚠ 项目 owner 不在活跃项目成员中；迁移后其历史会话仍会归入归档并无法继续对话，请先在项目成员中授权")
    if result.include_non_owner:
        print("  ⚠ --include-non-owner 涉及的其他用户无法按 user_id 校验成员权限，请确认其已在项目成员中授权")
    print(f"  旧数据源组相关会话总数={result.total_rows}")
    print(f"  过滤条件={', '.join(filters) or '无'}，符合条件={result.eligible_rows}")
    if result.total_rows > result.eligible_rows:
        print(
            f"  被过滤跳过={result.total_rows - result.eligible_rows}"
            "（如需包含非 owner 或已删除会话，可用 --include-non-owner / --include-deleted）"
        )
    if result.applied:
        print(f"  已更新={result.updated_rows}")
    else:
        print("  未修改数据库；确认后加 --apply。")


async def _run(args: argparse.Namespace) -> int:
    # 延迟导入数据库相关模块：先加载运行时环境，同时让模块可被单测直接导入。
    from utils.common_util import load_runtime_env

    load_runtime_env(SERVER_DIR)
    from utils.database import close_database, get_session

    result: MigrationResult | None = None
    try:
        async with get_session() as session:
            result = await migrate_datasource_id(
                session,
                new_project_id=args.new_project_id,
                old_datasource_id=args.old_datasource_id,
                agent_id=args.agent_id,
                apply=args.apply,
                include_deleted=args.include_deleted,
                include_non_owner=args.include_non_owner,
                force=args.force,
            )
    except MigrationError as err:
        print(f"错误: {err}", file=sys.stderr)
        return 2
    finally:
        await close_database()
    assert result is not None
    _print_result(result)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
