import asyncio
import json
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessageChunk, ToolMessageChunk
from langgraph.checkpoint.memory import InMemorySaver

from apps.agent_app.agent_service.conversation import conversation_service
from apps.agent_app.agent_service.run.agent_inbox_service import ClaimedAgentMessages, agent_inbox_service
from apps.agent_app.agent_service.run.agent_run_event_service import agent_run_event_service
from apps.agent_app.agent_service.run.agent_run_runtime import agent_run_runtime
from apps.agent_app.agent_service.run.agent_stream_request import AgentStreamRequest
from apps.agent_app.agent_service.run.conversation_event_service import conversation_event_service
from apps.agent_app.routers.runtime import conversations as conversation_router
from apps.chat_data_app.services.query import actions as query_actions
from apps.chat_data_app.services.semantic.run import (
    semantic_model_repository,
    semantic_query_service,
)
from apps.chat_data_app.tests.api.conftest import FakeDatasourceManager, FakeSemanticConfigService


@pytest.fixture(autouse=True)
def _stub_conversation_event_writes(monkeypatch):
    handler_module = sys.modules[conversation_router._completion_handlers["chat_data"].__module__]
    run_contexts = {}
    event_queues = {}
    event_sequences = {}

    async def noop_event_write(**_kwargs):
        return None

    monkeypatch.setattr(conversation_event_service, "persist_user_message", noop_event_write)
    monkeypatch.setattr(conversation_event_service, "persist_turn", noop_event_write)

    async def start_run(*_args, **_kwargs):
        runtime_context = _args[3] if len(_args) > 3 else _kwargs.get("runtime_context") or {}
        run_contexts["run-test"] = runtime_context
        return "run-test", []

    async def no_messages(*_args, **_kwargs):
        return ClaimedAgentMessages("run-test", [])

    async def noop(*_args, **_kwargs):
        return None

    async def stream(*, run_id, last_event_id="0-0", is_disconnected=None):
        _ = last_event_id, is_disconnected
        queue = event_queues.setdefault(run_id, asyncio.Queue())
        while True:
            payload = await queue.get()
            event_sequences[run_id] = event_sequences.get(run_id, 0) + 1
            yield {
                "stream_id": f"test-{event_sequences[run_id]}-0",
                "payload": payload,
            }
            if payload.startswith("event: done\n"):
                return

    def submit(*, run_id, conversation_id, user_id, operator_name):
        async def run():
            queue = event_queues.setdefault(run_id, asyncio.Queue())
            context = run_contexts[run_id]
            # 对齐 Runtime 契约：生成器只产事实，结构化 done 由消费方（Runtime）收口发布。
            status = "finished"
            try:
                async for payload in handler_module._generate_chat_data_stream(
                    AgentStreamRequest(
                        thread_id=conversation_id,
                        user_query=context.get("query") or "",
                        user_id=user_id,
                        username=operator_name,
                        request=None,
                        model_id=context.get("model_id"),
                        file_selections=context.get("file_selections"),
                        enable_thinking=context.get("enable_thinking"),
                        skill_names=context.get("skill_names") or [],
                        options=context.get("options") or {},
                        file_ids=context.get("file_ids") or [],
                        run_id=run_id,
                        owner_token="test-owner",
                        adopted_messages=[],
                    )
                ):
                    if payload.startswith("event: question_requested"):
                        status = "waiting_user"
                    await queue.put(payload)
            except Exception:
                status = "failed"
            await queue.put(handler_module._format_sse("done", {"status": status}))

        asyncio.create_task(run())

    monkeypatch.setattr(agent_inbox_service, "start_run", start_run)
    monkeypatch.setattr(agent_inbox_service, "claim_pending_messages", no_messages)
    monkeypatch.setattr(agent_inbox_service, "mark_consumed", noop)
    monkeypatch.setattr(agent_inbox_service, "finish_run", noop)
    monkeypatch.setattr(agent_inbox_service, "complete_run", noop)
    monkeypatch.setattr(agent_inbox_service, "assert_run_owner", noop)
    monkeypatch.setattr(agent_run_runtime, "submit", submit)
    monkeypatch.setattr(agent_run_event_service, "stream", stream)

    async def fake_run_view(conversation_id, user_id, run_id):
        return {
            "id": run_id,
            "conversation_id": conversation_id,
            "status": "pending",
            "turn_id": run_id,
            "is_continuation": False,
            "next_run_id": None,
            "history_checkpoint": None,
            "pending_question": None,
            "create_time": "",
            "update_time": "",
        }

    async def fake_run_snapshot(conversation_id, user_id, run_id):
        return {
            "run_id": run_id,
            "conversation_id": conversation_id,
            "user_id": user_id,
            "status": "pending",
            "next_run_id": None,
            "history_checkpoint": None,
        }

    monkeypatch.setattr(agent_inbox_service, "get_run_view", fake_run_view)
    monkeypatch.setattr(agent_inbox_service, "get_run_snapshot", fake_run_snapshot)


def FakeMessageChunk(
    *,
    content="",
    msg_type="ai",
    tool_calls=None,
    tool_call_chunks=None,
    tool_call_id="",
    name="",
):
    """测试工厂：返回真实 LangChain 消息 Chunk。"""
    if msg_type == "human":
        return HumanMessageChunk(content=content)
    if msg_type == "tool":
        return ToolMessageChunk(content=content, tool_call_id=tool_call_id, name=name or None)
    normalized_tool_calls = [{**tool_call, "args": tool_call.get("args") or {}} for tool_call in tool_calls or []]
    return AIMessageChunk(
        content=content,
        tool_calls=normalized_tool_calls,
        tool_call_chunks=tool_call_chunks or [],
    )


class FakeGraph:
    def __init__(self, events):
        self.events = events
        self.initial_state = None

    async def astream(self, initial_state, config=None, stream_mode=None, context=None):
        self.initial_state = initial_state
        for event in self.events:
            yield event

    async def aget_state(self, _config):
        return SimpleNamespace(tasks=[], values={"token_usage": {"total_tokens": 7}})


@asynccontextmanager
async def fake_checkpointer():
    yield InMemorySaver()


def _patch_completion_dependencies(monkeypatch, graph):
    handler_module = sys.modules[conversation_router._completion_handlers["chat_data"].__module__]

    async def fake_get_agent_id(conversation_id, user_id=None):
        return "chat_data" if conversation_id.startswith("conv_") else None

    async def fake_get_or_create_conversation(agent_id, conversation_id, user_id):
        return conversation_id

    async def fake_get_datasource_id(_conversation_id, _user_id):
        return None

    async def fake_resolve_datasource_binding(_conversation_id, _user_id, requested_datasource_id):
        return requested_datasource_id

    monkeypatch.setattr(conversation_router.conversation, "get_agent_id", fake_get_agent_id)
    monkeypatch.setattr(conversation_router.conversation, "get_datasource_id", fake_get_datasource_id)
    monkeypatch.setattr(conversation_service, "resolve_datasource_binding", fake_resolve_datasource_binding)
    monkeypatch.setattr(conversation_service, "get_or_create_conversation", fake_get_or_create_conversation)
    monkeypatch.setattr(handler_module, "get_checkpointer", lambda: fake_checkpointer())
    monkeypatch.setattr(handler_module, "create_default_agent", lambda *_args, **_kwargs: graph)


def _post_completion(client, auth_headers, conversation_id, query, options=None):
    """旧 completion 调用改为「创建 run → 订阅 events」，返回事件流响应。"""
    run_response = client.post(
        f"/api/chatdata/conversations/{conversation_id}/runs",
        json={
            "agent_id": "chat_data",
            "query": query,
            "options": options or {"mode": "query", "datasource_id": "ds_a"},
        },
        headers=auth_headers,
    )
    assert run_response.status_code == 200, run_response.text
    payload = run_response.json()
    assert payload["status"] == "success", payload
    run_id = payload["data"]["id"]
    return client.get(
        f"/api/chatdata/conversations/{conversation_id}/runs/{run_id}/events",
        headers=auth_headers,
    )


def _tool_event_contents(stream_text: str) -> list[str]:
    """解析 SSE 工具事件中的原始工具结果。"""
    contents = []
    for event in stream_text.split("\n\n"):
        event_without_id = event.removeprefix(event.split("\n", 1)[0] + "\n") if event.startswith("id: ") else event
        if not event_without_id.startswith("event: tool\n"):
            continue
        payload = json.loads(event_without_id.split("data: ", 1)[1])
        contents.append(str(payload.get("content") or ""))
    return contents


def test_completion_api_streams_multi_tool_result_passthrough(client, auth_headers, monkeypatch):
    payload = {
        "success": True,
        "semantic_config_ids": ["cfg_order", "cfg_user"],
        "semantic_configs": {
            "cfg_order": {"id": "cfg_order", "name": "订单分析", "metrics": [{"name": "订单金额"}]},
            "cfg_user": {"id": "cfg_user", "name": "用户分析", "metrics": [{"name": "用户数"}]},
        },
    }
    graph = FakeGraph(
        [
            (
                FakeMessageChunk(
                    tool_calls=[{"id": "call_select", "name": "file_grep"}],
                ),
                {"langgraph_node": "model"},
            ),
            (
                FakeMessageChunk(
                    tool_call_chunks=[
                        {
                            "id": "call_select",
                            "name": "file_grep",
                            "args": json.dumps({"query": "查询订单金额和用户数"}, ensure_ascii=False),
                        }
                    ],
                ),
                {"langgraph_node": "model"},
            ),
            (
                FakeMessageChunk(
                    content="[file_grep]\n" + json.dumps(payload, ensure_ascii=False),
                    msg_type="tool",
                    tool_call_id="call_select",
                    name="file_grep",
                ),
                {"langgraph_node": "tools"},
            ),
            (
                FakeMessageChunk(content="已分别查询订单金额和用户数。"),
                {"langgraph_node": "model"},
            ),
        ]
    )
    _patch_completion_dependencies(monkeypatch, graph)

    response = _post_completion(client, auth_headers, "conv_retrieval_api", "查询订单金额和用户数")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    text = response.text
    assert "event: semantic_config_select_required" not in text
    assert "event: tool" in text
    assert '"semantic_config_ids": ["cfg_order", "cfg_user"]' in _tool_event_contents(text)[-1]
    assert "query_plan" not in text
    assert "cfg_order" in text
    assert "cfg_user" in text
    assert "已分别查询订单金额和用户数。" in text
    assert "event: message_end" in text
    assert text.rstrip().endswith('"status": "finished"}')

    assert "mode" not in graph.initial_state
    assert "execution_context" not in graph.initial_state
    assert graph.initial_state["messages"][0].additional_kwargs["timestamp"]


def test_completion_api_streams_single_tool_result_passthrough(client, auth_headers, monkeypatch):
    payload = {
        "success": True,
        "semantic_config_ids": ["cfg_order"],
        "semantic_configs": {
            "cfg_order": {
                "id": "cfg_order",
                "name": "订单分析",
                "metrics": [{"name": "订单金额", "expression": "SUM(orders.amount)"}],
            },
        },
    }
    graph = FakeGraph(
        [
            (
                FakeMessageChunk(tool_calls=[{"id": "call_select", "name": "file_grep"}]),
                {"langgraph_node": "model"},
            ),
            (
                FakeMessageChunk(
                    content="[file_grep]\n" + json.dumps(payload, ensure_ascii=False),
                    msg_type="tool",
                    tool_call_id="call_select",
                    name="file_grep",
                ),
                {"langgraph_node": "tools"},
            ),
        ]
    )
    _patch_completion_dependencies(monkeypatch, graph)

    response = _post_completion(client, auth_headers, "conv_selected_api", "查询订单金额")

    assert response.status_code == 200
    text = response.text
    assert "event: tool" in text
    assert '"semantic_config_ids": ["cfg_order"]' in _tool_event_contents(text)[-1]
    assert '"expression": "SUM(orders.amount)"' in _tool_event_contents(text)[-1]
    assert "event: semantic_config_selected" not in text
    assert "event: semantic_config_select_required" not in text


def test_completion_api_passes_explicit_skill_names_to_query_state(client, auth_headers, monkeypatch):
    graph = FakeGraph(
        [
            (
                FakeMessageChunk(content="完成"),
                {"langgraph_node": "model"},
            ),
        ]
    )
    _patch_completion_dependencies(monkeypatch, graph)

    response = _post_completion(
        client,
        auth_headers,
        "conv_skill_api",
        "查询订单金额",
        options={
            "mode": "query",
            "datasource_id": "ds_a",
            "skill_names": ["custom-query-skill", "custom-query-skill", "risk-query-skill"],
        },
    )

    assert response.status_code == 200
    assert "完成" in response.text
    human_message = graph.initial_state["messages"][0]
    assert human_message.additional_kwargs["skill_names"] == ["custom-query-skill", "risk-query-skill"]


class ToolCallingLLM:
    def __init__(self, tool_args):
        self.tool_args = tool_args
        self.calls = 0
        self.bound_tools = None

    def bind_tools(self, tools, **_kwargs):
        self.bound_tools = tools
        return self

    async def ainvoke(self, _messages):
        self.calls += 1
        # mcp_chatdata_query_execute 声明了 required_skills，必须先 load_skill 才能通过前置门禁，
        # 所以这里按真实模型的行为分两轮：先加载技能，再发起校验调用。
        if self.calls == 1:
            return AIMessage(
                content="",
                tool_calls=[{"id": "call_skill", "name": "load_skill", "args": {"name": "data-analyzing"}}],
            )
        if self.calls == 2:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_dsl",
                        "name": "mcp_chatdata_query_execute",
                        "args": {"action": "validate_dsl", "action_payload": self.tool_args},
                    }
                ],
            )
        return AIMessage(content="已生成 SQL。")


def test_completion_api_runs_real_validate_dsl_action_with_structured_having(client, auth_headers, monkeypatch):
    manager = FakeDatasourceManager()
    semantic_service = FakeSemanticConfigService(manager)
    datasource = manager.datasources["ds_a"]
    datasource["ds_tables"].append(
        {
            "table_name": "order_items",
            "description": "订单明细",
            "columns": [
                {"name": "order_id", "type": "int"},
                {"name": "amount", "type": "decimal"},
            ],
        }
    )
    config = datasource["semantic_configs"][0]
    config["metrics"] = [
        {"name": "出金总额", "expression": "SUM(orders.out_amount)", "table": "orders"},
        {"name": "销售额", "expression": "SUM(order_items.amount)", "table": "order_items"},
    ]
    config["dimensions"] = [
        {"name": "订单状态", "column": "status", "table": "orders", "logical_type": "text"},
    ]
    config["relationships"] = [
        {
            "left_table": "orders",
            "right_table": "order_items",
            "join_type": "left",
            "join_conditions": [{"left_column": "order_id", "right_column": "order_id"}],
            "relationship_type": "one_to_many",
        }
    ]
    tool_args = {
        "semantic_config_id": "cfg_a",
        "dsl": {
            "metrics": ["出金总额", "销售额"],
            "dimensions": ["订单状态"],
            "filters": [],
            "having": [
                {
                    "left": {"type": "metric", "name": "出金总额"},
                    "operator": ">",
                    "right": {
                        "type": "binary",
                        "operator": "*",
                        "left": {"type": "metric", "name": "销售额"},
                        "right": {"type": "literal", "value": 10},
                    },
                }
            ],
            "order_by": [],
        },
    }
    for module in (semantic_query_service, semantic_model_repository):
        monkeypatch.setattr(module, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(semantic_query_service, "get_semantic_config_service", lambda: semantic_service)
    monkeypatch.setattr(semantic_model_repository, "get_semantic_config_service", lambda: semantic_service)

    async def fake_load_semantic_model(*_args, **kwargs):
        assert kwargs["mode"] == "full"
        return dict(config)

    monkeypatch.setattr(query_actions, "load_semantic_model", fake_load_semantic_model)
    result = asyncio.run(
        query_actions.dispatch_query_action(
            action="validate_dsl",
            action_payload=tool_args,
            context=query_actions.QueryActionContext(
                datasource_id="ds_a",
                user_id="user_a",
                operator_name="测试用户",
            ),
        )
    )

    assert result.payload["success"] is True
    assert "LEFT JOIN order_items" in result.payload["sql"]
    assert "HAVING SUM(orders.out_amount) > (SUM(order_items.amount) * 10)" in result.payload["sql"]
