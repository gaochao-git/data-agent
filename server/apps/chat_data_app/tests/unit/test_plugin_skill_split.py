"""Query and dashboard capabilities are independent plugins."""

from pathlib import Path

from apps.agent_app.plugins.manifest import load_plugin_manifest
from utils.skill_paths import system_skills_source_root

REPO_ROOT = Path(__file__).resolve().parents[5]
QUERY_PLUGIN_DIR = REPO_ROOT / "plugins" / "chatdata-query"
DASHBOARD_PLUGIN_DIR = REPO_ROOT / "plugins" / "dashboard-builder"
FAULT_ANALYSIS_PLUGIN_DIR = REPO_ROOT / "plugins" / "fault-analysis"
ONTOLOGY_PLUGIN_DIR = REPO_ROOT / "plugins" / "ontology-query"
CHATDATA_ONTOLOGY_PLUGIN_DIR = REPO_ROOT / "plugins" / "chatdata-ontology"
DASHBOARD_SKILL_DIR = DASHBOARD_PLUGIN_DIR / "skills" / "dashboard-builder"


def test_data_analyzing_is_not_a_system_skill():
    system_skills = system_skills_source_root()
    assert not (system_skills / "data-analyzing").exists()
    assert not (system_skills / "dashboard-builder").exists()
    assert (QUERY_PLUGIN_DIR / "skills" / "data-analyzing" / "SKILL.md").is_file()
    assert (DASHBOARD_SKILL_DIR / "SKILL.md").is_file()
    assert not (QUERY_PLUGIN_DIR / "skills" / "dashboard-builder").exists()
    assert not (QUERY_PLUGIN_DIR / "skills" / "data-analyzing" / "references" / "dashboard").exists()
    assert not (QUERY_PLUGIN_DIR / "skills" / "data-analyzing" / "assets" / "dashboard").exists()


def test_query_plugin_manifest_declares_required_mcp_and_three_tools():
    manifest = load_plugin_manifest(QUERY_PLUGIN_DIR)

    assert manifest.name == "chatdata-query"
    assert manifest.skills == ("data-analyzing",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["url"] == "http://127.0.0.1:3004/mcp"
    assert server["required"] is True
    assert server["id"] == "chatdata"
    assert set(server["tools"]) == {
        "query_list_targets",
        "query_compile",
        "query_execute",
    }
    query_tool_names = {"query_list_targets", "query_compile", "query_execute"}
    assert all(server["tools"][name]["required_skills"] == ["data-analyzing"] for name in query_tool_names)


def test_dashboard_plugin_manifest_declares_required_mcp_and_tool():
    manifest = load_plugin_manifest(DASHBOARD_PLUGIN_DIR)

    assert manifest.name == "dashboard-builder"
    assert manifest.skills == ("dashboard-builder",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["url"] == "http://127.0.0.1:3006/mcp"
    assert server["required"] is True
    assert server["id"] == "dashboard"
    assert set(server["tools"]) == {"validate"}
    assert server["tools"]["validate"]["required_skills"] == ["dashboard-builder"]


def test_ontology_plugin_manifest_declares_required_mcp_and_four_tools():
    manifest = load_plugin_manifest(ONTOLOGY_PLUGIN_DIR)

    assert manifest.name == "ontology-query"
    assert manifest.skills == ("ontology-query",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["url"] == "http://127.0.0.1:3005/mcp"
    assert server["required"] is True
    assert server["id"] == "ontology"
    assert set(server["tools"]) == {
        "ontology_help",
        "ontology_list_tables",
        "ontology_describe_table",
        "ontology_query",
    }


def test_chatdata_ontology_plugin_declares_independent_skill_and_mcp():
    manifest = load_plugin_manifest(CHATDATA_ONTOLOGY_PLUGIN_DIR)

    assert manifest.name == "chatdata-ontology"
    assert manifest.skills == ("chatdata-ontology",)
    assert len(manifest.mcp_servers) == 1
    server = manifest.mcp_servers[0]
    assert server["id"] == "chatdata_ontology"
    assert server["url"] == "http://127.0.0.1:3007/mcp"
    assert server["required"] is True
    assert set(server["tools"]) == {
        "help",
        "catalog",
        "relations",
        "object_detail",
        "object_dsl",
        "targets",
        "list_action_types",
    }
    assert all(tool["required_skills"] == ["chatdata-ontology"] for tool in server["tools"].values())


def test_chatdata_ontology_skill_is_decoupled_from_project_files():
    skill_dir = CHATDATA_ONTOLOGY_PLUGIN_DIR / "skills" / "chatdata-ontology"
    docs = [skill_dir / "SKILL.md", *(skill_dir / "references").glob("*.md")]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in docs)

    assert "mcp_chatdata_ontology_catalog" in combined
    assert "mcp_chatdata_ontology_object_dsl" in combined
    assert "mcp_chatdata_ontology_ontology_query" not in combined
    assert "ontology/_catalog.yaml" not in combined
    assert "file_read" not in combined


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
