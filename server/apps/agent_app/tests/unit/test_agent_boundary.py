"""Agent 内核边界约束。

- ``agent_app`` 不得依赖任何 ``chat_data_app`` 实现。
- ``agent_app/context`` 不得依赖业务面（semantic/sql_run/dashboard/datasource/daos）。
"""

import ast
import re
from pathlib import Path

APPS_DIR = Path(__file__).resolve().parents[3]
AGENT_DIR = APPS_DIR / "agent_app"
CONTEXT_DIR = AGENT_DIR / "context"

# agent_app/context 禁止出现的业务面标记
CONTEXT_FORBIDDEN_MARKERS = (
    "services.semantic",
    "services.sql_run",
    "services.dashboard",
    "services.datasource",
    "daos.",
)

_IMPORT_LINE_RE = re.compile(r"^\s*(from|import)\s", re.MULTILINE)


def _python_sources(root: Path):
    if not root.exists():
        return
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        yield path, path.read_text(encoding="utf-8")


def test_context_subsystem_has_no_business_plane_deps():
    violations = []
    for path, text in _python_sources(CONTEXT_DIR):
        for marker in CONTEXT_FORBIDDEN_MARKERS:
            if marker in text:
                violations.append(f"{path.relative_to(AGENT_DIR)}: {marker}")
    assert violations == [], f"context 子系统出现业务面依赖: {violations}"


def test_agent_app_has_no_chat_data_app_dependencies():
    violations = []
    for path, text in _python_sources(AGENT_DIR):
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or "", *(alias.name for alias in node.names)]
            else:
                continue
            if any(module.split(".", 1)[0] == "chat_data_app" for module in modules):
                violations.append(f"{path.relative_to(AGENT_DIR)}:{node.lineno}")
    assert violations == [], f"agent_app 不得依赖 chat_data_app: {violations}"
