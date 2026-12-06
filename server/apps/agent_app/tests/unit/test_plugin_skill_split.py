"""Semantic and ontology query capabilities are independent plugins."""

from pathlib import Path

from apps.agent_app.agent_core.plugins.manifest import load_plugin_manifest
from utils.skill_paths import system_skills_source_root

REPO_ROOT = Path(__file__).resolve().parents[5]
SEMANTIC_PLUGIN_DIR = REPO_ROOT / "plugins" / "semantic-query"
DASHBOARD_PLUGIN_DIR = REPO_ROOT / "plugins" / "dashboard-builder"
FAULT_ANALYSIS_PLUGIN_DIR = REPO_ROOT / "plugins" / "fault-analysis"
ONTOLOGY_PLUGIN_DIR = REPO_ROOT / "plugins" / "ontology-query"
DASHBOARD_SKILL_DIR = DASHBOARD_PLUGIN_DIR / "skills" / "dashboard-builder"


def test_semantic_query_is_not_a_system_skill():
    system_skills = system_skills_source_root()
    assert not (system_skills / "semantic-query").exists()
    assert not (system_skills / "dashboard-builder").exists()
    assert (SEMANTIC_PLUGIN_DIR / "skills" / "semantic-query" / "SKILL.md").is_file()
    assert (DASHBOARD_SKILL_DIR / "SKILL.md").is_file()
    assert not (SEMANTIC_PLUGIN_DIR / "skills" / "dashboard-builder").exists()
    assert not (SEMANTIC_PLUGIN_DIR / "skills" / "semantic-query" / "references" / "dashboard").exists()
    assert not (SEMANTIC_PLUGIN_DIR / "skills" / "semantic-query" / "assets" / "dashboard").exists()


def test_semantic_plugin_manifest_declares_required_mcp_and_four_tools():
    manifest = load_plugin_manifest(SEMANTIC_PLUGIN_DIR)

    assert manifest.name == "semantic-query"
    assert manifest.skills == ("semantic-query",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["url"] == "http://127.0.0.1:5001/mcp/semantic"
    assert server["required"] is True
    assert server["id"] == "semantic"
    assert set(server["tools"]) == {
        "mcp_semantic_list_datasources",
        "mcp_semantic_list_targets",
        "mcp_semantic_query_dsl",
        "mcp_semantic_query_sql",
        "mcp_semantic_help",
    }
    query_tool_names = {
        "mcp_semantic_list_datasources",
        "mcp_semantic_list_targets",
        "mcp_semantic_query_dsl",
        "mcp_semantic_query_sql",
        "mcp_semantic_help",
    }
    assert all(server["tools"][name]["required_skills"] == ["semantic-query"] for name in query_tool_names)


def test_dashboard_plugin_manifest_declares_required_mcp_and_tool():
    manifest = load_plugin_manifest(DASHBOARD_PLUGIN_DIR)

    assert manifest.name == "dashboard-builder"
    assert manifest.skills == ("dashboard-builder",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["url"] == "http://127.0.0.1:5001/mcp/dashboard"
    assert server["required"] is True
    assert server["id"] == "dashboard"
    assert set(server["tools"]) == {"mcp_dashboard_list_datasources", "mcp_dashboard_validate"}
    assert server["tools"]["mcp_dashboard_validate"]["required_skills"] == ["dashboard-builder"]


def test_ontology_plugin_manifest_declares_required_mcp_and_five_tools():
    manifest = load_plugin_manifest(ONTOLOGY_PLUGIN_DIR)

    assert manifest.name == "ontology-query"
    assert manifest.skills == ("ontology-query",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["url"] == "http://127.0.0.1:5001/mcp/ontology"
    assert server["required"] is True
    assert server["id"] == "ontology"
    assert set(server["tools"]) == {
        "mcp_ontology_list_datasources",
        "mcp_ontology_list_targets",
        "mcp_ontology_query_dsl",
        "mcp_ontology_query_sql",
        "mcp_ontology_object_detail",
        "mcp_ontology_help",
    }
    assert all(tool["required_skills"] == ["ontology-query"] for tool in server["tools"].values())
    assert "list_action_types" not in server["tools"]


def test_ontology_skill_reads_project_ontology_files():
    skill_dir = ONTOLOGY_PLUGIN_DIR / "skills" / "ontology-query"
    docs = [skill_dir / "SKILL.md", *(skill_dir / "references").glob("*.md")]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in docs)

    assert "_catalog.yaml" in combined
    assert "object_types/<object_type>.yaml" in combined
    assert "tables/<physical_table>.yaml" in combined
    assert "relation_types.yaml" in combined
    assert "mcp_ontology_query_dsl" in combined
    assert "mcp_ontology_query_sql" in combined
    assert "mcp_ontology_object_detail" in combined
    assert "mcp_chatdata_ontology" not in combined
    assert "list_action_types" not in combined


def test_fault_analysis_plugin_declares_authenticated_servers():
    manifest = load_plugin_manifest(FAULT_ANALYSIS_PLUGIN_DIR)

    assert [server["id"] for server in manifest.mcp_servers] == ["fault-db", "fault-ssh"]


def test_dashboard_skill_commands_use_runtime_paths_and_mcp_tool_names():
    skill_docs = [
        DASHBOARD_SKILL_DIR / "SKILL.md",
        DASHBOARD_SKILL_DIR / "references" / "workflow.md",
        DASHBOARD_SKILL_DIR / "references" / "guide.md",
    ]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in skill_docs)

    assert 'file_write(file_path="workspace/' not in combined
    assert 'file_move(source_path="workspace/' not in combined
    assert "`validate_dashboard`" not in combined
    assert "`validate_dsl`" not in combined
    assert "mcp_dashboard_validate" in combined
    for example_path in (DASHBOARD_SKILL_DIR / "assets" / "examples").glob("*.json"):
        example = example_path.read_text(encoding="utf-8")
        assert '"semantic_config_id"' not in example
        assert '"dsl"' not in example
        assert '"sql"' in example
