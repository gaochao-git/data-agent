"""MCP 对象目录工具与纯投影测试。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from apps.ontology_app.mcp import tools as tools_module
from apps.ontology_app.mcp.catalog import (
    build_object_type_detail_report,
    build_object_type_list_report,
    build_relation_list_report,
)

_ONTOLOGY_LABELS = {
    20: {"ontology_name": "fxch_demo1217", "display_name": "非现场demo1217"},
}


def _scoped_ctx() -> Any:
    request = SimpleNamespace(path_params={"ontology_name": "fxch_demo1217"})
    return SimpleNamespace(request_context=SimpleNamespace(meta={}, request=request))


def _binding(table: str, *, column_mappings: dict[str, str]) -> dict[str, Any]:
    return {
        "datasource_group_id": "ds_1",
        "physical_table": table,
        "source_kind": "table",
        "column_mappings": column_mappings,
        "columns": {name: name for name in ("cityid", "cityname", "district_id")},
        "column_types": {"cityid": "bigint", "cityname": "varchar(50)", "district_id": "bigint"},
        "members": [{"member_datasource_id": "ORG_CODE7"}],
    }


def _bundle() -> dict[str, Any]:
    return {
        "object_types": [
            {
                "id": 125,
                "object_type_name": "cities",
                "display_name": "城市",
                "description": "城市信息",
                "status": "certified",
                "ontology_id": 20,
                "source_binding": _binding("cities", column_mappings={"city_name": "cityname"}),
            },
            {
                "id": 126,
                "object_type_name": "districts",
                "display_name": "区域",
                "description": "",
                "status": "experimental",
                "ontology_id": 20,
                "source_binding": _binding("districts", column_mappings={"city_name": "cityname"}),
            },
        ],
        "properties": [
            {
                "id": 1,
                "object_type_id": 125,
                "property_name": "city_name",
                "display_name": "城市的名称",
                "description": "",
                "value_type": "String",
                "is_identifier": True,
                "is_title": True,
            },
            {
                "id": 2,
                "object_type_id": 126,
                "property_name": "city_name",
                "display_name": "所属城市",
                "description": "",
                "value_type": "String",
                "is_identifier": True,
                "is_title": True,
            },
        ],
        "relation_types": [
            {
                "id": 10,
                "relation_type_name": "cities_districts",
                "from_object_type_id": 125,
                "to_object_type_id": 126,
                "from_columns": ["city_name"],
                "to_columns": ["city_name"],
                "multiplicity": "one_to_many",
                "from_display_name": "城市",
                "to_display_name": "区域",
                "from_verbalize": "包含",
                "to_verbalize": "属于",
                "description": "",
                "status": "certified",
            }
        ],
    }


def test_list_report_returns_active_object_types_and_ontology() -> None:
    report = build_object_type_list_report(_bundle(), ontology_labels=_ONTOLOGY_LABELS)

    assert report["success"] is True
    assert report["count"] == 2
    cities = report["object_types"][0]
    assert cities["object_type"] == "cities"
    assert cities["display_name"] == "城市"
    assert cities["ontology"] == {
        "id": 20,
        "ontology_name": "fxch_demo1217",
        "display_name": "非现场demo1217",
    }
    assert cities["identifier_properties"] == ["city_name"]
    assert cities["title_property"] == "city_name"
    assert cities["property_count"] == 1
    assert cities["relation_count"] == 1
    assert cities["source_binding"] == {
        "datasource_group_id": "ds_1",
        "physical_table": "cities",
        "source_kind": "table",
        "member_datasource_ids": ["ORG_CODE7"],
    }
    assert "properties" not in cities
    assert "relations" not in cities


def test_detail_report_includes_properties_relations_and_physical_binding() -> None:
    report = build_object_type_detail_report(_bundle(), "cities", ontology_labels=_ONTOLOGY_LABELS)

    assert report["object_type"] == "cities"
    assert report["properties"] == [
        {
            "property": "city_name",
            "display_name": "城市的名称",
            "description": "",
            "value_type": "String",
            "is_identifier": True,
            "is_title": True,
            "source_column": "cityname",
            "derived": False,
        }
    ]
    relation = report["relations"][0]
    assert relation["relation_type_name"] == "cities_districts"
    assert relation["direction"] == "outgoing"
    assert relation["related_object_type"] == "districts"
    assert relation["multiplicity"] == "one_to_many"
    assert relation["from_properties"] == ["city_name"]
    assert relation["to_properties"] == ["city_name"]
    assert relation["physical_join"] == {
        "from_columns": ["cityname"],
        "to_columns": ["cityname"],
        "unresolved": False,
    }
    binding = report["source_binding"]
    assert binding["column_mappings"] == {"city_name": "cityname"}
    assert {
        "name": "cityname",
        "type": "varchar(50)",
    } in binding["physical_columns"]
    assert binding["member_datasource_ids"] == ["ORG_CODE7"]


def test_relation_list_report_lists_current_ontology_relations() -> None:
    report = build_relation_list_report(_bundle())

    assert report["success"] is True
    assert report["count"] == 1
    relation = report["relations"][0]
    assert relation["relation_type_name"] == "cities_districts"
    assert relation["from_object_type"] == "cities"
    assert relation["to_object_type"] == "districts"
    assert relation["multiplicity"] == "one_to_many"
    assert relation["from_properties"] == ["city_name"]
    assert relation["to_properties"] == ["city_name"]


def test_detail_report_reports_missing_and_ambiguous_object_types() -> None:
    with pytest.raises(ValueError, match="对象类型不存在"):
        build_object_type_detail_report(_bundle(), "missing")

    bundle = _bundle()
    bundle["object_types"].append(dict(bundle["object_types"][0], id=127, ontology_id=21))
    with pytest.raises(ValueError, match="同名定义"):
        build_object_type_detail_report(bundle, "cities")


def test_detail_report_exposes_backing_object_relation() -> None:
    bundle = _bundle()
    bundle["object_types"].append(
        {
            "id": 127,
            "object_type_name": "bridge",
            "display_name": "桥接",
            "description": "",
            "status": "certified",
            "ontology_id": 20,
            "source_binding": _binding("bridge", column_mappings={"city_name": "cityname"}),
        }
    )
    bundle["relation_types"].extend(
        [
            {
                "id": 20,
                "relation_type_name": "bridge_cities",
                "from_object_type_id": 127,
                "to_object_type_id": 125,
                "from_columns": ["city_name"],
                "to_columns": ["city_name"],
                "multiplicity": "many_to_one",
                "status": "certified",
            },
            {
                "id": 21,
                "relation_type_name": "bridge_districts",
                "from_object_type_id": 127,
                "to_object_type_id": 126,
                "from_columns": ["city_name"],
                "to_columns": ["city_name"],
                "multiplicity": "many_to_one",
                "status": "certified",
            },
            {
                "id": 22,
                "relation_type_name": "cities_districts_backed",
                "relation_kind": "backing_object",
                "from_object_type_id": 125,
                "to_object_type_id": 126,
                "backing_object_type_id": 127,
                "left_to_backing_link_type_id": 20,
                "backing_to_right_link_type_id": 21,
                "from_columns": [],
                "to_columns": [],
                "multiplicity": "many_to_many",
                "status": "certified",
            },
        ]
    )
    report = build_object_type_detail_report(bundle, "cities", ontology_labels=_ONTOLOGY_LABELS)
    relation = next(item for item in report["relations"] if item["relation_type_name"] == "cities_districts_backed")
    assert relation["relation_kind"] == "backing_object"
    assert relation["direction"] == "outgoing"
    assert relation["related_object_type"] == "districts"
    assert relation["backing_object_type_id"] == 127
    assert relation["backing_object_type"] == "bridge"
    assert relation["left_to_backing_link_type"] == "bridge_cities"
    assert relation["backing_to_right_link_type"] == "bridge_districts"


def test_ontology_server_registers_catalog_tools() -> None:
    tools = asyncio.run(tools_module.build_server("ontology").list_tools())
    names = {tool.name for tool in tools}
    assert names == {
        "mcp_ontology_catalog",
        "mcp_ontology_datasource",
        "mcp_ontology_query_dsl",
        "mcp_ontology_query_sql",
        "mcp_ontology_object_detail",
        "mcp_ontology_help",
    }


def test_catalog_tools_require_access_and_return_datasource_id(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    async def fake_require(ctx: Any, datasource_id: str, **kwargs: Any) -> Any:
        calls.append(datasource_id)
        return SimpleNamespace(normalized_datasource_id=datasource_id, datasource_id=datasource_id)

    async def fake_ontology(name: str) -> dict[str, Any]:
        return {"id": 20, "ontology_name": name, "display_name": "非现场demo1217"}

    async def fake_group_ids(name: str) -> list[str]:
        return ["ds_1"]

    async def fake_bundle(datasource_id: str) -> dict[str, Any]:
        assert datasource_id == "ds_1"
        return _bundle()

    async def fake_labels() -> dict[int, dict[str, str]]:
        return _ONTOLOGY_LABELS

    monkeypatch.setattr(tools_module, "_require_datasource_access", fake_require)
    monkeypatch.setattr(tools_module, "load_domain_ontology_bundle_async", fake_bundle)
    monkeypatch.setattr(tools_module, "_load_ontology_labels", fake_labels)
    monkeypatch.setattr(tools_module.ontology_service, "get_ontology_async", fake_ontology)
    monkeypatch.setattr(tools_module.ontology_service, "list_ontology_datasource_group_ids_async", fake_group_ids)

    ctx: Any = _scoped_ctx()
    listed = json.loads(asyncio.run(tools_module.ontology_list_object_types(ctx, "ds_1")))
    assert calls == ["ds_1"]
    assert listed["datasource_id"] == "ds_1"
    assert listed["usage"].startswith("先按用户问题")

    described = json.loads(asyncio.run(tools_module.ontology_describe_object_type(ctx, "ds_1", "cities")))
    assert described["datasource_id"] == "ds_1"
    assert described["properties"][0]["source_column"] == "cityname"
    assert "mcp_ontology_query_sql" in described["usage"]


def test_ontology_catalog_lists_relations(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_require(ctx: Any, datasource_id: str, **kwargs: Any) -> Any:
        return SimpleNamespace(normalized_datasource_id=datasource_id, datasource_id=datasource_id)

    async def fake_ontology(name: str) -> dict[str, Any]:
        return {"id": 20, "ontology_name": name, "display_name": "非现场demo1217"}

    async def fake_group_ids(name: str) -> list[str]:
        return ["ds_1"]

    async def fake_bundle(datasource_id: str) -> dict[str, Any]:
        assert datasource_id == "ds_1"
        return _bundle()

    async def fake_labels() -> dict[int, dict[str, str]]:
        return _ONTOLOGY_LABELS

    monkeypatch.setattr(tools_module, "_require_datasource_access", fake_require)
    monkeypatch.setattr(tools_module, "load_domain_ontology_bundle_async", fake_bundle)
    monkeypatch.setattr(tools_module, "_load_ontology_labels", fake_labels)
    monkeypatch.setattr(tools_module.ontology_service, "get_ontology_async", fake_ontology)
    monkeypatch.setattr(tools_module.ontology_service, "list_ontology_datasource_group_ids_async", fake_group_ids)

    report = json.loads(asyncio.run(tools_module.ontology_catalog(_scoped_ctx(), "list_relations", "ds_1")))
    assert report["count"] == 1
    assert report["relations"][0]["relation_type_name"] == "cities_districts"
    assert report["relations"][0]["from_object_type"] == "cities"


def test_catalog_tools_filter_to_current_ontology(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_require(ctx: Any, datasource_id: str, **kwargs: Any) -> Any:
        return SimpleNamespace(normalized_datasource_id=datasource_id, datasource_id=datasource_id)

    async def fake_ontology(name: str) -> dict[str, Any]:
        return {"id": 20, "ontology_name": name, "display_name": "非现场demo1217"}

    async def fake_group_ids(name: str) -> list[str]:
        return ["ds_1"]

    bundle = _bundle()
    bundle["object_types"].append(
        {
            "id": 128,
            "object_type_name": "foreign_object",
            "display_name": "其他本体对象",
            "description": "",
            "status": "certified",
            "ontology_id": 21,
            "source_binding": _binding("foreign_objects", column_mappings={"city_name": "cityname"}),
        }
    )

    async def fake_bundle(datasource_id: str) -> dict[str, Any]:
        return bundle

    async def fake_labels() -> dict[int, dict[str, str]]:
        return _ONTOLOGY_LABELS

    monkeypatch.setattr(tools_module, "_require_datasource_access", fake_require)
    monkeypatch.setattr(tools_module, "load_domain_ontology_bundle_async", fake_bundle)
    monkeypatch.setattr(tools_module, "_load_ontology_labels", fake_labels)
    monkeypatch.setattr(tools_module.ontology_service, "get_ontology_async", fake_ontology)
    monkeypatch.setattr(tools_module.ontology_service, "list_ontology_datasource_group_ids_async", fake_group_ids)

    ctx: Any = _scoped_ctx()
    listed = json.loads(asyncio.run(tools_module.ontology_list_object_types(ctx, "ds_1")))
    assert {item["object_type"] for item in listed["object_types"]} == {"cities", "districts"}
    with pytest.raises(ToolError, match="对象类型不存在"):
        asyncio.run(tools_module.ontology_describe_object_type(ctx, "ds_1", "foreign_object"))
