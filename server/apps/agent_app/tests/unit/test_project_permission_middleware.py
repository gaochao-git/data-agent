from types import SimpleNamespace

import pytest

from apps.agent_app.agent_core.middleware import project_permission


def _request(tool_name: str, *, project_id: str = "project-1", args=None):
    return SimpleNamespace(
        tool_call={"name": tool_name, "args": args or {}, "id": "call-1"},
        runtime=SimpleNamespace(
            context={
                "user_id": "u1",
                "operator_name": "用户一",
                "project_id": project_id,
                "project_name": "支付监管",
            }
        ),
    )


@pytest.mark.asyncio
async def test_project_permission_middleware_denies_membership_and_project_writes(monkeypatch):
    checked: list[tuple[str, str]] = []

    async def deny(project_id, *, user_name):
        checked.append((project_id, user_name))
        raise project_permission.ProjectAccessDeniedError("无权访问项目")

    monkeypatch.setattr(project_permission, "authorize_tool_call", deny)
    middleware = project_permission.create_project_permission_middleware()

    async def handler(_request):
        return "ok"

    denied = await middleware.awrap_tool_call(_request("bash_run_in_sandbox"), handler)
    assert denied.status == "error"
    assert "无权访问项目" in denied.content
    assert checked == [("project-1", "用户一")]

    project_write = await middleware.awrap_tool_call(
        _request(
            "file_write",
            args={"file_path": "/mnt/user-data/workspace/.system/支付监管/AGENTS.md"},
        ),
        handler,
    )
    assert project_write.status == "error"
    assert "只读上下文" in project_write.content
    assert len(checked) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "args"),
    [
        ("file_edit", {"file_path": "/mnt/user-data/workspace/.system/支付监管/AGENTS.md"}),
        (
            "file_transfer",
            {
                "operation": "move",
                "source_path": "/mnt/user-data/workspace/.system/支付监管/AGENTS.md",
                "destination_path": "/mnt/user-data/workspace/a.md",
            },
        ),
        (
            "file_transfer",
            {
                "operation": "copy",
                "source_path": "/mnt/user-data/workspace/a.md",
                "destination_path": "/mnt/user-data/workspace/.system/支付监管/a.md",
            },
        ),
        ("file_delete", {"path": "/mnt/user-data/workspace/.system/支付监管/AGENTS.md"}),
        ("file_mkdir", {"path": "/mnt/user-data/workspace/.system/支付监管/newdir"}),
    ],
)
async def test_project_permission_denies_all_project_write_argument_shapes(monkeypatch, tool_name, args):
    async def allow(*_args, **_kwargs):
        return None

    monkeypatch.setattr(project_permission, "authorize_tool_call", allow)
    middleware = project_permission.create_project_permission_middleware()

    async def handler(_request):
        raise AssertionError("命中项目写保护时不应继续执行工具")

    denied = await middleware.awrap_tool_call(_request(tool_name, args=args), handler)
    assert denied.status == "error"
    assert "只读上下文" in denied.content


@pytest.mark.asyncio
async def test_project_permission_middleware_is_noop_without_project(monkeypatch):
    async def should_not_run(*_args, **_kwargs):
        raise AssertionError("无项目上下文时不应查询项目权限")

    monkeypatch.setattr(project_permission, "authorize_tool_call", should_not_run)
    middleware = project_permission.create_project_permission_middleware()

    async def handler(_request):
        return "ok"

    assert await middleware.awrap_tool_call(_request("file_read", project_id=""), handler) == "ok"
