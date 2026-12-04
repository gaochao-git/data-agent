"""Query stays plugin-scoped; dashboard building is a system skill."""

from pathlib import Path

from apps.agent_app.plugins.manifest import load_plugin_manifest
from utils.skill_paths import system_skills_source_root

REPO_ROOT = Path(__file__).resolve().parents[5]
QUERY_PLUGIN_DIR = REPO_ROOT / "plugins" / "chatdata-query"


def test_data_analyzing_is_not_a_system_skill():
    system_skills = system_skills_source_root()
    assert not (system_skills / "data-analyzing").exists()
    assert (QUERY_PLUGIN_DIR / "skills" / "data-analyzing" / "SKILL.md").is_file()
    assert (system_skills / "dashboard-builder" / "SKILL.md").is_file()
    assert not (QUERY_PLUGIN_DIR / "skills" / "dashboard-builder").exists()
    assert not (QUERY_PLUGIN_DIR / "skills" / "data-analyzing" / "references" / "dashboard").exists()
    assert not (QUERY_PLUGIN_DIR / "skills" / "data-analyzing" / "assets" / "dashboard").exists()


def test_query_plugin_manifest_declares_required_mcp_and_four_tools(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL", "http://127.0.0.1:3004/mcp")
    monkeypatch.setenv("CHAT_DATA_PLUGIN_CHATDATA_QUERY_AUTH_TOKEN", "test-token")

    manifest = load_plugin_manifest(QUERY_PLUGIN_DIR)

    assert manifest.name == "chatdata-query"
    assert manifest.skills == ("data-analyzing",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["required"] is True
    assert set(server["tools"]) == {
        "query_list_targets",
        "query_compile",
        "query_execute",
        "dashboard_validate",
    }
    assert server["tools"]["dashboard_validate"]["required_skills"] == ["dashboard-builder"]
    query_tool_names = {"query_list_targets", "query_compile", "query_execute"}
    assert all(server["tools"][name]["required_skills"] == ["data-analyzing"] for name in query_tool_names)
