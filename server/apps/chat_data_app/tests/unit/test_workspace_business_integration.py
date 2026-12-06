"""工作区工具与 ChatData 业务链路的集成测试。

放在 ``chat_data_app`` 测试目录：用例覆盖 query actions、语义 SQL 执行与上传文件
维护等业务适配器；纯工作区单元测试保留在 ``apps/agent_app/tests/unit``。
"""

from __future__ import annotations

import importlib
import json
import uuid
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from apps.agent_app.agent_core.contracts.business_context import BusinessContext
from apps.agent_app.agent_core.data_agent import assemble_tools
from apps.agent_app.agent_core.runtime_options import AgentRuntimeOptions
from apps.agent_app.agent_core.workspace import runtime as workspace_runtime_module
from apps.agent_app.agent_service.workspace import conversation_workspace as conversation_workspace_module
from apps.agent_app.agent_service.workspace.conversation_workspace import (
    ConversationWorkspaceRuntime,
    ensure_conversation_workspace,
)
from apps.chat_data_app.services.query import actions as query_actions
from apps.chat_data_app.services.semantic.run import semantic_query_service

uploaded_file_service_module = importlib.import_module(
    "apps.agent_app.agent_service.uploaded_file_service"
)


def _isolated_workspace(
    monkeypatch,
    tmp_path,
    conversation_id: str,
    user_id: str = "user_a",
    *,
    created_date: str | None = None,
):
    """把会话工作区建在 tmp_path 下，避免用例之间共享 CHAT_DATA_HOME。"""
    monkeypatch.setattr(workspace_runtime_module, "CHAT_DATA_HOME", str(tmp_path))
    monkeypatch.setattr("utils.storage_paths.THREADS_DIR", tmp_path / "threads")
    return ensure_conversation_workspace(conversation_id, user_id, created_date=created_date)


def _create_local_workspace_tools(_monkeypatch, paths, **kwargs):
    runtime = ConversationWorkspaceRuntime(
        workspace_root=paths["root"],
        user_id="system",
        backend="local",
    )
    datasource_id = kwargs.pop("datasource_id", None)
    tools = {
        tool.name: tool
        for tool in assemble_tools(
            AgentRuntimeOptions(),
            runtime,
            business_context=BusinessContext(values={"datasource_id": datasource_id}),
            **kwargs,
        )
    }
    tools["mcp_chatdata_query_execute"] = _query_action_tool(datasource_id)
    return tools


class _QueryActionTool:
    """测试适配器：直接调用权威 query actions，不经过已下线的内置工具。"""

    def __init__(self, datasource_id: str | None) -> None:
        self.datasource_id = str(datasource_id or "")

    async def ainvoke(self, args: dict) -> str:
        state = args.get("state") or {}
        result = await query_actions.dispatch_query_action(
            action=str(args.get("action") or ""),
            action_payload=dict(args.get("action_payload") or {}),
            context=query_actions.QueryActionContext(
                datasource_id=self.datasource_id,
                user_id=str(state.get("user_id") or "system"),
                operator_name=str(state.get("operator_name") or "") or None,
                conversation_id=state.get("conversation_id"),
                query_text=" ".join(
                    str(getattr(message, "content", "") or "") for message in state.get("messages") or []
                ),
            ),
        )
        return json.dumps(
            {
                "type": "chatdata_internal_tool_result",
                "kind": "query_result",
                "payload": result.payload,
                "meta": {"query_mode": result.query_mode or ""},
            },
            ensure_ascii=False,
        )


def _query_action_tool(datasource_id: str | None) -> _QueryActionTool:
    return _QueryActionTool(datasource_id)


def _analysis_query_state(
    paths,
    *,
    conversation_id: str | None = None,
    user_query: str = "统计销售额",
) -> dict:
    return {
        "user_id": "system",
        "conversation_id": conversation_id,
        "workspace": {"workspace_root": paths["root"], "workspace_backend": "local"},
        "messages": [HumanMessage(content=user_query)],
    }


@pytest.mark.asyncio
async def test_semantic_query_tool_returns_internal_result_envelope(monkeypatch):
    paths = ensure_conversation_workspace(f"conv_workspace_exec_save_{uuid.uuid4().hex}")
    input_dsl = {"metrics": ["销售额"], "dimensions": ["月份"]}

    async def fake_get_config(datasource_id, semantic_config_id, user_id=None):
        assert datasource_id == "ds_1"
        assert semantic_config_id == "sc_1"
        return {"id": "sc_1", "metrics": [], "dimensions": []}

    class FakeGenerator:
        def __init__(self, semantic_config):
            assert semantic_config["id"] == "sc_1"

        def generate_sql(self, **kwargs):
            assert kwargs["metrics"] == ["销售额"]
            assert kwargs["dimensions"] == ["月份"]
            return {"success": True, "sql": "select month, sales from t"}

    async def fake_execute_sql_real(
        sql, datasource_id, member_datasource_ids=None, user_id=None, semantic_config_id=None, query_text=None, **kwargs
    ):
        assert sql == "select month, sales from t"
        assert query_text == "统计销售额"
        return {
            "status": "succeeded",
            "sql": sql,
            "results": [
                {
                    "status": "succeeded",
                    "member_datasource_id": "m1",
                    "member_name": "机构1",
                    "columns": ["month", "sales"],
                    "data": [{"month": "2026-01", "sales": 120}],
                    "total_count": 1,
                }
            ],
            "total_count": 1,
            "execution_time_ms": 12,
        }

    monkeypatch.setattr(query_actions, "load_runtime_semantic_config", fake_get_config)
    monkeypatch.setattr(semantic_query_service, "SemanticAIQueryAdapter", FakeGenerator)
    monkeypatch.setattr(query_actions, "execute_semantic_query_sql", fake_execute_sql_real)
    tools = _create_local_workspace_tools(
        monkeypatch,
        paths,
        datasource_id="ds_1",
    )
    state = _analysis_query_state(paths, user_query="统计销售额")

    result = await tools["mcp_chatdata_query_execute"].ainvoke(
        {
            "action": "execute_query",
            "action_payload": {"semantic_config_id": "sc_1", "member_datasource_ids": ["m1"], "dsl": input_dsl},
            "state": state,
        }
    )

    payload = json.loads(result)
    assert payload["type"] == "chatdata_internal_tool_result"
    assert payload["kind"] == "query_result"
    assert payload["payload"]["results"][0]["data"][0]["sales"] == 120
    assert payload["meta"] == {
        "query_mode": "dsl",
    }


@pytest.mark.asyncio
async def test_semantic_query_tool_keeps_full_result(monkeypatch):
    paths = ensure_conversation_workspace(f"conv_workspace_exec_full_{uuid.uuid4().hex}")
    input_dsl = {"metrics": ["订单数"]}

    async def fake_get_config(*_args, **_kwargs):
        return {"id": "sc_1", "metrics": [{"name": "订单数"}], "dimensions": []}

    class FakeGenerator:
        def __init__(self, _semantic_config):
            pass

        def generate_sql(self, **kwargs):
            assert kwargs["metrics"] == ["订单数"]
            return {"success": True, "sql": "select count(*) cnt from t"}

    async def fake_execute_sql_real(
        sql, datasource_id, member_datasource_ids=None, user_id=None, semantic_config_id=None, query_text=None, **kwargs
    ):
        assert sql == "select count(*) cnt from t"
        return {
            "status": "succeeded",
            "sql": sql,
            "results": [
                {
                    "status": "succeeded",
                    "member_datasource_id": "m1",
                    "member_name": "机构1",
                    "columns": ["cnt"],
                    "data": [{"cnt": 3}],
                    "total_count": 1,
                }
            ],
            "total_count": 1,
        }

    monkeypatch.setattr(query_actions, "load_runtime_semantic_config", fake_get_config)
    monkeypatch.setattr(semantic_query_service, "SemanticAIQueryAdapter", FakeGenerator)
    monkeypatch.setattr(query_actions, "execute_semantic_query_sql", fake_execute_sql_real)
    tools = _create_local_workspace_tools(
        monkeypatch,
        paths,
        datasource_id="ds_1",
    )
    state = _analysis_query_state(paths, user_query="查询订单数")

    result = await tools["mcp_chatdata_query_execute"].ainvoke(
        {
            "action": "execute_query",
            "action_payload": {"semantic_config_id": "sc_1", "member_datasource_ids": ["m1"], "dsl": input_dsl},
            "state": state,
        }
    )

    payload = json.loads(result)
    assert payload["type"] == "chatdata_internal_tool_result"
    assert payload["payload"]["results"][0]["data"] == [{"cnt": 3}]
    assert payload["payload"]["sql"] == "select count(*) cnt from t"


@pytest.mark.asyncio
async def test_semantic_query_tool_leaves_large_result_for_middleware(monkeypatch):
    paths = ensure_conversation_workspace(f"conv_workspace_exec_offload_{uuid.uuid4().hex}")

    async def fake_get_config(*_args, **_kwargs):
        return {"id": "sc_1", "metrics": [], "dimensions": []}

    class FakeGenerator:
        def __init__(self, _semantic_config):
            pass

        def generate_sql(self, **_kwargs):
            return {"success": True, "sql": "select content from t"}

    async def fake_execute_sql_real(sql, *_args, **_kwargs):
        return {
            "status": "succeeded",
            "sql": sql,
            "results": [
                {
                    "status": "succeeded",
                    "member_datasource_id": "m1",
                    "member_name": "机构1",
                    "columns": ["content"],
                    "data": [{"content": "x" * 200}],
                    "total_count": 1,
                }
            ],
            "total_count": 1,
        }

    monkeypatch.setattr(query_actions, "load_runtime_semantic_config", fake_get_config)
    monkeypatch.setattr(semantic_query_service, "SemanticAIQueryAdapter", FakeGenerator)
    monkeypatch.setattr(query_actions, "execute_semantic_query_sql", fake_execute_sql_real)
    tools = _create_local_workspace_tools(
        monkeypatch,
        paths,
        datasource_id="ds_1",
    )
    state = _analysis_query_state(paths, conversation_id="conv_large")

    result = await tools["mcp_chatdata_query_execute"].ainvoke(
        {
            "action": "execute_query",
            "action_payload": {
                "semantic_config_id": "sc_1",
                "member_datasource_ids": ["m1"],
                "dsl": {"metrics": ["内容"]},
            },
            "state": state,
        }
    )

    payload = json.loads(result)
    assert payload["type"] == "chatdata_internal_tool_result"
    assert payload["payload"]["results"][0]["data"][0]["content"] == "x" * 200


@pytest.mark.asyncio
async def test_semantic_query_tool_rejects_missing_datasource_and_invalid_requests(monkeypatch):
    paths = ensure_conversation_workspace(f"conv_workspace_exec_reject_{uuid.uuid4().hex}")
    tools_without_datasource = _create_local_workspace_tools(monkeypatch, paths)
    state_without_datasource = _analysis_query_state(paths)

    with pytest.raises(ValueError, match="当前会话未绑定数据源"):
        await tools_without_datasource["mcp_chatdata_query_execute"].ainvoke(
            {
                "action": "execute_query",
                "action_payload": {
                    "semantic_config_id": "sc_1",
                    "member_datasource_ids": ["m1"],
                    "dsl": {"metrics": ["订单数"]},
                },
                "state": state_without_datasource,
            }
        )

    tools = _create_local_workspace_tools(
        monkeypatch,
        paths,
        datasource_id="ds_1",
    )
    state = _analysis_query_state(paths)
    with pytest.raises(ValueError, match="sql 必须放在顶层 sql 参数中"):
        await tools["mcp_chatdata_query_execute"].ainvoke(
            {
                "action": "execute_query",
                "action_payload": {
                    "semantic_config_id": "sc_1",
                    "member_datasource_ids": ["m1"],
                    "dsl": {"sql": "select 1"},
                },
                "state": state,
            }
        )

    with pytest.raises(ValueError, match="semantic_config_id"):
        await _query_action_tool("ds_1").ainvoke(
            {
                "action": "execute_query",
                "action_payload": {
                    "semantic_config_id": "",
                    "member_datasource_ids": ["m1"],
                    "dsl": {"metrics": ["订单数"]},
                },
                "state": _analysis_query_state(paths),
            }
        )
    with pytest.raises(ValueError, match="dsl"):
        await tools["mcp_chatdata_query_execute"].ainvoke(
            {
                "action": "execute_query",
                "action_payload": {
                    "semantic_config_id": "sc_1",
                    "member_datasource_ids": ["m1"],
                    "dsl": [{"metrics": ["订单数"]}],
                },
                "state": state,
            }
        )
    with pytest.raises(ValueError, match="dsl 必须是单个查询对象"):
        await tools["mcp_chatdata_query_execute"].ainvoke(
            {
                "action": "execute_query",
                "action_payload": {"semantic_config_id": "sc_1", "member_datasource_ids": ["m1"], "dsl": {"cards": []}},
                "state": state,
            }
        )


@pytest.mark.asyncio
async def test_semantic_query_tool_returns_compile_errors(monkeypatch):
    paths = ensure_conversation_workspace(f"conv_workspace_exec_compile_{uuid.uuid4().hex}")

    async def fake_get_config(*_args, **_kwargs):
        return {"id": "sc_1", "metrics": [], "dimensions": []}

    class FakeGenerator:
        def __init__(self, _semantic_config):
            pass

        def generate_sql(self, **kwargs):
            metrics = kwargs.get("metrics") or []
            if metrics == ["bad"]:
                return {"success": False, "error": "指标不存在"}
            if metrics == ["empty"]:
                return {"success": True, "sql": "   "}
            return {"success": True, "sql": "select ok"}

    async def fake_execute_sql_real(sql, *_args, **_kwargs):
        return {"success": True, "columns": ["ok"], "data": [{"ok": 1}], "total_count": 1}

    monkeypatch.setattr(query_actions, "load_runtime_semantic_config", fake_get_config)
    monkeypatch.setattr(semantic_query_service, "SemanticAIQueryAdapter", FakeGenerator)
    monkeypatch.setattr(query_actions, "execute_semantic_query_sql", fake_execute_sql_real)
    tools = _create_local_workspace_tools(
        monkeypatch,
        paths,
        datasource_id="ds_1",
    )
    state = _analysis_query_state(paths)

    args = {"semantic_config_id": "sc_1", "member_datasource_ids": ["m1"]}
    with pytest.raises(ValueError, match="指标不存在"):
        await tools["mcp_chatdata_query_execute"].ainvoke(
            {
                "action": "execute_query",
                "action_payload": {**args, "dsl": {"metrics": ["bad"]}},
                "state": state,
            }
        )
    with pytest.raises(ValueError, match="DSL2SQL 未生成 SQL"):
        await tools["mcp_chatdata_query_execute"].ainvoke(
            {
                "action": "execute_query",
                "action_payload": {**args, "dsl": {"metrics": ["empty"]}},
                "state": state,
            }
        )


@pytest.mark.asyncio
async def test_semantic_query_tool_returns_dependency_error(monkeypatch):
    paths = ensure_conversation_workspace(f"conv_workspace_exec_error_{uuid.uuid4().hex}")

    async def fake_get_config(*_args, **_kwargs):
        return {"id": "sc_1", "metrics": [], "dimensions": []}

    class FakeGenerator:
        def __init__(self, _semantic_config):
            pass

        def generate_sql(self, **_kwargs):
            return {"success": True, "sql": "select 1"}

    async def fake_execute_sql_real(*_args, **_kwargs):
        raise RuntimeError("执行失败")

    monkeypatch.setattr(query_actions, "load_runtime_semantic_config", fake_get_config)
    monkeypatch.setattr(semantic_query_service, "SemanticAIQueryAdapter", FakeGenerator)
    monkeypatch.setattr(query_actions, "execute_semantic_query_sql", fake_execute_sql_real)
    tools = _create_local_workspace_tools(
        monkeypatch,
        paths,
        datasource_id="ds_1",
    )
    state = _analysis_query_state(paths)

    with pytest.raises(RuntimeError, match="执行失败"):
        await tools["mcp_chatdata_query_execute"].ainvoke(
            {
                "action": "execute_query",
                "action_payload": {
                    "semantic_config_id": "sc_1",
                    "member_datasource_ids": ["m1"],
                    "dsl": {"metrics": ["订单数"]},
                },
                "state": state,
            }
        )


@pytest.mark.asyncio
async def test_delete_conversation_workspace_file_cleans_uploaded_file_record(monkeypatch, tmp_path):
    conversation_id = f"conv_delete_uploads_{uuid.uuid4().hex}"
    paths = _isolated_workspace(monkeypatch, tmp_path, conversation_id)
    uploaded = Path(paths["uploads"]) / "月报.xlsx"
    uploaded.write_bytes(b"xlsx")
    parsed = Path(paths["uploads"]) / "月报.parsed.txt"
    parsed.write_text("parsed", encoding="utf-8")
    untouched = Path(paths["uploads"]) / "其他.xlsx"
    untouched.write_bytes(b"other")

    async def no_running_run(*_args, **_kwargs):
        return False

    monkeypatch.setattr(conversation_workspace_module, "_has_running_agent_run", no_running_run)
    deleted: list[tuple[str, str, str]] = []

    class FakeUploadedFileService:
        async def get_files_by_thread(self, thread_id, user_id="system"):
            assert (thread_id, user_id) == (conversation_id, "user_a")
            return [
                {"id": "file_1", "storage_dir": "月报.xlsx"},
                {"id": "file_2", "storage_dir": "其他.xlsx"},
            ]

        async def delete_file(self, file_id, user_id="system", thread_id=""):
            # 复刻真实实现：删原文件与解析产物，再软删记录
            deleted.append((file_id, user_id, thread_id))
            uploaded.unlink(missing_ok=True)
            parsed.unlink(missing_ok=True)
            return True

    monkeypatch.setattr(
        uploaded_file_service_module,
        "get_uploaded_file_service",
        lambda: FakeUploadedFileService(),
    )

    payload = await conversation_workspace_module.delete_conversation_workspace_file(
        conversation_id,
        user_id="user_a",
        path="/mnt/user-data/uploads/月报.xlsx",
    )

    assert deleted == [("file_1", "user_a", conversation_id)]
    assert payload == {
        "path": "/mnt/user-data/uploads/月报.xlsx",
        "type": "file",
        "record_cleaned": True,
    }
    assert not uploaded.exists()
    assert not parsed.exists()
    assert untouched.exists()


@pytest.mark.asyncio
async def test_delete_conversation_workspace_file_falls_back_when_upload_record_is_absent(monkeypatch, tmp_path):
    """uploads 里没有上传记录的条目（解析产物、子目录文件）走纯物理删除。"""
    conversation_id = f"conv_delete_uploads_fallback_{uuid.uuid4().hex}"
    paths = _isolated_workspace(monkeypatch, tmp_path, conversation_id, created_date="2026-09-14")
    orphan = Path(paths["uploads"]) / "parse-cache.txt"
    orphan.write_text("cache", encoding="utf-8")
    nested_dir = Path(paths["uploads"]) / "2026"
    nested_dir.mkdir()
    nested = nested_dir / "nested.csv"
    nested.write_text("a,b", encoding="utf-8")

    async def no_running_run(*_args, **_kwargs):
        return False

    monkeypatch.setattr(conversation_workspace_module, "_has_running_agent_run", no_running_run)

    async def fixed_date(*_args, **_kwargs):
        return "2026-09-14"

    monkeypatch.setattr(conversation_workspace_module, "get_conversation_created_date", fixed_date)

    class FakeUploadedFileService:
        async def get_files_by_thread(self, _thread_id, user_id="system"):
            return [{"id": "file_1", "storage_dir": "月报.xlsx"}]

        async def delete_file(self, *_args, **_kwargs):
            raise AssertionError("没有匹配记录时不应触碰上传记录")

    monkeypatch.setattr(
        uploaded_file_service_module,
        "get_uploaded_file_service",
        lambda: FakeUploadedFileService(),
    )

    orphan_payload = await conversation_workspace_module.delete_conversation_workspace_file(
        conversation_id,
        user_id="user_a",
        path="/mnt/user-data/uploads/parse-cache.txt",
    )
    nested_payload = await conversation_workspace_module.delete_conversation_workspace_file(
        conversation_id,
        user_id="user_a",
        path="/mnt/user-data/uploads/2026/nested.csv",
    )

    assert orphan_payload["record_cleaned"] is False
    assert nested_payload["record_cleaned"] is False
    assert not orphan.exists()
    assert not nested.exists()
