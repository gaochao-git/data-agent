"""Query capability is isolated in the chatdata-query plugin."""

from pathlib import Path

from apps.agent_app.plugins.manifest import load_plugin_manifest
from utils.skill_paths import system_skills_source_root

REPO_ROOT = Path(__file__).resolve().parents[5]
QUERY_PLUGIN_DIR = REPO_ROOT / "plugins" / "chatdata-query"


def test_data_analyzing_is_not_a_system_skill():
    system_skills = system_skills_source_root()
    assert not (system_skills / "data-analyzing").exists()
    assert (QUERY_PLUGIN_DIR / "skills" / "data-analyzing" / "SKILL.md").is_file()


def test_query_plugin_manifest_declares_required_mcp_and_five_tools(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL", "http://127.0.0.1:3003/mcp")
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
        "semantic_model_check",
    }
    assert all(policy["required_skills"] == ["data-analyzing"] for policy in server["tools"].values())
