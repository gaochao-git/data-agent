"""共享运行目录清理：只清理技能快照构建遗留的临时目录。"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from utils.storage_paths import THREADS_DIR


def _is_old(path: Path, cutoff: float) -> bool:
    try:
        return path.stat().st_mtime < cutoff
    except OSError:
        return False


def cleanup_shared_runtime(
    *, max_age_seconds: float, now: float | None = None, dry_run: bool = False
) -> dict[str, list[str]]:
    """清理共享 runtime 中过期的技能构建临时目录，不删除用户技能快照。"""
    cutoff = (now if now is not None else time.time()) - max_age_seconds
    removed: dict[str, list[str]] = {"skill_tmp": []}
    for user_dir in THREADS_DIR.glob("*/runtime"):
        # 构建临时目录是 runtime/skills.building-* / skills.old-*，位于 skills 的兄弟层。
        for path in user_dir.iterdir():
            if path.name == "skills" or not path.is_dir():
                continue
            if ".building-" not in path.name and ".old-" not in path.name:
                continue
            if not _is_old(path, cutoff):
                continue
            removed["skill_tmp"].append(str(path))
            if not dry_run:
                shutil.rmtree(path, ignore_errors=True)
    return removed
