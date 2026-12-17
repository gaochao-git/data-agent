"""数据源组物理表目录分支单测。"""

from __future__ import annotations

import asyncio

from apps.chat_data_app.services.datasource import table_catalog


class _FakeManager:
    def __init__(self, datasource):
        self._datasource = datasource
        self.calls: list[str] = []

    async def get_datasource_async(self, group_id):
        self.calls.append(group_id)
        return self._datasource


def _install_manager(monkeypatch, datasource):
    manager = _FakeManager(datasource)
    monkeypatch.setattr(table_catalog, "get_datasource_manager", lambda: manager)
    return manager


def _datasource(**overrides):
    datasource = {
        "group_id": " g1 ",
        "ds_tables": [
            {
                "table_name": "orders",
                "table_type": "VIEW",
                "primary_keys": ["order_id"],
                "columns": [
                    {"name": "order_id", "type": "varchar", "description": "主键", "nullable": False},
                    {"name": "amount", "hive_type": "decimal(10,2)"},
                    {"name": "note", "mysql_type": "text", "nullable": True},
                    {"name": "", "type": "ignored"},
                    "not-a-dict",
                ],
            },
            {"table_name": ""},
            {"table_name": "legacy"},
            "bad",
        ],
        "member_datasource_ids": [" m1 ", "", "m2"],
        "member_sources": [
            {"member_datasource_id": " m2 "},
            {"member_datasource_id": "m3"},
            {"member_datasource_id": ""},
            "bad",
        ],
    }
    datasource.update(overrides)
    return datasource


def test_get_group_table_catalog_empty_inputs(monkeypatch):
    _install_manager(monkeypatch, None)
    assert asyncio.run(table_catalog.get_group_table_catalog_async(" ")) == []
    assert asyncio.run(table_catalog.get_group_table_catalog_async("g1")) == []


def test_get_group_table_catalog_builds_details(monkeypatch):
    manager = _install_manager(monkeypatch, _datasource())
    catalog = asyncio.run(table_catalog.get_group_table_catalog_async("fallback"))
    assert manager.calls == ["fallback"]
    assert [item["physical_table"] for item in catalog] == ["orders", "legacy"]
    orders = catalog[0]
    assert orders["datasource_group_id"] == "g1"
    assert orders["source_kind"] == "view"
    assert orders["primary_keys"] == ["order_id"]
    assert orders["column_types"] == {
        "order_id": "varchar",
        "amount": "decimal(10,2)",
        "note": "text",
    }
    assert orders["columns"][1] == {
        "name": "amount",
        "type": "decimal(10,2)",
        "description": "",
        "nullable": True,
    }
    assert orders["member_datasource_ids"] == ["m1", "m2", "m3"]
    assert orders["member_count"] == 3
    # 旧缓存缺 table_type 时按 table 处理
    assert catalog[1]["source_kind"] == "table"


def test_get_group_table_catalog_falls_back_to_argument_group(monkeypatch):
    _install_manager(monkeypatch, _datasource(group_id=""))
    catalog = asyncio.run(table_catalog.get_group_table_catalog_async(" fallback "))
    assert catalog[0]["datasource_group_id"] == "fallback"


def test_get_group_table_async_variants(monkeypatch):
    manager = _install_manager(monkeypatch, _datasource())
    assert asyncio.run(table_catalog.get_group_table_async("", "orders")) is None
    assert asyncio.run(table_catalog.get_group_table_async("g1", " ")) is None
    found = asyncio.run(table_catalog.get_group_table_async("g1", "orders"))
    assert found is not None and found["physical_table"] == "orders"
    assert asyncio.run(table_catalog.get_group_table_async("g1", "missing")) is None
    assert manager.calls == ["g1", "g1"]
