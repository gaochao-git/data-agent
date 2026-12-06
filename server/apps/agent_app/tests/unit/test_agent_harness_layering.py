"""Agent harness 子包依赖棘轮：只允许现有边，禁止新增反向依赖。

当前仍有历史包级环（mcp/plugins、workspace/skills 等），先以基线锁住；
``middleware -> run`` 已通过 InboxPort 断开，不允许回流。
"""

from __future__ import annotations

import ast
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[3] / "agent_app" / "agent_core"

# 当前基线：允许存在的包级依赖边（只许减少，不许新增）。
KNOWN_EDGES = {
    ("(root)", "contracts"),
    ("(root)", "context"),
    ("(root)", "mcp"),
    ("(root)", "middleware"),
    ("(root)", "plugins"),
    ("(root)", "prompts"),
    ("(root)", "skills"),
    ("(root)", "tools"),
    ("(root)", "workspace"),
    # 对话应用层承载一轮对话的运行准备与历史收口，组合 harness 各实现包，
    # 业务持久化只经 contracts 端口；反向禁止 conversation ← 其它实现包。
    ("conversation", "context"),
    ("conversation", "contracts"),
    ("conversation", "middleware"),
    ("conversation", "run"),
    ("conversation", "skills"),
    ("conversation", "streaming"),
    ("conversation", "workspace"),
    ("mcp", "contracts"),
    ("middleware", "context"),
    ("middleware", "contracts"),
    ("middleware", "mcp"),
    ("middleware", "prompts"),
    ("middleware", "streaming"),
    ("middleware", "tools"),
    ("middleware", "workspace"),
    ("plugins", "contracts"),
    ("plugins", "mcp"),
    ("run", "contracts"),
    ("run", "streaming"),
    ("skills", "contracts"),
    # 流式事件只依赖纯 MCP 展示名端口，不直接持有 mcp 实现；方向 streaming→contracts
    # 为有意设计，禁止 streaming→mcp。
    ("streaming", "contracts"),
    # 运行技能源枚举包含插件提供的技能（skill_service._append_runtime_user_skill_source
    # 读取 plugins.loader 的启用清单）；方向 skills→plugins 为有意设计，反向禁止。
    ("skills", "plugins"),
    # 工具构建上下文携带通用业务上下文（BusinessContext），tools 只读取不解释；
    # contracts 为最底层纯类型，方向 tools→contracts 为有意设计。
    ("tools", "contracts"),
    ("tools", "workspace"),
    ("workspace", "contracts"),
}


def _agent_packages() -> set[str]:
    return {path.name for path in AGENT_DIR.iterdir() if path.is_dir() and path.name not in {"__pycache__", "tests"}}


def _imported_agent_packages(path: Path, package: str, packages: set[str]) -> set[str]:
    rel = path.relative_to(AGENT_DIR)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return set()
    imported: set[str] = set()
    for node in ast.walk(tree):
        modules: list[str] = []
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = list(rel.parts[:-1])
                up = node.level - 1
                if up:
                    base = base[:-up]
                if node.module:
                    base.extend(node.module.split("."))
                modules.append(".".join(base))
            elif node.module and node.module.startswith("apps.agent_app.agent_core"):
                modules.append(node.module.removeprefix("apps.agent_app.agent_core."))
        elif isinstance(node, ast.Import):
            modules.extend(
                alias.name.removeprefix("apps.agent_app.agent_core.")
                for alias in node.names
                if alias.name.startswith("apps.agent_app.agent_core.")
            )
        for module in modules:
            target = module.split(".")[0]
            if target in packages and target != package:
                imported.add(target)
    return imported


def _collect_edges() -> set[tuple[str, str]]:
    packages = _agent_packages()
    edges: set[tuple[str, str]] = set()
    for path in AGENT_DIR.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(AGENT_DIR)
        if rel.parts[0] == "tests":
            continue
        package = rel.parts[0] if len(rel.parts) > 1 else "(root)"
        edges.update((package, target) for target in _imported_agent_packages(path, package, packages))
    return edges


def test_harness_package_edges_do_not_grow():
    edges = _collect_edges()
    unexpected = edges - KNOWN_EDGES
    assert not unexpected, f"新增 harness 包级依赖，需要先补 layering 设计: {sorted(unexpected)}"
    assert ("middleware", "run") not in edges, "middleware 不允许反向依赖 run；应通过 contracts/InboxPort"


def test_contracts_layer_has_no_harness_implementation_dependencies():
    contracts_dir = AGENT_DIR / "contracts"
    packages = _agent_packages() - {"contracts"}
    for path in contracts_dir.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        assert not _imported_agent_packages(path, path.relative_to(AGENT_DIR).parts[0], packages), (
            f"contracts 只能放 Protocol/纯类型，不能依赖 harness 实现: {path}"
        )


def test_harness_package_graph_is_acyclic():
    graph: dict[str, set[str]] = {}
    for source, target in _collect_edges():
        graph.setdefault(source, set()).add(target)
        graph.setdefault(target, set())
    visiting: set[str] = set()
    visited: set[str] = set()

    def _visit(node: str) -> None:
        if node in visited:
            return
        assert node not in visiting, f"harness 包级依赖成环: {node}"
        visiting.add(node)
        for target in graph.get(node, set()):
            _visit(target)
        visiting.remove(node)
        visited.add(node)

    for node in sorted(graph):
        _visit(node)


def test_core_does_not_depend_on_service_or_admin():
    """agent_core 是底座：不得反向依赖应用服务层或后台管理层。"""
    forbidden = ("apps.agent_app.agent_service", "apps.agent_app.agent_admin")
    violations: list[str] = []
    for path in AGENT_DIR.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for marker in forbidden:
            if marker in text:
                violations.append(f"{path.relative_to(AGENT_DIR)}: {marker}")
    assert violations == [], f"agent_core 不得依赖 agent_service/agent_admin: {violations}"


def test_explicit_port_configuration_is_idempotent():
    from apps.agent_app.agent_core.contracts import mcp_display
    from apps.agent_app.agent_core.contracts.workspace_preview import get_workspace_preview_source
    from apps.agent_app.agent_core.port_config import configure_default_harness_ports

    configure_default_harness_ports()
    configure_default_harness_ports()
    assert get_workspace_preview_source() is not None
    assert mcp_display._provider is not None
