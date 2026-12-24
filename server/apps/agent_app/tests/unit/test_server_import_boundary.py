"""server-only checkout 的导入边界门禁。

内网 CI 只 checkout ``server/``；仓库根目录的 ``plugins/``、``mcp_servers/`` 等
不是 server 代码的依赖。server 的源码和测试都不能导入这些顶层模块，否则本地
完整仓库能通过、内网单测却在 collection 时直接失败。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[4]
REPO_ROOT = SERVER_ROOT.parent

# 这些目录在内网 server-only checkout 中不存在，但本地完整仓库可能在根目录。
# 固定列入是为了避免门禁只在完整仓库里才生效（内网缺目录时也应能识别违规导入）。
KNOWN_ROOT_ONLY_MODULES = frozenset(
    {
        "browser_click_test_runs",
        "chat_data",
        "docs",
        "mcp_servers",
        "plugins",
        "server",
    }
)


def _root_only_modules() -> frozenset[str]:
    """仓库根可作 Python 顶层模块名、但 server 自己也有同名模块的除外。"""
    server_tops = {path.stem if path.is_file() else path.name for path in SERVER_ROOT.iterdir()}
    repo_tops = {path.name for path in REPO_ROOT.iterdir() if path.name.isidentifier()}
    return frozenset((repo_tops | KNOWN_ROOT_ONLY_MODULES) - server_tops)


def _iter_imported_modules(path: Path) -> Iterator[tuple[str, int]]:
    """产出绝对 import、字面量 importlib.import_module/__import__ 的目标。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module, node.lineno
        elif isinstance(node, ast.Call) and node.args:
            func_name = ""
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            target = node.args[0]
            if (
                func_name in {"__import__", "import_module"}
                and isinstance(target, ast.Constant)
                and isinstance(target.value, str)
            ):
                yield target.value, node.lineno


def _violations(modules: frozenset[str]) -> list[str]:
    violations: list[str] = []
    for path in sorted(SERVER_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for module, line in _iter_imported_modules(path):
            root = module.split(".", 1)[0]
            if root in modules:
                violations.append(f"{path.relative_to(REPO_ROOT)}:{line} -> {module}")
    return violations


def test_import_detector_flags_root_only_modules(tmp_path):
    """自检：静态 import 与字面量动态 import 都必须被识别。"""
    sample = (
        "import mcp_servers.data_profiling_server.mcp_auth\n"
        "from plugins.fault_analysis import skill\n"
        "import importlib\n"
        "importlib.import_module('plugins.ontology_query')\n"
        "importlib.import_module(dynamic_name)\n"
    )
    path = tmp_path / "server-import-boundary-probe.py"
    path.write_text(sample, encoding="utf-8")
    found = [module for module, _line in _iter_imported_modules(path)]
    assert found == [
        "mcp_servers.data_profiling_server.mcp_auth",
        "plugins.fault_analysis",
        "importlib",
        "plugins.ontology_query",
    ]


def test_server_code_does_not_import_repo_root_only_modules():
    modules = _root_only_modules()
    violations = _violations(modules)
    assert violations == [], (
        "server 代码/测试导入了内网 server-only checkout 不存在的顶层模块，"
        "请把依赖/测试放到 server 内，别把仓库根目录加入 sys.path：\n" + "\n".join(violations)
    )
