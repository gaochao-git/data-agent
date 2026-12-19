"""Archify ERD 映射与 Node renderer 集成测试。"""

from __future__ import annotations

import shutil

import pytest

from apps.knowledge_app.services import archify_erd
from apps.knowledge_app.services.archify_erd import ArchifyErdError, build_archify_erd, render_archify_erd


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
