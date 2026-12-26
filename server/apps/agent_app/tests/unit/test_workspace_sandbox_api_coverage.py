"""OpenSandbox 一次性执行器测试：配置、Host 卷、创建参数、输出解析与清理。

全部通过 monkeypatch 替换 SDK 导入，不访问真实 OpenSandbox 服务。
"""

import asyncio
import base64
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from apps.agent_app.agent_core.workspace import (
    workspace_sandbox_api as api_mod,
)
from apps.agent_app.agent_core.workspace.runtime import ConversationWorkspaceRuntime
from apps.agent_app.agent_core.workspace.workspace_sandbox_api import (
    ExecutionSandbox,
    execution_sandbox,
    open_execution_sandbox,
)
from utils import upload_storage_crypto as upload_crypto
from utils.crypto import encrypt_password
from utils.workspace_system_paths import project_virtual_root


@pytest.fixture
def env(tmp_path, monkeypatch):
    """CHAT_DATA_HOME 定位到 tmp_path，并建一个规范 user-data 会话根。"""
    monkeypatch.setattr(api_mod, "CHAT_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(
        "apps.agent_app.agent_core.workspace.runtime.CHAT_DATA_HOME",
        str(tmp_path),
    )
    root = tmp_path / "threads" / "user_a" / "conv_a" / "user-data"
    for name in ("workspace", "outputs", "uploads"):
        (root / name).mkdir(parents=True, exist_ok=True)
    runtime = ConversationWorkspaceRuntime(
        workspace_root=str(root),
        user_id="user_a",
        backend="sandbox",
    )
    runtime._runtime_skills_dir = tmp_path / "missing-skills"
    return runtime, root


class FakeSandbox:
    instances: list["FakeSandbox"] = []

    def __init__(self, **kwargs):
        self.id = "sbx_fake"
        self.kwargs = kwargs
        self.killed = 0
        self.closed = 0
        self.commands_called = []
        self.files = None
        FakeSandbox.instances.append(self)

    @staticmethod
    async def create(**kwargs):
        return FakeSandbox(**kwargs)

    async def kill(self):
        self.killed += 1

    async def close(self):
        self.closed += 1


class FakeConnectionConfig:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class FakeNetworkPolicy:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class FakeNetworkRule:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


def _patch_sdk(monkeypatch, sandbox_cls=FakeSandbox, run_opts_cls=None):
    if run_opts_cls is None:

        class FakeRunCommandOpts:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        run_opts_cls = FakeRunCommandOpts
    monkeypatch.setattr(
        api_mod,
        "_import_opensandbox_sdk",
        lambda: (sandbox_cls, FakeConnectionConfig, run_opts_cls, (FakeNetworkPolicy, FakeNetworkRule)),
    )


def test_env_int_parses_valid_clamps_and_falls_back(monkeypatch):
    monkeypatch.delenv("API_MOD_INT", raising=False)
    assert api_mod._env_int("API_MOD_INT", 7) == 7
    monkeypatch.setenv("API_MOD_INT", "0")
    assert api_mod._env_int("API_MOD_INT", 7, minimum=1) == 1
    monkeypatch.setenv("API_MOD_INT", "5")
    assert api_mod._env_int("API_MOD_INT", 7) == 5
    monkeypatch.setenv("API_MOD_INT", "not-int")
    assert api_mod._env_int("API_MOD_INT", 7) == 7


def test_read_sandbox_lifetime_seconds_default_and_env(monkeypatch):
    monkeypatch.delenv("OPENSANDBOX_TIMEOUT_SECONDS", raising=False)
    assert api_mod.read_sandbox_lifetime_seconds() == 900
    monkeypatch.setenv("OPENSANDBOX_TIMEOUT_SECONDS", "600")
    assert api_mod.read_sandbox_lifetime_seconds() == 600


def test_command_identity_defaults_to_application_process(monkeypatch):
    monkeypatch.delenv("OPENSANDBOX_COMMAND_UID", raising=False)
    monkeypatch.delenv("OPENSANDBOX_COMMAND_GID", raising=False)
    import os

    assert api_mod._command_identity() == (os.getuid(), os.getgid())
    monkeypatch.setenv("OPENSANDBOX_COMMAND_UID", "1001")
    monkeypatch.setenv("OPENSANDBOX_COMMAND_GID", "1002")
    assert api_mod._command_identity() == (1001, 1002)


def test_connection_config_requires_url_and_disables_server_proxy(monkeypatch):
    monkeypatch.delenv("OPENSANDBOX_URL", raising=False)
    with pytest.raises(ValueError, match="OPENSANDBOX_URL"):
        api_mod._connection_config(10)

    monkeypatch.setenv("OPENSANDBOX_URL", "http://opensandbox.example.com")
    monkeypatch.setenv("OPENSANDBOX_API_KEY", "encrypted")
    monkeypatch.setattr(api_mod, "decrypt_env_value", lambda name: "api-secret")
    config = api_mod._connection_config(7)
    assert config.domain == "http://opensandbox.example.com"
    assert config.api_key == "api-secret"
    assert config.request_timeout == timedelta(seconds=7)
    assert config.use_server_proxy is False


def test_connection_config_allows_empty_api_key(monkeypatch):
    monkeypatch.setenv("OPENSANDBOX_URL", "http://opensandbox.example.com")
    monkeypatch.delenv("OPENSANDBOX_API_KEY", raising=False)
    config = api_mod._connection_config(10)
    assert config.api_key is None


def test_network_default_action_and_allow_targets(monkeypatch):
    monkeypatch.delenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", raising=False)
    assert api_mod._network_default_action() == "deny"
    monkeypatch.setenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", "allow")
    assert api_mod._network_default_action() == "allow"
    monkeypatch.setenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", "invalid")
    assert api_mod._network_default_action() == "deny"

    monkeypatch.setenv("OPENSANDBOX_NETWORK_ALLOW_TARGETS", "a.com, b.com\na.com, ,c.com\n")
    assert api_mod._network_allow_targets() == ["a.com", "b.com", "c.com"]


def test_build_network_policy(monkeypatch):
    monkeypatch.setenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", "allow")
    assert api_mod._build_network_policy() is None

    _patch_sdk(monkeypatch)
    monkeypatch.setenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", "deny")
    monkeypatch.setenv("OPENSANDBOX_NETWORK_ALLOW_TARGETS", "a.com,b.com")
    policy = api_mod._build_network_policy()
    assert isinstance(policy, FakeNetworkPolicy)
    assert policy.kwargs["defaultAction"] == "deny"
    assert [(rule.kwargs["action"], rule.kwargs["target"]) for rule in policy.kwargs["egress"]] == [
        ("allow", "a.com"),
        ("allow", "b.com"),
    ]

    monkeypatch.setenv("OPENSANDBOX_NETWORK_ALLOW_TARGETS", "")
    no_targets = api_mod._build_network_policy()
    assert no_targets.kwargs["defaultAction"] == "deny"
    assert no_targets.kwargs["egress"] is None


def test_validate_workspace_backend_config_rejects_outside_and_non_user_data(tmp_path, monkeypatch):
    monkeypatch.setattr(api_mod, "CHAT_DATA_HOME", str(tmp_path))
    outside = tmp_path.parent / "other" / "user-data"
    with pytest.raises(ValueError, match="会话工作区不在 CHAT_DATA_HOME 内"):
        api_mod._validate_workspace_backend_config(str(outside))

    not_user_data = tmp_path / "threads" / "u" / "c" / "workspace"
    not_user_data.mkdir(parents=True)
    with pytest.raises(ValueError, match="必须是 user-data 目录"):
        api_mod._validate_workspace_backend_config(str(not_user_data))


def test_execution_volumes_mounts_ro_user_data_and_writable_roots(env, monkeypatch):
    runtime, root = env
    monkeypatch.setattr(api_mod, "_host_volume", lambda **kwargs: kwargs)

    volumes = api_mod._execution_volumes(runtime)

    assert [volume["name"] for volume in volumes] == [
        "user-data",
        "workspace-rw",
        "outputs-rw",
        "memory-rw",
        "system-readonly",
        "tool-result-readonly",
        "uploads-readonly",
    ]
    assert volumes[0]["mount_path"] == "/mnt/user-data"
    assert volumes[0]["host_path"] == root
    assert volumes[0]["read_only"] is True
    for index, directory_name in enumerate(("workspace", "outputs", "memory"), start=1):
        assert volumes[index]["mount_path"] == f"/mnt/user-data/{directory_name}"
        assert volumes[index]["host_path"] == root / directory_name
        assert volumes[index]["read_only"] is False
    assert volumes[4]["mount_path"] == "/mnt/user-data/workspace/.system"
    assert volumes[4]["read_only"] is True
    assert volumes[4]["host_path"] != root / "workspace" / ".system"
    assert (volumes[4]["host_path"] / "tool-result").is_dir()
    assert volumes[5]["mount_path"] == "/mnt/user-data/workspace/.system/tool-result"
    assert volumes[5]["host_path"] == root / "workspace" / ".system" / "tool-result"
    assert volumes[5]["read_only"] is True
    assert volumes[6]["mount_path"] == "/mnt/user-data/uploads"
    assert volumes[6]["read_only"] is True
    assert (root / "workspace" / ".system").is_dir()
    api_mod._cleanup_sandbox_temp_paths([volumes[4]["host_path"]])


def test_execution_volumes_includes_project_and_skills_when_present(env, monkeypatch, tmp_path):
    runtime, root = env
    source = root.parents[3] / "projects" / "p1"
    source.mkdir(parents=True)
    (root / "workspace" / ".system").mkdir(parents=True, exist_ok=True)
    (source / "spec.md").write_text("spec", encoding="utf-8")
    (root / "workspace" / ".system" / "支付监管").symlink_to(source, target_is_directory=True)

    skills_dir = tmp_path / "runtime-skills"
    skills_dir.mkdir()
    runtime._runtime_skills_dir = skills_dir
    monkeypatch.setattr(api_mod, "_host_volume", lambda **kwargs: kwargs)

    volumes = api_mod._execution_volumes(runtime)

    assert [volume["name"] for volume in volumes] == [
        "user-data",
        "workspace-rw",
        "outputs-rw",
        "memory-rw",
        "system-readonly",
        "tool-result-readonly",
        "project-context",
        "uploads-readonly",
        "runtime-skills",
    ]
    system_view = volumes[4]["host_path"]
    assert system_view != root / "workspace" / ".system"
    assert (system_view / "tool-result").is_dir()
    assert (system_view / "支付监管").is_dir()
    assert not (system_view / "支付监管").is_symlink()
    project = volumes[6]
    assert project["host_path"] == source.resolve()
    assert project["mount_path"] == project_virtual_root("支付监管")
    assert project["read_only"] is True
    skills = volumes[8]
    assert skills["host_path"] == skills_dir
    assert skills["mount_path"] == "/mnt/skills"
    assert skills["read_only"] is True
    api_mod._cleanup_sandbox_temp_paths([system_view])


def test_execution_volumes_skips_missing_skills_dir(env, monkeypatch, tmp_path):
    runtime, _root = env
    runtime._runtime_skills_dir = tmp_path / "missing-skills"
    monkeypatch.setattr(api_mod, "_host_volume", lambda **kwargs: kwargs)

    volumes = api_mod._execution_volumes(runtime)

    assert [volume["name"] for volume in volumes] == [
        "user-data",
        "workspace-rw",
        "outputs-rw",
        "memory-rw",
        "system-readonly",
        "tool-result-readonly",
        "uploads-readonly",
    ]
    api_mod._cleanup_sandbox_temp_paths([volumes[4]["host_path"]])


def test_ensure_runtime_skills_invokes_optional_snapshot_hook():
    calls = []

    async def ensure():
        calls.append(True)

    asyncio.run(api_mod._ensure_runtime_skills(SimpleNamespace(_ensure_snapshot_async=ensure)))
    asyncio.run(api_mod._ensure_runtime_skills(SimpleNamespace()))
    assert calls == [True]


def test_import_helpers_report_missing_sdk(monkeypatch):
    with monkeypatch.context() as context:
        context.setitem(sys.modules, "opensandbox", None)
        with pytest.raises(ValueError, match="OpenSandbox Python SDK"):
            api_mod._import_opensandbox_sdk()

    with monkeypatch.context() as context:
        context.setitem(sys.modules, "opensandbox.models.sandboxes", None)
        with pytest.raises(ValueError, match="Host Volume"):
            api_mod._import_sandbox_mount_models()


def test_import_helpers_success_with_real_sdk():
    sandbox_cls, config_cls, opts_cls, models = api_mod._import_opensandbox_sdk()
    assert sandbox_cls is not None and config_cls is not None and opts_cls is not None
    assert len(models) == 2


def test_open_execution_sandbox_builds_create_kwargs(env, monkeypatch):
    runtime, root = env
    source = root.parents[3] / "projects" / "p1"
    source.mkdir(parents=True)
    (root / "workspace" / ".system").mkdir(parents=True, exist_ok=True)
    (root / "workspace" / ".system" / "支付监管").symlink_to(source, target_is_directory=True)
    skills_dir = root.parent / "runtime-skills"
    skills_dir.mkdir()
    runtime._runtime_skills_dir = skills_dir
    ensured = []

    async def ensure():
        ensured.append(True)

    monkeypatch.setattr(runtime, "_ensure_snapshot_async", ensure)
    monkeypatch.setattr(api_mod, "_host_volume", lambda **kwargs: kwargs)
    monkeypatch.setattr(api_mod, "decrypt_env_value", lambda name: "")
    monkeypatch.setenv("OPENSANDBOX_URL", "http://opensandbox.example.com")
    monkeypatch.setenv("OPENSANDBOX_IMAGE", "ubuntu-chatdata:22.04-amd64")
    monkeypatch.setenv("OPENSANDBOX_TIMEOUT_SECONDS", "600")
    monkeypatch.setenv("OPENSANDBOX_READY_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("OPENSANDBOX_REQUEST_TIMEOUT_SECONDS", "7")
    monkeypatch.setenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", "deny")
    monkeypatch.setenv("OPENSANDBOX_NETWORK_ALLOW_TARGETS", "pypi.org")
    monkeypatch.delenv("OPENSANDBOX_CREATE_TIMEOUT_SECONDS", raising=False)
    _patch_sdk(monkeypatch)

    handle = asyncio.run(open_execution_sandbox(runtime))

    assert ensured == [True]
    created = handle.sandbox
    assert isinstance(created, FakeSandbox)
    kwargs = created.kwargs
    assert kwargs["image"] == "ubuntu-chatdata:22.04-amd64"
    assert kwargs["timeout"] == timedelta(seconds=600)
    assert kwargs["ready_timeout"] == timedelta(seconds=45)
    assert kwargs["entrypoint"] == ["sleep", "infinity"]
    assert kwargs["metadata"] == {
        "managed_by": "fxcjg",
        "module": "agent_app",
        "workspace_backend": "sandbox",
        "execution_mode": "ephemeral",
    }
    assert kwargs["connection_config"].kwargs["domain"] == "http://opensandbox.example.com"
    assert kwargs["connection_config"].kwargs["request_timeout"] == timedelta(seconds=7)
    assert [volume["name"] for volume in kwargs["volumes"]] == [
        "user-data",
        "workspace-rw",
        "outputs-rw",
        "memory-rw",
        "system-readonly",
        "tool-result-readonly",
        "project-context",
        "uploads-readonly",
        "runtime-skills",
    ]
    system_view = Path(kwargs["volumes"][4]["host_path"])
    assert system_view.is_dir()
    asyncio.run(handle.close())
    assert not system_view.exists()
    assert isinstance(kwargs["network_policy"], FakeNetworkPolicy)
    assert handle.sandbox_id == "sbx_fake"


def test_open_execution_sandbox_omits_policy_when_network_allowed(env, monkeypatch):
    runtime, _root = env
    monkeypatch.setenv("OPENSANDBOX_URL", "http://opensandbox.example.com")
    monkeypatch.setenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", "allow")
    monkeypatch.delenv("OPENSANDBOX_IMAGE", raising=False)
    monkeypatch.delenv("OPENSANDBOX_CREATE_TIMEOUT_SECONDS", raising=False)
    _patch_sdk(monkeypatch)

    handle = asyncio.run(open_execution_sandbox(runtime))

    assert handle.sandbox.kwargs["image"] == "ubuntu"
    assert "network_policy" not in handle.sandbox.kwargs


def test_open_execution_sandbox_timeout_and_error_mapping(env, monkeypatch):
    runtime, _root = env
    monkeypatch.setenv("OPENSANDBOX_URL", "http://opensandbox.example.com")
    monkeypatch.setenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", "allow")
    monkeypatch.setenv("OPENSANDBOX_READY_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("OPENSANDBOX_REQUEST_TIMEOUT_SECONDS", "2")
    monkeypatch.delenv("OPENSANDBOX_CREATE_TIMEOUT_SECONDS", raising=False)

    async def slow_wait(awaitable, *, timeout):
        awaitable.close()
        raise TimeoutError

    with monkeypatch.context() as context:
        context.setattr(api_mod.asyncio, "wait_for", slow_wait)
        _patch_sdk(monkeypatch)
        with pytest.raises(ValueError, match="OpenSandbox 创建超时（26 秒）"):
            asyncio.run(open_execution_sandbox(runtime))

    class ConnectFail:
        @staticmethod
        async def create(**_kwargs):
            request = httpx.Request("POST", "http://opensandbox.invalid/v1/sandboxes")
            raise httpx.ConnectError("connection failed", request=request)

    _patch_sdk(monkeypatch, sandbox_cls=ConnectFail)
    with pytest.raises(ValueError, match="OpenSandbox 服务不可达"):
        asyncio.run(open_execution_sandbox(runtime))

    class TimeoutFail:
        @staticmethod
        async def create(**_kwargs):
            request = httpx.Request("POST", "http://opensandbox.invalid/v1/sandboxes")
            raise httpx.ReadTimeout("timed out", request=request)

    _patch_sdk(monkeypatch, sandbox_cls=TimeoutFail)
    with pytest.raises(ValueError, match="控制面请求超时"):
        asyncio.run(open_execution_sandbox(runtime))

    class UnexpectedFail:
        @staticmethod
        async def create(**_kwargs):
            raise RuntimeError("boom")

    _patch_sdk(monkeypatch, sandbox_cls=UnexpectedFail)
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(open_execution_sandbox(runtime))


def test_open_execution_sandbox_maps_wrapped_connect_error(env, monkeypatch):
    runtime, _root = env
    monkeypatch.setenv("OPENSANDBOX_URL", "http://opensandbox.example.com")
    monkeypatch.setenv("OPENSANDBOX_NETWORK_DEFAULT_ACTION", "allow")

    class WrappedFail:
        @staticmethod
        async def create(**_kwargs):
            request = httpx.Request("POST", "http://opensandbox.invalid/v1/sandboxes")
            try:
                raise httpx.ConnectTimeout("connect timeout", request=request)
            except httpx.ConnectTimeout as exc:
                raise RuntimeError("outer") from exc

    _patch_sdk(monkeypatch, sandbox_cls=WrappedFail)
    with pytest.raises(ValueError, match="服务不可达"):
        asyncio.run(open_execution_sandbox(runtime))


def test_execution_sandbox_run_command_builds_opts_and_resolves_status(monkeypatch):
    captured = {}
    started = []

    class FakeRunOpts:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeCommands:
        async def run(self, command, *, opts):
            captured["command"] = command
            captured["opts"] = opts
            return SimpleNamespace(
                id="exec-1",
                logs=SimpleNamespace(
                    stdout=[SimpleNamespace(text="line1"), SimpleNamespace(text=""), SimpleNamespace(text="line2")],
                    stderr=[SimpleNamespace(text="warn")],
                ),
                error=None,
            )

        async def get_command_status(self, execution_id):
            captured["status_id"] = execution_id
            return SimpleNamespace(exit_code=7)

    _patch_sdk(monkeypatch, run_opts_cls=FakeRunOpts)
    monkeypatch.setenv("OPENSANDBOX_COMMAND_UID", "1001")
    monkeypatch.setenv("OPENSANDBOX_COMMAND_GID", "1002")
    monkeypatch.setattr(api_mod, "mark_tool_execution_started", lambda: started.append(True))
    sandbox = SimpleNamespace(commands=FakeCommands())
    handle = ExecutionSandbox(sandbox=sandbox, sandbox_id="sbx_1")

    exit_code, stdout, stderr = asyncio.run(handle.run_command(command="echo hi", timeout_seconds=9))

    assert started == [True]
    assert captured["command"] == "echo hi"
    assert captured["status_id"] == "exec-1"
    opts = captured["opts"].kwargs
    assert opts["timeout"] == timedelta(seconds=9)
    assert opts["uid"] == 1001 and opts["gid"] == 1002
    assert opts["envs"]["HOME"] == "/tmp"
    assert opts["envs"]["LANG"] == "C.UTF-8"
    assert opts["envs"]["TZ"] == "Asia/Shanghai"
    assert opts["envs"]["OFFICECLI_NO_AUTO_RESIDENT"] == "1"
    assert (exit_code, stdout, stderr) == (7, "line1\nline2", "warn")


def test_resolve_command_output_reports_execution_error_and_status_failure(monkeypatch):
    async def status_raises(_execution_id):
        raise RuntimeError("status unavailable")

    class FailingStatusCommands:
        async def get_command_status(self, execution_id):
            await status_raises(execution_id)

    execution = SimpleNamespace(
        id="exec-err",
        logs=SimpleNamespace(stdout=[], stderr=[]),
        error=SimpleNamespace(name="CommandError", value="failed to start"),
    )
    sandbox = SimpleNamespace(commands=FailingStatusCommands())

    exit_code, stdout, stderr = asyncio.run(api_mod._resolve_command_output(sandbox, execution))

    assert exit_code == 1
    assert stdout == ""
    assert "CommandError: failed to start" in stderr
    assert "未能确认命令最终退出状态" in stderr


def test_resolve_command_output_falls_back_without_execution_id():
    sandbox = SimpleNamespace(commands=object())
    execution = SimpleNamespace(id="", logs=SimpleNamespace(stdout=None, stderr=None), error=None)
    assert asyncio.run(api_mod._resolve_command_output(sandbox, execution)) == (0, "", "")

    failed = SimpleNamespace(
        id="",
        logs=SimpleNamespace(stdout=[], stderr=[]),
        error=SimpleNamespace(name="E", value=""),
    )
    exit_code, stdout, stderr = asyncio.run(api_mod._resolve_command_output(sandbox, failed))
    assert (exit_code, stdout, stderr) == (1, "", "E")

    empty_error = SimpleNamespace(
        id="",
        logs=SimpleNamespace(stdout=[], stderr=[]),
        error=SimpleNamespace(name="", value=""),
    )
    assert asyncio.run(api_mod._resolve_command_output(sandbox, empty_error)) == (1, "", "")


def test_resolve_command_output_returns_zero_when_status_has_no_exit_code():
    class Commands:
        async def get_command_status(self, _execution_id):
            return SimpleNamespace(exit_code=None)

    execution = SimpleNamespace(id="exec-2", logs=None, error=None)
    assert asyncio.run(api_mod._resolve_command_output(SimpleNamespace(commands=Commands()), execution)) == (
        0,
        "",
        "",
    )


def test_execution_sandbox_close_swallows_errors_and_always_closes():
    calls = []

    class FailingKill:
        async def kill(self):
            calls.append("kill")
            raise RuntimeError("kill failed")

        async def close(self):
            calls.append("close")
            raise RuntimeError("close failed")

    asyncio.run(ExecutionSandbox(sandbox=FailingKill(), sandbox_id="sbx_1").close())
    assert calls == ["kill", "close"]

    class BareSandbox:
        async def kill(self):
            calls.append("kill-ok")

        async def close(self):
            calls.append("close-ok")

    asyncio.run(ExecutionSandbox(sandbox=BareSandbox(), sandbox_id="sbx_2").close())
    assert calls[2:] == ["kill-ok", "close-ok"]
    asyncio.run(ExecutionSandbox(sandbox=None, sandbox_id="sbx_3").close())


def test_execution_sandbox_context_closes_on_success_and_error(monkeypatch):
    closed = []

    class Handle:
        sandbox_id = "sbx_ctx"

        async def close(self):
            closed.append(True)

    async def fake_open(_runtime):
        return Handle()

    monkeypatch.setattr(api_mod, "open_execution_sandbox", fake_open)

    async def use():
        async with execution_sandbox(SimpleNamespace()) as handle:
            assert handle.sandbox_id == "sbx_ctx"

    asyncio.run(use())
    assert closed == [True]

    async def fail():
        with pytest.raises(RuntimeError, match="boom"):
            async with execution_sandbox(SimpleNamespace()):
                raise RuntimeError("boom")

    asyncio.run(fail())
    assert closed == [True, True]


def test_truncate_output_limits_and_marks():
    assert api_mod.truncate_output("abcdef", limit=10) == ("abcdef", False)
    assert api_mod.truncate_output("abcdef", limit=3) == ("abc\n...[truncated]", True)


def _enable_upload_encryption(monkeypatch):
    monkeypatch.setenv("ENCRYPT_KEY", "00" * 16)
    monkeypatch.setenv(
        "CHAT_DATA_UPLOAD_ENCRYPTION_KEY",
        encrypt_password(base64.b64encode(b"k" * 32).decode()),
    )


def test_plaintext_uploads_view_decrypts_encrypted_uploads(env, monkeypatch):
    _runtime, root = env
    uploads = root / "uploads"
    (uploads / "nested").mkdir(parents=True)
    (uploads / "plain.txt").write_text("plain", encoding="utf-8")
    monkeypatch.delenv("CHAT_DATA_UPLOAD_ENCRYPTION_KEY", raising=False)
    assert api_mod._build_plaintext_uploads_view(root) is None

    _enable_upload_encryption(monkeypatch)
    encrypted = uploads / "nested" / "secret.txt"
    upload_crypto.encrypt_stream([b"secret"], encrypted)
    view = api_mod._build_plaintext_uploads_view(root)
    assert view is not None
    try:
        assert view != uploads
        assert (view / "plain.txt").read_text(encoding="utf-8") == "plain"
        assert (view / "nested" / "secret.txt").read_bytes() == b"secret"
        assert upload_crypto.is_encrypted_file(encrypted)
    finally:
        api_mod._cleanup_sandbox_temp_paths([view])
    assert not view.exists()


def test_open_execution_sandbox_uses_and_cleans_plaintext_upload_view(env, monkeypatch):
    runtime, root = env
    _enable_upload_encryption(monkeypatch)
    (root / "uploads" / "secret.txt").write_bytes(upload_crypto.encrypt_bytes(b"secret"))
    monkeypatch.setenv("OPENSANDBOX_URL", "http://opensandbox.example.com")
    _patch_sdk(monkeypatch)

    async def ensure():
        return None

    monkeypatch.setattr(runtime, "_ensure_snapshot_async", ensure)
    seen = {}

    async def scenario():
        async with execution_sandbox(runtime) as handle:
            uploads_volume = next(item for item in handle.sandbox.kwargs["volumes"] if item.name == "uploads-readonly")
            seen["view"] = Path(uploads_volume.host.path)
            assert seen["view"] != root / "uploads"
            assert (seen["view"] / "secret.txt").read_bytes() == b"secret"

    asyncio.run(scenario())
    assert not seen["view"].exists()


def test_open_execution_sandbox_cleans_upload_view_when_create_fails(env, monkeypatch):
    runtime, root = env
    _enable_upload_encryption(monkeypatch)
    (root / "uploads" / "secret.txt").write_bytes(upload_crypto.encrypt_bytes(b"secret"))
    monkeypatch.setenv("OPENSANDBOX_URL", "http://opensandbox.example.com")

    class BoomSandbox:
        @staticmethod
        async def create(**kwargs):
            raise RuntimeError("sandbox create failed")

    _patch_sdk(monkeypatch, sandbox_cls=BoomSandbox)

    async def ensure():
        return None

    monkeypatch.setattr(runtime, "_ensure_snapshot_async", ensure)
    with pytest.raises(RuntimeError, match="sandbox create failed"):
        asyncio.run(open_execution_sandbox(runtime))
    assert list(root.parent.glob(".sandbox-uploads-*")) == []
    assert list(root.parent.glob(".sandbox-system-*")) == []
