"""Archify ERD 映射与 Node renderer 集成测试。"""

from __future__ import annotations

import json
import shutil

import pytest

from apps.knowledge_app.services import archify_erd
from apps.knowledge_app.services.archify_erd import (
    ArchifyErdError,
    build_archify_erd,
    build_archify_native_document,
    render_archify_erd,
    render_archify_view,
)
from apps.knowledge_app.services.knowledge_views import (
    KnowledgeViewError,
    _normalize_kind,
    generate_wiki_view,
    normalize_view_payload,
)


def _view() -> dict:
    return {
        "id": "view-er-test",
        "kind": "er",
        "title": "订单库 ER 图",
        "summary": "订单和用户的表结构",
        "data": {
            "nodes": [
                {
                    "id": "orders",
                    "label": "orders",
                    "columns": [
                        {"name": "id", "type": "bigint", "primary_key": True, "nullable": False},
                        {"name": "user_id", "type": "bigint", "nullable": True},
                    ],
                },
                {
                    "id": "users",
                    "label": "users",
                    "columns": [{"name": "id", "type": "bigint", "primary_key": True, "nullable": False}],
                },
            ],
            "edges": [
                {
                    "id": "fk1",
                    "source": "orders",
                    "target": "users",
                    "relation": "many_to_one",
                    "label": "下单用户",
                    "source_columns": ["user_id"],
                    "target_columns": ["id"],
                }
            ],
        },
    }


def test_build_archify_erd_maps_tables_keys_and_cardinality() -> None:
    document = build_archify_erd(_view())

    assert document["diagram_type"] == "erd" and document["schema_version"] == 1
    assert document["meta"]["locale"] == "zh-CN"
    entities = {entity["label"]: entity for entity in document["entities"]}
    order_id = entities["orders"]["attributes"][0]
    user_fk = entities["orders"]["attributes"][1]
    assert order_id["key"] == "pk"
    assert user_fk["key"] == "fk" and user_fk["references"] == "e2.id"
    relationship = document["relationships"][0]
    assert relationship["from"] == "e1" and relationship["to"] == "e2"
    assert relationship["fromCardinality"] == "many" and relationship["toCardinality"] == "one"
    assert relationship["label"] == "下单用户"
    assert relationship["fromOptional"] is True


@pytest.mark.asyncio
async def test_render_archify_erd_returns_standalone_html() -> None:
    if not shutil.which("node"):
        pytest.skip("当前环境没有 node，跳过 Archify ERD 渲染集成测试")
    html = await render_archify_erd(_view())
    assert "<!DOCTYPE html>" in html
    assert "<svg" in html
    assert "订单库 ER 图" in html


@pytest.mark.asyncio
async def test_render_archify_erd_requires_node(monkeypatch) -> None:
    monkeypatch.setattr(archify_erd.shutil, "which", lambda _name: None)
    with pytest.raises(ArchifyErdError, match="Node.js"):
        await render_archify_erd(_view())


def _architecture_payload() -> dict:
    return {
        "kind": "architecture",
        "title": "支付系统架构",
        "summary": "支付、数据库与外部渠道",
        "components": [
            {"id": "user", "type": "external", "label": "用户"},
            {"id": "api", "type": "backend", "label": "支付 API"},
            {"id": "db", "type": "database", "label": "业务数据库"},
        ],
        "boundaries": [{"kind": "region", "label": "业务内网", "wraps": ["api", "db"]}],
        "connections": [{"from": "user", "to": "api", "label": "HTTPS"}, {"from": "api", "to": "db", "label": "SQL"}],
    }


def _workflow_payload() -> dict:
    return {
        "kind": "workflow",
        "title": "支付审批工作流",
        "summary": "提交、审核、准入",
        "lanes": [{"id": "app", "label": "申请方"}, {"id": "rev", "label": "审核方"}],
        "phases": [
            {"id": "submit", "label": "提交", "nodeIds": ["apply", "submit"]},
            {"id": "approve", "label": "审核", "nodeIds": ["review"]},
        ],
        "mainPath": ["apply", "submit", "review"],
        "nodes": [
            {"id": "apply", "lane": "app", "type": "frontend", "label": "填写申请"},
            {"id": "submit", "lane": "app", "type": "backend", "label": "提交材料"},
            {"id": "review", "lane": "rev", "type": "security", "label": "合规审核"},
        ],
        "edges": [
            {"from": "apply", "to": "submit", "role": "main"},
            {"from": "submit", "to": "review", "role": "main"},
        ],
    }


def test_normalize_architecture_view_schema_and_auto_layout() -> None:
    wiki = {"title": "支付系统", "summary": "", "content": "支付 API 读写数据库"}
    normalized = normalize_view_payload(_architecture_payload(), wiki=wiki, instruction="生成系统架构图")

    assert normalized["kind"] == "architecture"
    assert set(normalized["data"]) == {"components", "boundaries", "connections"}
    document = build_archify_native_document({**normalized, "id": "view-arch"})
    assert document["diagram_type"] == "architecture"
    assert document["schema_version"] == 1
    assert document["layout"] == {"mode": "auto"}
    assert document["meta"]["title"] == "支付系统架构"
    assert document["meta"]["output"] == "view-arch.html"


def test_normalize_architecture_view_rejects_bad_component_type() -> None:
    payload = _architecture_payload()
    payload["components"][0]["type"] = "not-a-type"
    with pytest.raises(KnowledgeViewError, match="Archify schema"):
        normalize_view_payload(
            payload, wiki={"title": "支付系统", "summary": "", "content": ""}, instruction="生成架构图"
        )


def test_normalize_workflow_view_and_auto_layout_document() -> None:
    wiki = {"title": "支付审批", "summary": "", "content": "申请提交后审核"}
    normalized = normalize_view_payload(_workflow_payload(), wiki=wiki, instruction="生成工作流程图")

    assert normalized["kind"] == "workflow"
    assert set(normalized["data"]) == {"lanes", "phases", "mainPath", "nodes", "edges"}
    document = build_archify_native_document({**normalized, "id": "view-flow"})
    assert document["schema_version"] == 2
    assert document["layout"] == {"mode": "auto"}
    assert document["phases"][0]["nodeIds"] == ["apply", "submit"]


def test_workflow_instruction_is_not_rejected_as_old_flowchart() -> None:
    assert _normalize_kind(None, "生成工作流程图", None) == "workflow"


@pytest.mark.asyncio
async def test_generate_workflow_view_from_instruction(monkeypatch) -> None:
    from types import SimpleNamespace

    class FakeLLM:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps(_workflow_payload(), ensure_ascii=False))

    monkeypatch.setattr(
        "apps.knowledge_app.services.knowledge_views.model_runtime.create_llm", lambda **kwargs: FakeLLM()
    )
    view = await generate_wiki_view(
        {"id": "wiki-wf", "title": "支付审批", "summary": "", "content": "申请提交后审核"},
        instruction="生成工作流程图",
    )
    assert view["kind"] == "workflow"


@pytest.mark.asyncio
async def test_render_archify_architecture_and_workflow_html() -> None:
    if not shutil.which("node"):
        pytest.skip("当前环境没有 node，跳过 Archify 渲染集成测试")
    views = [
        normalize_view_payload(_architecture_payload(), wiki={"title": "支付系统"}, instruction="生成架构图"),
        normalize_view_payload(_workflow_payload(), wiki={"title": "支付审批"}, instruction="生成工作流图"),
    ]
    for view in views:
        html = await render_archify_view(view)
        assert "<!DOCTYPE html>" in html
        assert "<svg" in html
