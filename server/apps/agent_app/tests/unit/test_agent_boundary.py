"""Agent 内核边界约束。

- ``agent_app`` 不得依赖任何 ``chat_data_app`` 实现，也不得依赖 server 组合根（``bootstrap`` / ``routes``）。
- ``chat_data_app`` 生产代码不得依赖 ``agent_app`` 或 ``ontology_app``，也不得反向依赖组合根。
- ``ontology_app`` 生产代码不得依赖 ``agent_app`` 或 ``chat_data_app``。
- ``agent_app/context`` 不得依赖业务面（semantic/sql_run/dashboard/datasource/daos）。
- 公共目录 ``server/utils`` 不得反向依赖任一 app 层（两端共享能力只放公共目录）。
"""

import ast
import re
from pathlib import Path

APPS_DIR = Path(__file__).resolve().parents[3]
AGENT_DIR = APPS_DIR / "agent_app"
CHAT_DATA_DIR = APPS_DIR / "chat_data_app"
ONTOLOGY_DIR = APPS_DIR / "ontology_app"
CONTEXT_DIR = AGENT_DIR / "agent_core" / "context"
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


def _source_import_violations(root: Path, path: Path, text: str, forbidden_module: str) -> list[str]:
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
        if any(forbidden_module in module.split(".") for module in modules):
            violations.append(f"{path.relative_to(root)}:{node.lineno}")
    return violations


def _import_violations(root: Path, forbidden_module: str, *, skip_tests: bool = False) -> list[str]:
    violations = []
    for path, text in _python_sources(root):
        if skip_tests and "tests" in path.relative_to(root).parts:
            continue
        violations.extend(_source_import_violations(root, path, text, forbidden_module))
    return violations


def test_agent_app_has_no_chat_data_app_dependencies():
    violations = _import_violations(AGENT_DIR, "chat_data_app")
    assert violations == [], f"agent_app 不得依赖 chat_data_app: {violations}"


def test_ontology_app_production_code_has_no_chat_data_app_dependencies():
    violations = _import_violations(ONTOLOGY_DIR, "chat_data_app", skip_tests=True)
    assert violations == [], f"ontology_app 生产代码不得依赖 chat_data_app: {violations}"


def test_ontology_app_production_code_has_no_agent_app_dependencies():
    violations = _import_violations(ONTOLOGY_DIR, "agent_app", skip_tests=True)
    assert violations == [], f"ontology_app 生产代码不得依赖 agent_app: {violations}"


def test_chat_data_app_production_code_has_no_ontology_app_dependencies():
    violations = _import_violations(CHAT_DATA_DIR, "ontology_app", skip_tests=True)
    assert violations == [], f"chat_data_app 生产代码不得依赖 ontology_app: {violations}"


def test_chat_data_app_production_code_has_no_agent_app_dependencies():
    """两侧应用不得互相调用：业务域生产代码只依赖公共层与组合根，不 import agent_app。

    测试目录允许 import 智能体域以验证其行为；门禁只约束会随生产包发布的源码。
    """
    violations = _import_violations(CHAT_DATA_DIR, "agent_app", skip_tests=True)
    assert violations == [], f"chat_data_app 生产代码不得依赖 agent_app: {violations}"


def _composition_root_violations(root: Path, *, skip_tests: bool = False) -> list[str]:
    """组合根是顶层模块 ``bootstrap`` / ``routes``，只按顶层段匹配，避免误伤正常子模块名。"""
    violations = []
    for path, text in _python_sources(root):
        if skip_tests and "tests" in path.relative_to(root).parts:
            continue
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or "", *(alias.name for alias in node.names)]
            else:
                continue
            if any(module.split(".")[0] in {"bootstrap", "routes"} for module in modules):
                violations.append(f"{path.relative_to(root)}:{node.lineno}")
    return violations


def test_agent_app_does_not_depend_on_server_composition_root():
    violations = _composition_root_violations(AGENT_DIR)
    assert violations == [], f"agent_app 不得依赖组合根 bootstrap/routes: {violations}"


def test_chat_data_app_production_code_does_not_depend_on_server_composition_root():
    """组合根单向依赖两侧；业务域生产代码不得反向 import 组合根（测试夹具除外）。"""
    violations = _composition_root_violations(CHAT_DATA_DIR, skip_tests=True)
    assert violations == [], f"chat_data_app 生产代码不得依赖组合根 bootstrap/routes: {violations}"


def test_ontology_app_production_code_does_not_depend_on_server_composition_root():
    violations = _composition_root_violations(ONTOLOGY_DIR, skip_tests=True)
    assert violations == [], f"ontology_app 生产代码不得依赖组合根 bootstrap/routes: {violations}"


def test_boundary_rule_detects_apps_prefixed_imports():
    """守护规则自身必须能识别本仓真实的 import 形式，避免假绿。"""
    path = AGENT_DIR / "boundary_probe.py"
    for source in (
        "from apps.chat_data_app.services import project_service",
        "import apps.chat_data_app",
        "from apps import chat_data_app",
    ):
        assert _source_import_violations(AGENT_DIR, path, source, "chat_data_app"), source
    assert not _source_import_violations(
        AGENT_DIR, path, "from apps.agent_app.agent_core.runtime import load", "chat_data_app"
    )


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
        # 公共目录被所有层共享，不得反向依赖任一 app 层或组合根。
        if any(module.split(".")[0] in {"apps", "bootstrap", "routes"} for module in modules):
            violations.append(f"{path.relative_to(UTILS_DIR)}:{node.lineno}")
    return violations


def test_shared_utils_stays_independent_of_app_layers():
    """公共目录 server/utils 被两端共享，不得反向依赖 agent_app / chat_data_app。"""
    violations = []
    for path, text in _python_sources(UTILS_DIR):
        violations.extend(_app_layer_import_violations(path, text))
    assert violations == [], f"server/utils 不得依赖 app 层: {violations}"
