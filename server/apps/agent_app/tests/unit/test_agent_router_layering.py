"""Agent HTTP 入口层依赖方向守卫。

routers 是入站适配器，只能依赖内核与领域服务；内核、服务、后台管理不得反向依赖 routers。
"""

from __future__ import annotations

import ast
from pathlib import Path

AGENT_APP_ROOT = Path(__file__).resolve().parents[2]
ROUTERS_PACKAGE = "apps.agent_app.routers"
NON_ROUTER_PACKAGES = ("agent_core", "agent_service", "agent_admin")


def _imported_modules(path: Path) -> set[str]:
    """收集文件内 import 的模块名（含 from-import 的模块部分）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_non_router_packages_do_not_import_routers() -> None:
    offenders: list[str] = []
    for package in NON_ROUTER_PACKAGES:
        for path in (AGENT_APP_ROOT / package).rglob("*.py"):
            for module in _imported_modules(path):
                if module == ROUTERS_PACKAGE or module.startswith(f"{ROUTERS_PACKAGE}."):
                    offenders.append(f"{path.relative_to(AGENT_APP_ROOT)} -> {module}")
    assert not offenders, "domain/core 不得反向依赖 HTTP 入口层:\n" + "\n".join(offenders)
