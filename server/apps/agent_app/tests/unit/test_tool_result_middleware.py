import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_PASSWORD", "dummy")

from apps.agent_app.agent_core import tool_results
from apps.agent_app.agent_core.mcp.manager import MCPToolInfo, build_langchain_tools
from apps.agent_app.agent_core.middleware import tool_result
from apps.agent_app.agent_core.runtime_config import TOOL_RESULT_OFFLOAD_SIZE
from apps.agent_app.agent_core.workspace import runtime as workspace_runtime_module
from apps.agent_app.agent_service.workspace import conversation_workspace


def _request(
    *,
    conversation_id: str = "conv_a",
    user_id: str = "user_a",
    workspace_root: str | None = None,
):
    return SimpleNamespace(
        state={
            "conversation_id": conversation_id,
            "messages": [HumanMessage(content="查询结果")],
            "workspace": {
                "workspace_root": workspace_root or "",
                "workspace_backend": "local",
            },
        },
        runtime=SimpleNamespace(context={"user_id": user_id}),
    )


def _workspace_request(monkeypatch, tmp_path):
    monkeypatch.setattr(workspace_runtime_module, "CHAT_DATA_HOME", str(tmp_path))
    monkeypatch.setattr("utils.storage_paths.THREADS_DIR", tmp_path / "threads")
    paths = conversation_workspace.ensure_conversation_workspace("conv_a", "user_a")
    return _request(workspace_root=paths["root"]), paths


def _query_tool_message(query_result: dict, *, name: str = "mcp_chatdata_query_execute") -> ToolMessage:
    return ToolMessage(
        content=tool_results.build_internal_query_result(
            query_result,
            query_mode="dsl2sql",
        ),
        name=name,
        tool_call_id="call_query",
    )


@pytest.mark.asyncio
async def test_query_result_is_saved_as_reference_only(monkeypatch, tmp_path):
    request, paths = _workspace_request(monkeypatch, tmp_path)
    message = _query_tool_message(
        {
            "status": "succeeded",
            "sql": "select 1",
            "results": [{"status": "succeeded", "data": [{"value": 1}]}],
            "total_count": 1,
        }
    )

    result = await tool_result._finalize_tool_message(message, request)
    payload = json.loads(result.content)

    assert payload["status"] == "succeeded"
    assert payload["err"] is None
    assert payload["render_format"] == "result_set"
    result_id = payload["render_data"]["result_id"]
    assert payload["render_data"]["result_path"] == f"/mnt/user-data/workspace/.system/tool-result/{result_id}.json"
    recovery = result.artifact["chatdata_tool_result_recovery"]
    assert recovery["source_tool"] == "mcp_chatdata_query_execute"
    assert recovery["result_kind"] == "query"
    assert recovery["render_format"] == "result_set"
    assert json.loads(
        (Path(paths["workspace"]) / ".system" / "tool-result" / f"{result_id}.json").read_text(encoding="utf-8")
    )["results"][0]["data"] == [{"value": 1}]


@pytest.mark.asyncio
async def test_query_result_recovery_uses_legacy_tool_name_during_fallback(monkeypatch, tmp_path):
    request, _paths = _workspace_request(monkeypatch, tmp_path)
    message = _query_tool_message(
        {
            "status": "succeeded",
            "sql": "select 1",
            "results": [{"status": "succeeded", "data": [{"value": 1}]}],
            "total_count": 1,
        },
        name="mcp_chatdata_query_execute",
    )

    result = await tool_result._finalize_tool_message(message, request)

    assert result.artifact["chatdata_tool_result_recovery"]["source_tool"] == "mcp_chatdata_query_execute"


@pytest.mark.asyncio
async def test_query_result_partial_success_keeps_result_set(monkeypatch, tmp_path):
    request, _paths = _workspace_request(monkeypatch, tmp_path)
    message = _query_tool_message(
        {
            "status": "succeeded",
            "sql": "select 1",
            "results": [
                {"status": "succeeded", "member_datasource_id": "m1", "data": [{"value": 1}]},
                {"status": "failed", "member_datasource_id": "m2", "error": "机构2超时"},
            ],
            "total_count": 1,
        }
    )

    result = await tool_result._finalize_tool_message(message, request)
    payload = json.loads(result.content)

    assert payload["status"] == "partial"
    assert payload["err"] == "机构2超时"
    assert payload["render_format"] == "result_set"
    assert payload["render_data"]["result_id"]
    assert result.artifact is not None


@pytest.mark.asyncio
async def test_query_result_is_offloaded_to_hidden_outputs_store(monkeypatch, tmp_path):
    request, paths = _workspace_request(monkeypatch, tmp_path)
    monkeypatch.setattr(tool_result, "TOOL_RESULT_OFFLOAD_SIZE", 100)
    message = _query_tool_message(
        {
            "status": "succeeded",
            "sql": "select content from report",
            "results": [{"status": "succeeded", "data": [{"content": "x" * 200}]}],
            "total_count": 1,
            "execution_time_ms": 12,
        }
    )

    result = await tool_result._finalize_tool_message(message, request)
    payload = json.loads(result.content)
    result_id = payload["render_data"]["result_id"]

    assert payload["err"] is None
    assert payload["render_format"] == "result_set"
    assert payload["render_data"]["result_path"] == f"/mnt/user-data/workspace/.system/tool-result/{result_id}.json"
    assert payload["render_data"]["content_in_context"] is False
    saved_path = Path(paths["workspace"]) / ".system" / "tool-result" / f"{result_id}.json"
    assert json.loads(saved_path.read_text(encoding="utf-8"))["results"][0]["data"][0]["content"] == "x" * 200


@pytest.mark.asyncio
async def test_generic_tool_result_is_offloaded_to_hidden_outputs_text_file(monkeypatch, tmp_path):
    request, paths = _workspace_request(monkeypatch, tmp_path)
    monkeypatch.setattr(tool_result, "TOOL_RESULT_OFFLOAD_SIZE", 100)
    message = ToolMessage(content="x" * 200, name="calculator_tool", tool_call_id="call_calculator")

    result = await tool_result._finalize_tool_message(message, request)

    assert result.content.startswith("[tool_result_offloaded]\n")
    assert "source_tool=calculator_tool" in result.content
    assert "result_path=/mnt/user-data/workspace/.system/tool-result/" in result.content
    assert "content_in_context=false" in result.content
    assert "file_read" not in result.content
    files = list((Path(paths["workspace"]) / ".system" / "tool-result").glob("*.txt"))
    assert len(files) == 1
    assert files[0].read_text(encoding="utf-8") == "x" * 200
    recovery = result.artifact["chatdata_tool_result_recovery"]
    assert recovery["result_kind"] == "text"
    assert recovery["render_format"] == "none"


@pytest.mark.asyncio
async def test_structured_generic_tool_result_is_serialized_before_offload(monkeypatch, tmp_path):
    request, paths = _workspace_request(monkeypatch, tmp_path)
    monkeypatch.setattr(tool_result, "TOOL_RESULT_OFFLOAD_SIZE", 100)
    content = [{"value": "x" * 200}]
    message = ToolMessage(content=content, name="calculator_tool", tool_call_id="call_structured")

    result = await tool_result._finalize_tool_message(message, request)

    assert "/mnt/user-data/workspace/.system/tool-result/" in result.content
    files = list((Path(paths["workspace"]) / ".system" / "tool-result").glob("*.txt"))
    assert len(files) == 1
    assert json.loads(files[0].read_text(encoding="utf-8")) == content


@pytest.mark.asyncio
async def test_mcp_tool_result_over_budget_is_offloaded(monkeypatch, tmp_path):
    """MCP 工具（全量挂载形态）超限结果同样卸载：MCP 层不截断，由统一边界单点落盘。"""
    request, paths = _workspace_request(monkeypatch, tmp_path)
    monkeypatch.setattr(tool_result, "TOOL_RESULT_OFFLOAD_SIZE", 100)
    raw = json.dumps(
        {"rows": [{"symbol": "BTC", "price": 1.0} for _ in range(200)]},
        ensure_ascii=False,
    )

    async def _call(_server_id, _tool_name, _payload):
        return raw

    tool = build_langchain_tools(
        [
            MCPToolInfo(
                server_id="srv",
                name="mcp_srv_market_snapshot",
                description="行情快照",
                input_schema={"type": "object", "properties": {"limit": {"type": "integer"}}},
            )
        ],
        call_tool_async=_call,
    )[0]
    tool_output = await tool.coroutine(limit=200)

    # MCP 调用层原样返回、不做任何截断，卸载只由 ToolResultMiddleware 负责
    assert tool_output == raw
    assert len(tool_output) > tool_result.TOOL_RESULT_OFFLOAD_SIZE

    message = ToolMessage(content=tool_output, name=tool.name, tool_call_id="call_mcp")
    result = await tool_result._finalize_tool_message(message, request)

    assert result.content.startswith("[tool_result_offloaded]\n")
    assert f"source_tool={tool.name}" in result.content
    assert "content_in_context=false" in result.content
    assert f"result_size_chars={len(raw)}" in result.content
    assert "preview:" in result.content
    files = list((Path(paths["workspace"]) / ".system" / "tool-result").glob("*.txt"))
    assert len(files) == 1
    assert files[0].read_text(encoding="utf-8") == raw
    # 信封里的 result_path 就是实际落盘文件，模型可据此分页读取
    assert files[0].name in result.content


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["file_read"])
async def test_paginated_read_tools_are_not_offloaded(monkeypatch, tmp_path, tool_name):
    monkeypatch.setattr(tool_result, "TOOL_RESULT_OFFLOAD_SIZE", 100)
    message = ToolMessage(content="x" * 200, name=tool_name, tool_call_id="call_read")

    result = await tool_result._finalize_tool_message(message, _request())

    assert result is message
    assert not list(tmp_path.rglob("*.txt"))


@pytest.mark.asyncio
async def test_remaining_context_budget_does_not_change_per_result_threshold(monkeypatch, tmp_path):
    request, _paths = _workspace_request(monkeypatch, tmp_path)
    monkeypatch.setattr(tool_result, "TOOL_RESULT_OFFLOAD_SIZE", 10000)
    message = ToolMessage(content="结果内容 " * 20, name="calculator_tool", tool_call_id="call_budget")

    result = await tool_result._finalize_tool_message(message, request)

    assert result.content == message.content
    assert not list((Path(_paths["workspace"]) / ".system" / "tool-result").glob("*"))


@pytest.mark.asyncio
async def test_query_result_storage_failure_returns_structured_delivery_error(monkeypatch, tmp_path):
    request, _paths = _workspace_request(monkeypatch, tmp_path)

    async def fail_write_tool_result(self, **_kwargs):
        raise OSError("storage unavailable")

    monkeypatch.setattr(
        conversation_workspace.ConversationWorkspaceRuntime, "write_tool_result", fail_write_tool_result
    )
    message = _query_tool_message(
        {
            "status": "succeeded",
            "sql": "select content",
            "results": [{"status": "succeeded", "data": [{"content": "x" * 200}]}],
        }
    )

    result = await tool_result._finalize_tool_message(message, request)
    payload = json.loads(result.content)

    assert payload == {
        "status": "failed",
        "err": "查询已执行，但结果保存失败，当前无法展示或继续分析",
        "render_format": "none",
        "render_data": None,
    }
    assert result.artifact is None


@pytest.mark.asyncio
async def test_generic_storage_failure_returns_incomplete_result_marker(monkeypatch, tmp_path):
    request, _paths = _workspace_request(monkeypatch, tmp_path)

    async def fail_write_tool_result(self, **_kwargs):
        raise OSError("storage unavailable")

    monkeypatch.setattr(
        conversation_workspace.ConversationWorkspaceRuntime, "write_tool_result", fail_write_tool_result
    )
    monkeypatch.setattr(tool_result, "TOOL_RESULT_OFFLOAD_SIZE", 100)
    message = ToolMessage(content="x" * 200, name="calculator_tool", tool_call_id="call_generic")

    result = await tool_result._finalize_tool_message(message, request)

    assert result.content.startswith("[tool_result_truncated]\n")
    assert "source_tool=calculator_tool" in result.content
    assert "content_complete=false" in result.content
    assert "x" * 20 not in result.content
    assert result.artifact is None


def test_incomplete_result_marker_survives_tiny_configured_threshold(monkeypatch):
    monkeypatch.setattr(tool_result, "TOOL_RESULT_OFFLOAD_SIZE", 1)

    content = tool_result._build_truncated_tool_result_message("semantic_query_tool", 1000)

    assert content == "[tool_result_truncated]\ncontent_complete=false"


@pytest.mark.asyncio
async def test_load_skill_content_is_not_offloaded():
    content = "x" * (TOOL_RESULT_OFFLOAD_SIZE + 100)
    message = ToolMessage(content=content, name="load_skill", tool_call_id="c1")
    finalized = await tool_result._finalize_tool_message(message, SimpleNamespace())
    assert finalized.content == content
