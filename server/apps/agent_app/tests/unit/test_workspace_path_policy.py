import pytest

from apps.agent_app.agent_core.workspace.workspace_path_policy import WORKSPACE_PATH_POLICY


def test_policy_accepts_only_canonical_forms_and_classifies_special_paths():
    workspace = WORKSPACE_PATH_POLICY.parse("/mnt/user-data/workspace/.system/支付领域本体/ontology/order.yaml")
    tool_result = WORKSPACE_PATH_POLICY.parse("/mnt/user-data/workspace/.system/tool-result/result.json")
    uploads = WORKSPACE_PATH_POLICY.parse("/mnt/user-data/uploads/source.csv")
    skill = WORKSPACE_PATH_POLICY.parse("/mnt/skills/officecli/SKILL.md")

    assert workspace.normalized == "workspace/.system/支付领域本体/ontology/order.yaml"
    assert workspace.is_system_root is True
    assert tool_result.is_tool_result is True
    assert tool_result.is_system_result is True
    assert uploads.kind == "uploads"
    assert skill.is_skill is True
    assert WORKSPACE_PATH_POLICY.to_sandbox_path(workspace) == (
        "/mnt/user-data/workspace/.system/支付领域本体/ontology/order.yaml"
    )
    assert WORKSPACE_PATH_POLICY.to_sandbox_path(skill) == ("/mnt/skills/officecli/SKILL.md")


@pytest.mark.parametrize(
    "path",
    [
        "../secret.txt",
        "/etc/passwd",
        "workspace/../secret.txt",
        "workspace\\x00bad.txt",
        # 严进：裸别名、相对形式、./ 前缀不再是合法输入。
        "/workspace/a.txt",
        "/outputs/a.txt",
        "/uploads/a.txt",
        "workspace/a.txt",
        "outputs/a.txt",
        "uploads/a.txt",
        "./workspace/a.txt",
    ],
)
def test_policy_rejects_escape_and_non_canonical_paths(path):
    with pytest.raises(ValueError):
        WORKSPACE_PATH_POLICY.parse(path)


@pytest.mark.parametrize(
    "path",
    ["../secret.txt", "/etc/passwd", "workspace/../secret.txt", "workspace\\x00bad.txt"],
)
def test_policy_error_messages_name_the_canonical_prefix(path):
    with pytest.raises(ValueError, match="/mnt/user-data/"):
        WORKSPACE_PATH_POLICY.parse(path)


def test_policy_keeps_special_directory_write_rules_in_one_place():
    tool_result = WORKSPACE_PATH_POLICY.parse("/mnt/user-data/workspace/.system/tool-result/result.json")
    project_file = WORKSPACE_PATH_POLICY.parse("/mnt/user-data/workspace/.system/支付领域本体/ontology/order.yaml")
    upload = WORKSPACE_PATH_POLICY.parse("/mnt/user-data/uploads/source.csv")

    with pytest.raises(ValueError, match="workspace/.system"):
        WORKSPACE_PATH_POLICY.assert_writable(tool_result)
    with pytest.raises(ValueError, match="workspace/.system"):
        WORKSPACE_PATH_POLICY.assert_writable(project_file)
    with pytest.raises(ValueError, match="只允许写入"):
        WORKSPACE_PATH_POLICY.assert_writable(upload)


@pytest.mark.parametrize(
    "path",
    [
        "/mnt/user-data/workspace\\..\\secret.txt",
        "/mnt/user-data/workspace%5csecret.txt",
    ],
)
def test_policy_rejects_backslash_separators(path):
    with pytest.raises(ValueError, match="反斜杠"):
        WORKSPACE_PATH_POLICY.parse(path)


@pytest.mark.parametrize(
    "path",
    [
        "/mnt/user-data/workspace/",
        "/mnt/user-data/workspace//a.txt",
        "/mnt/user-data/workspace/./a.txt",
        "/mnt/skills/demo/",
        "/mnt/skills//demo",
        "/mnt/skills/demo/./SKILL.md",
    ],
)
def test_policy_rejects_non_canonical_segments(path):
    with pytest.raises(ValueError):
        WORKSPACE_PATH_POLICY.parse(path)
