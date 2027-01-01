#!/usr/bin/env python3
"""把会话工作区旧 ``workspace/.system`` 目录迁移到一级平级只读根。

迁移映射（针对每个会话 ``.../<cid>/user-data/``）：
- ``workspace/.system/tool-result/*`` → ``tool-results/``（同卷 ``os.rename`` 移动普通文件，不改内容）；
- ``workspace/.system/<项目名>`` 项目符号链接 → 固定 ``project`` 符号链接（指向同一项目源目录）；
- 空壳 ``.system`` / ``tool-result`` 目录在 ``--prune-empty-system`` 下清理。

本脚本配合「发版即迁移」策略使用：运行时代码只读写新位置（``project`` / ``tool-results``），
不兼容未迁移的旧磁盘布局。请在停服或确认无旧版本进程写入后执行。
默认只做 dry-run，确认迁移计划后加 ``--apply``；脚本幂等可重复执行。
如需回滚旧版本代码，先执行 ``--direction rollback --apply`` 把数据迁回原位置再回滚代码。

用法：
    cd server
    python scripts/migrate_workspace_readonly_roots.py
    python scripts/migrate_workspace_readonly_roots.py --apply --prune-empty-system
    python scripts/migrate_workspace_readonly_roots.py --direction rollback --apply
    python scripts/migrate_workspace_readonly_roots.py --chat-data-home /path/to/chat_data --report /tmp/migrate.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from apps.agent_app.agent_core.workspace.workspace_project_mount import prepare_project_mount  # noqa: E402
from utils.common_util import load_runtime_env  # noqa: E402
from utils.workspace_system_paths import (  # noqa: E402
    PROJECT_DIR_NAME,
    SYSTEM_DIR_NAME,
    TOOL_RESULT_DIR_NAME,
    TOOL_RESULTS_DIR_NAME,
)


@dataclass
class MigrationStats:
    """迁移汇总与异常明细。"""

    direction: str
    apply: bool
    user_data_scanned: int = 0
    user_data_affected: int = 0
    result_files_moved: int = 0
    project_links_moved: int = 0
    empty_dirs_removed: int = 0
    conflicts: list[str] = field(default_factory=list)
    skipped_links: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "direction": self.direction,
            "apply": self.apply,
            "user_data_scanned": self.user_data_scanned,
            "user_data_affected": self.user_data_affected,
            "result_files_moved": self.result_files_moved,
            "project_links_moved": self.project_links_moved,
            "empty_dirs_removed": self.empty_dirs_removed,
            "conflicts": self.conflicts,
            "skipped_links": self.skipped_links,
            "errors": self.errors,
        }


def _is_valid_date_dir(name: str) -> bool:
    """会话日期目录必须是合法的 YYYY-MM-DD，排除 runtime 等非会话目录。"""
    if len(name) != 10:
        return False
    try:
        datetime.strptime(name, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def _visible_child_dirs(parent: Path, *, date_dir_only: bool = False) -> list[Path]:
    """列出父目录下的真实子目录（不跟随符号链接），可选只保留合法日期目录。"""
    result: list[Path] = []
    for child in sorted(parent.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        if date_dir_only and not _is_valid_date_dir(child.name):
            continue
        result.append(child)
    return result


def _iter_user_data_roots(threads_root: Path) -> list[Path]:
    """按 ``threads/<uid>/<YYYY-MM-DD>/<cid>/user-data`` 枚举会话工作区根（不跟随符号链接）。"""
    if not threads_root.is_dir():
        return []
    roots: list[Path] = []
    for user_dir in _visible_child_dirs(threads_root):
        for date_dir in _visible_child_dirs(user_dir, date_dir_only=True):
            for thread_dir in _visible_child_dirs(date_dir):
                user_data = thread_dir / "user-data"
                if user_data.is_dir():
                    roots.append(user_data.resolve())
    return roots


def _move_plain_files(source_dir: Path, target_dir: Path, stats: MigrationStats, apply: bool) -> int:
    """把 source_dir 下的普通非符号链接文件移动到 target_dir，返回处理文件数。"""
    if not source_dir.is_dir():
        return 0
    moved = 0
    for item in sorted(source_dir.iterdir()):
        if item.is_symlink() or not item.is_file():
            continue
        target = target_dir / item.name
        if target.exists() or target.is_symlink():
            stats.conflicts.append(f"{target}: 目标文件已存在，跳过覆盖")
            continue
        if apply:
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                os.rename(item, target)
            except OSError as err:
                stats.errors.append(f"{item}: 移动失败: {err}")
                continue
        moved += 1
    return moved


def _legacy_project_links(system_root: Path) -> list[Path]:
    if not system_root.is_dir():
        return []
    return sorted(
        child
        for child in system_root.iterdir()
        if child.name != TOOL_RESULT_DIR_NAME and not child.name.startswith(".") and child.is_symlink()
    )


def _remove_empty_dir(path: Path, stats: MigrationStats, apply: bool) -> None:
    if not path.is_dir() or path.is_symlink():
        return
    try:
        if any(path.iterdir()):
            return
    except OSError as err:
        stats.errors.append(f"{path}: 检查空目录失败: {err}")
        return
    if apply:
        try:
            path.rmdir()
        except OSError as err:
            stats.errors.append(f"{path}: 删除空目录失败: {err}")
            return
    stats.empty_dirs_removed += 1


def migrate_forward_root(user_data: Path, stats: MigrationStats, apply: bool, prune_empty: bool) -> None:
    """单会话正向迁移：结果文件 → tool-results/，项目链接 → 固定 project。"""
    system_root = user_data / "workspace" / SYSTEM_DIR_NAME
    legacy_results = system_root / TOOL_RESULT_DIR_NAME
    target_results = user_data / TOOL_RESULTS_DIR_NAME
    project_links = _legacy_project_links(system_root)
    has_new_link = (user_data / PROJECT_DIR_NAME).is_symlink()

    stats.result_files_moved += _move_plain_files(legacy_results, target_results, stats, apply)
    extra_links = project_links
    if project_links and not has_new_link:
        source_link = project_links[0]
        extra_links = project_links[1:]
        if not source_link.exists():
            stats.skipped_links.append(f"{source_link}: 项目符号链接目标不存在，跳过")
        else:
            target_root = source_link.resolve()
            if apply:
                try:
                    prepare_project_mount(user_data, target_root, target_root.name)
                    stats.project_links_moved += 1
                except (OSError, ValueError) as err:
                    stats.errors.append(f"{source_link}: 重建项目映射失败: {err}")
            else:
                stats.project_links_moved += 1
    for extra_link in extra_links:
        stats.skipped_links.append(f"{extra_link}: 未处理的额外符号链接（仅迁移主项目映射）")

    if prune_empty:
        _remove_empty_dir(legacy_results, stats, apply)
        _remove_empty_dir(system_root, stats, apply)


def migrate_rollback_root(user_data: Path, stats: MigrationStats, apply: bool) -> None:
    """单会话回迁：tool-results/ 文件搬回原目录，project 链接还原为原项目目录名链接。"""
    new_results = user_data / TOOL_RESULTS_DIR_NAME
    system_root = user_data / "workspace" / SYSTEM_DIR_NAME
    legacy_results = system_root / TOOL_RESULT_DIR_NAME

    stats.result_files_moved += _move_plain_files(new_results, legacy_results, stats, apply)
    fixed_link = user_data / PROJECT_DIR_NAME
    if fixed_link.is_symlink():
        try:
            source_root = fixed_link.resolve(strict=True)
        except OSError as err:
            stats.errors.append(f"{fixed_link}: 项目链接目标不可访问: {err}")
            return
        target_link = system_root / source_root.name
        if target_link.exists() or target_link.is_symlink():
            stats.conflicts.append(f"{target_link}: 目标链接已存在，跳过回滚链接")
        else:
            if apply:
                try:
                    system_root.mkdir(parents=True, exist_ok=True)
                    fixed_link.unlink()
                    os.symlink(source_root, target_link, target_is_directory=True)
                except OSError as err:
                    stats.errors.append(f"{fixed_link}: 回滚项目链接失败: {err}")
                    return
            stats.project_links_moved += 1


def run_migration(
    chat_data_home: Path,
    *,
    direction: str = "forward",
    apply: bool = False,
    prune_empty: bool = False,
) -> MigrationStats:
    """遍历共享根下所有会话工作区执行迁移或回迁，返回统计结果。"""
    stats = MigrationStats(direction=direction, apply=apply)
    for user_data in _iter_user_data_roots(chat_data_home / "threads"):
        stats.user_data_scanned += 1
        system_root = user_data / "workspace" / SYSTEM_DIR_NAME
        has_legacy = system_root.is_dir() or (user_data / PROJECT_DIR_NAME).is_symlink()
        if direction == "forward" and not has_legacy:
            continue
        if (
            direction == "rollback"
            and not (user_data / PROJECT_DIR_NAME).is_symlink()
            and not (user_data / TOOL_RESULTS_DIR_NAME).exists()
        ):
            continue
        stats.user_data_affected += 1
        if direction == "forward":
            migrate_forward_root(user_data, stats, apply, prune_empty)
        else:
            migrate_rollback_root(user_data, stats, apply)
    return stats


def main(argv: list[str] | None = None) -> int:
    # 延迟到 main 内加载环境配置并解析 CHAT_DATA_HOME：import 本模块做单测时不得向 os.environ 写入真实配置。
    load_runtime_env(SERVER_DIR)
    from utils.storage_paths import CHAT_DATA_HOME  # noqa: E402

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--chat-data-home", default=str(CHAT_DATA_HOME), help="CHAT_DATA_HOME 路径（默认取环境配置）")
    parser.add_argument("--direction", choices=("forward", "rollback"), default="forward")
    parser.add_argument("--apply", action="store_true", help="实际执行；不传仅 dry-run 预览统计")
    parser.add_argument("--prune-empty-system", action="store_true", help="迁移后清理空的 .system / tool-result 目录")
    parser.add_argument("--report", default="", help="可选：把迁移统计 JSON 写入指定文件")
    args = parser.parse_args(argv)

    home = Path(args.chat_data_home).expanduser().resolve()
    threads_root = home / "threads"
    if not threads_root.is_dir():
        print(f"错误：threads 目录不存在: {threads_root}", file=sys.stderr)
        return 2
    if args.direction == "rollback" and args.prune_empty_system:
        print("错误：--prune-empty-system 仅适用于 forward 迁移", file=sys.stderr)
        return 2

    stats = run_migration(
        home,
        direction=args.direction,
        apply=args.apply,
        prune_empty=args.prune_empty_system,
    )
    summary = json.dumps(stats.to_dict(), ensure_ascii=False, indent=2)
    print(summary)
    if args.report:
        report_path = Path(args.report).expanduser()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(summary + "\n", encoding="utf-8")
    return 1 if stats.errors else 0


__all__ = ["MigrationStats", "run_migration"]


if __name__ == "__main__":
    raise SystemExit(main())
