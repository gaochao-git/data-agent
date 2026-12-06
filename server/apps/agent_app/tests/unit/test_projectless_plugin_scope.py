"""普通对话没有项目时不得加载项目插件 MCP。"""

from apps.agent_app.agent_core import data_agent


def test_projectless_agent_disables_implicit_plugin_mcp_loading():
    assert (
        data_agent._project_mcp_server_ids(
            None,
            username="用户一",
            spec_server_ids=None,
        )
        == frozenset()
    )


def test_projectless_agent_keeps_explicit_system_mcp_allowlist():
    assert data_agent._project_mcp_server_ids(
        None,
        username="用户一",
        spec_server_ids=frozenset({"system-search"}),
    ) == frozenset({"system-search"})
