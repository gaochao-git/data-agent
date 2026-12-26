"""SandboxWorkspaceBackend 测试：共享存储复用、bash 一次性沙箱与本地 office 能力。

全部通过 monkeypatch 替换 ``execution_sandbox`` 上下文，不访问真实 OpenSandbox。
"""

import asyncio
import shlex
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from apps.agent_app.agent_core.workspace import (
    workspace_local_backend as local_backend_mod,
)
from apps.agent_app.agent_core.workspace import (
    workspace_sandbox_backend as backend_mod,
)
from apps.agent_app.agent_core.workspace.runtime import (
    ConversationWorkspaceRuntime,
)
from apps.agent_app.agent_core.workspace.workspace_local_backend import LocalWorkspaceBackend
from apps.agent_app.agent_core.workspace.workspace_sandbox_backend import SandboxWorkspaceBackend
from utils.workspace_system_paths import project_virtual_root


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """建一个落在 CHAT_DATA_HOME 内的会话根，sandbox 后端与本地校验共享真源。"""
    monkeypatch.setattr(backend_mod, "CHAT_DATA_HOME", str(tmp_path), raising=False)
    monkeypatch.setattr(
        "apps.agent_app.agent_core.workspace.workspace_sandbox_api.CHAT_DATA_HOME",
        str(tmp_path),
    )
    monkeypatch.setattr(
        "apps.agent_app.agent_core.workspace.runtime.CHAT_DATA_HOME",
        str(tmp_path),
    )
    root = tmp_path / "threads" / "user_a" / "conv_a" / "user-data"
    for name in ("workspace", "outputs", "uploads", "workspace/.system/tool-result"):
        (root / name).mkdir(parents=True, exist_ok=True)
    runtime = ConversationWorkspaceRuntime(
        workspace_root=str(root),
        user_id="user_a",
        backend="sandbox",
    )
    return runtime, root


class FakeSandboxHandle:
    def __init__(self, *, exit_code=0, stdout="ok\n", stderr="", effect=None):
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.effect = effect
        self.commands = []
        self.sandbox_id = "sbx-test"

    async def run_command(self, *, command, timeout_seconds):
        self.commands.append((command, timeout_seconds))
        if self.effect is not None:
            self.effect(command)
        return self.exit_code, self.stdout, self.stderr


def _install_sandbox(monkeypatch, handle):
    opened = {"calls": 0, "closed": 0}

    @asynccontextmanager
    async def fake_execution_sandbox(_runtime):
        opened["calls"] += 1
        try:
            yield handle
        finally:
            opened["closed"] += 1

    monkeypatch.setattr(backend_mod, "execution_sandbox", fake_execution_sandbox)
    return opened


def test_sandbox_backend_inherits_local_file_operations(workspace):
    runtime, root = workspace
    assert isinstance(runtime.backend, SandboxWorkspaceBackend)
    assert isinstance(runtime.backend, LocalWorkspaceBackend)
    assert runtime.backend.name == "sandbox"

    asyncio.run(
        runtime.write_text_file(
            file_path="/mnt/user-data/workspace/hello.txt",
            content="hi",
            mode="overwrite",
        )
    )
    assert (root / "workspace" / "hello.txt").read_text(encoding="utf-8") == "hi"


def test_sandbox_workspace_operations_serialize(workspace, monkeypatch):
    """同轮并行 tool calls 的共享存储操作必须串行，避免读改写互相覆盖。"""
    runtime, _root = workspace
    original_replace = runtime.backend.replace_text_file
    active = 0
    peak = 0

    async def slow_replace(runtime_arg, *, file_path, old_content, new_content):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.02)
            return await original_replace(
                runtime_arg,
                file_path=file_path,
                old_content=old_content,
                new_content=new_content,
            )
        finally:
            active -= 1

    monkeypatch.setattr(runtime.backend, "replace_text_file", slow_replace)

    async def scenario():
        await runtime.write_text_file(file_path="/mnt/user-data/workspace/a.txt", content="a", mode="overwrite")
        await runtime.write_text_file(file_path="/mnt/user-data/workspace/b.txt", content="b", mode="overwrite")
        await asyncio.gather(
            runtime.replace_text_file(file_path="/mnt/user-data/workspace/a.txt", old_content="a", new_content="A"),
            runtime.replace_text_file(file_path="/mnt/user-data/workspace/b.txt", old_content="b", new_content="B"),
        )

    asyncio.run(scenario())
    assert peak == 1
    assert (Path(runtime.workspace_root) / "workspace" / "a.txt").read_text() == "A"
    assert (Path(runtime.workspace_root) / "workspace" / "b.txt").read_text() == "B"


def test_run_bash_executes_once_and_reports_host_changed_files(workspace, monkeypatch):
    runtime, root = workspace

    def effect(_command):
        (root / "workspace" / "new.txt").write_text("made", encoding="utf-8")

    handle = FakeSandboxHandle(stdout="done\n", effect=effect)
    opened = _install_sandbox(monkeypatch, handle)

    result = asyncio.run(runtime.run_bash(command="ls -la", cwd=None, timeout_seconds=15))

    assert opened == {"calls": 1, "closed": 1}
    assert handle.commands == [("bash -o pipefail -lc 'cd /mnt/user-data/workspace && ls -la'", 15)]
    assert result["backend"] == "opensandbox"
    assert result["sandbox_id"] == "sbx-test"
    assert result["cwd"] == "/mnt/user-data/workspace"
    assert result["exit_code"] == 0
    assert result["stdout"] == "done\n"
    assert result["stderr"] == ""
    assert result["timed_out"] is False
    assert result["changed_files"] == {
        "created": ["/mnt/user-data/workspace/new.txt"],
        "updated": [],
        "deleted": [],
        "truncated": False,
    }


def test_run_bash_marks_timeout_from_stderr(workspace, monkeypatch):
    runtime, _root = workspace
    handle = FakeSandboxHandle(exit_code=124, stderr="command timed out")
    _install_sandbox(monkeypatch, handle)

    result = asyncio.run(runtime.run_bash(command="sleep 99", cwd="/mnt/user-data/outputs", timeout_seconds=3))

    assert result["timed_out"] is True
    assert result["exit_code"] == 124
    assert handle.commands[0][0] == "bash -o pipefail -lc 'cd /mnt/user-data/outputs && sleep 99'"


def test_run_bash_allows_project_readonly_path_and_cwd(workspace, monkeypatch):
    """项目目录在沙箱里是只读 bind mount，bash 可读（含作为 cwd）。"""
    runtime, root = workspace
    source = root.parents[3] / "projects" / "p1"
    source.mkdir(parents=True)
    (root / "workspace" / ".system" / "支付监管").symlink_to(source, target_is_directory=True)
    handle = FakeSandboxHandle()
    _install_sandbox(monkeypatch, handle)
    project_virtual = project_virtual_root("支付监管")

    asyncio.run(runtime.validate_bash_paths(command=f"cat {project_virtual}/AGENTS.md"))
    result = asyncio.run(
        runtime.run_bash(
            command=f"cat {project_virtual}/AGENTS.md",
            cwd=project_virtual,
            timeout_seconds=5,
        )
    )

    assert result["cwd"] == project_virtual
    assert handle.commands[0][0] == (
        f"bash -o pipefail -lc {shlex.quote(f'cd {shlex.quote(project_virtual)} && cat {project_virtual}/AGENTS.md')}"
    )
    # 越界与非规范路径仍在进沙箱前拒绝
    with pytest.raises(ValueError):
        asyncio.run(runtime.validate_bash_paths(command=f"cat {project_virtual}/../x"))
    with pytest.raises(ValueError):
        asyncio.run(runtime.run_bash(command="ls", cwd=f"{project_virtual}//x", timeout_seconds=5))


def test_run_bash_allows_validated_skill_cwd(workspace, monkeypatch):
    runtime, _root = workspace
    validated = []

    async def fake_resolve_skill(path):
        validated.append(path)
        return Path("/host/skills/demo/references"), "/mnt/skills/demo"

    monkeypatch.setattr(runtime, "resolve_readonly_skill_path_async", fake_resolve_skill)
    handle = FakeSandboxHandle()
    _install_sandbox(monkeypatch, handle)

    result = asyncio.run(
        runtime.run_bash(
            command="ls",
            cwd="/mnt/skills/demo/references",
            timeout_seconds=5,
        )
    )

    assert validated == ["/mnt/skills/demo/references"]
    assert result["cwd"] == "/mnt/skills/demo/references"
    assert handle.commands[0][0] == "bash -o pipefail -lc 'cd /mnt/skills/demo/references && ls'"


def test_officecli_and_preview_use_local_implementation_without_sandbox(workspace, monkeypatch):
    """officecli_run / Office 预览继承 LocalWorkspaceBackend，不创建沙箱。"""
    runtime, root = workspace
    opened = {"calls": 0}

    @asynccontextmanager
    async def fail_if_opened(_runtime):
        opened["calls"] += 1
        raise AssertionError("officecli 与 Office 预览不应创建沙箱")
        yield  # pragma: no cover

    monkeypatch.setattr(backend_mod, "execution_sandbox", fail_if_opened)
    assert SandboxWorkspaceBackend.run_officecli is LocalWorkspaceBackend.run_officecli
    assert SandboxWorkspaceBackend.render_office_html is LocalWorkspaceBackend.render_office_html

    # 本地实现仍执行路径边界校验，非法路径在进 officecli 前就被拒绝
    with pytest.raises(ValueError, match="路径校验失败"):
        asyncio.run(
            runtime.run_officecli(
                args=["validate", "/etc/passwd"],
                cwd="/mnt/user-data/workspace",
                timeout_seconds=5,
            )
        )

    (root / "workspace" / "report.docx").write_bytes(b"docx")
    captured = {}

    def fake_render(_root, file_path, max_chars):
        captured.update(root=_root, file_path=file_path, max_chars=max_chars)
        return {
            "renderer": "officecli-html",
            "source_path": file_path,
            "html": "<p>local</p>",
            "truncated": False,
        }

    monkeypatch.setattr(local_backend_mod, "_render_local_office_html", fake_render)
    preview = asyncio.run(runtime.render_office_html(file_path="/mnt/user-data/workspace/report.docx", max_chars=100))

    assert opened["calls"] == 0
    assert captured["root"] == str(root)
    assert captured["file_path"] == "/mnt/user-data/workspace/report.docx"
    assert captured["max_chars"] == 100
    assert preview["html"] == "<p>local</p>"
