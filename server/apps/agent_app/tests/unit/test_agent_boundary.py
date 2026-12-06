"""Agent 内核边界约束。

- ``agent_app`` 不得依赖任何 ``chat_data_app`` 实现。
- ``agent_app/context`` 不得依赖业务面（semantic/sql_run/dashboard/datasource/daos）。
- 公共目录 ``server/utils`` 不得反向依赖任一 app 层（两端共享能力只放公共目录）。
"""

import ast
import re
from pathlib import Path

APPS_DIR = Path(__file__).resolve().parents[3]
AGENT_DIR = APPS_DIR / "agent_app"
CONTEXT_DIR = AGENT_DIR / "context"
UTILS_DIR = APPS_DIR.parent / "utils"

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


def _chat_data_app_import_violations(path: Path, text: str) -> list[str]:
    tree = ast.parse(text, filename=str(path))
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or "", *(alias.name for alias in node.names)]
        else:
            continue
        # 本仓导入形如 apps.chat_data_app...，只判顶层模块会漏掉反向依赖。
        if any("chat_data_app" in module.split(".") for module in modules):
            violations.append(f"{path.relative_to(AGENT_DIR)}:{node.lineno}")
    return violations


def test_agent_app_has_no_chat_data_app_dependencies():
    violations = []
    for path, text in _python_sources(AGENT_DIR):
        violations.extend(_chat_data_app_import_violations(path, text))
    assert violations == [], f"agent_app 不得依赖 chat_data_app: {violations}"


def test_boundary_rule_detects_apps_prefixed_imports():
    """守护规则自身必须能识别本仓真实的 import 形式，避免假绿。"""
    path = AGENT_DIR / "boundary_probe.py"
    for source in (
        "from apps.chat_data_app.services import project_service",
        "import apps.chat_data_app",
        "from apps import chat_data_app",
    ):
        assert _chat_data_app_import_violations(path, source), source
    assert not _chat_data_app_import_violations(path, "from apps.agent_app.runtime import load")


def _app_layer_import_violations(path: Path, text: str) -> list[str]:
    tree = ast.parse(text, filename=str(path))
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or "", *(alias.name for alias in node.names)]
        else:
            continue
        if any("apps" in module.split(".") for module in modules):
            violations.append(f"{path.relative_to(UTILS_DIR)}:{node.lineno}")
    return violations


def test_shared_utils_stays_independent_of_app_layers():
    """公共目录 server/utils 被两端共享，不得反向依赖 agent_app / chat_data_app。"""
    violations = []
    for path, text in _python_sources(UTILS_DIR):
        violations.extend(_app_layer_import_violations(path, text))
    assert violations == [], f"server/utils 不得依赖 app 层: {violations}"
