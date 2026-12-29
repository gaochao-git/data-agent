"""对象类型 source binding：物理表/View 校验、占用和详情补全。"""

from __future__ import annotations

import asyncio
import importlib
from typing import Any

import pytest

from apps.ontology_app.services.ontology.ontology_service import OntologyInvalidError, OntologyService

service_module = importlib.import_module("apps.ontology_app.services.ontology.ontology_service")


def _detail(*, status: str = "draft") -> dict[str, Any]:
    return {
        "id": 7,
        "object_type_name": "Order",
        "ontology_id": 3,
        "status": status,
        "properties": [
            {
                "property_name": "order_id",
                "value_type": "String",
                "is_identifier": True,
            },
            {
                "property_name": "amount",
                "value_type": "Decimal",
                "is_identifier": False,
            },
            {
                "property_name": "display_amount",
                "value_type": "Decimal",
                "derivation": {"kind": "expression", "expression": "amount * 2"},
            },
        ],
    }


def _table(*, kind: str = "table", amount_type: str = "decimal(18,2)") -> dict[str, Any]:
    return {
        "datasource_group_id": "group-1",
        "physical_table": "orders",
        "source_kind": kind,
        "columns": [
            {"name": "order_id", "type": "varchar(64)"},
            {"name": "amount", "type": amount_type},
        ],
        "column_types": {"order_id": "varchar(64)", "amount": amount_type},
        "member_datasource_ids": ["m1", "m2"],
        "member_count": 2,
    }


class _Dao:
    def __init__(self, detail: dict[str, Any] | None = None, conflicts: list[dict[str, Any]] | None = None):
        self.detail = detail or _detail()
        self.conflicts = conflicts or []
        self.saved: dict[str, Any] | None = None

    async def get_object_type_row_async(self, _name: str):
        return self.detail

    async def list_properties_async(self, _object_type_id: int):
        return list(self.detail.get("properties") or [])

    async def get_source_binding_async(self, _object_type_id: int):
        return None

    async def list_datasource_group_ids_by_ontology_async(
        self,
        _ontology_id: int,
        *,
        active_only: bool = True,
        exclude_object_type_id: int = 0,
    ):
        return []

    async def list_source_binding_conflicts_async(
        self,
        datasource_group_id: str,
        physical_table: str,
        *,
        ontology_id: int | None = None,
        exclude_object_type_id: int = 0,
    ):
        assert datasource_group_id == "group-1"
        assert physical_table == "orders"
        # 占用校验必须收敛到对象类型所在本体：跨本体可复用同一张表
        assert ontology_id == 3
        assert exclude_object_type_id == 7
        return list(self.conflicts)

    async def upsert_source_binding_async(self, object_type_id: int, **kwargs):
        assert object_type_id == 7
        self.saved = kwargs
        return kwargs


def _install_table(monkeypatch, table: dict[str, Any] | None) -> None:
    async def _get_table(_group_id: str, _table_name: str):
        return table

    monkeypatch.setattr(service_module, "get_group_table_async", _get_table)


def test_set_source_binding_success(monkeypatch):
    dao = _Dao()
    _install_table(monkeypatch, _table())

    result = asyncio.run(
        OntologyService(dao=dao).set_source_binding_async(
            "Order",
            {
                "datasource_group_id": "group-1",
                "physical_table": "orders",
                "source_kind": "table",
                "column_mappings": {"order_id": "order_id", "amount": "amount"},
            },
        )
    )

    assert result["physical_table"] == "orders"
    assert dao.saved == {
        "ontology_id": 3,
        "datasource_group_id": "group-1",
        "physical_table": "orders",
        "source_kind": "table",
        "column_mappings": {"order_id": "order_id", "amount": "amount"},
        "operator": "",
        "operator_name": "",
    }


def test_set_source_binding_accepts_view_when_metadata_says_view(monkeypatch):
    dao = _Dao()
    _install_table(monkeypatch, _table(kind="view"))

    result = asyncio.run(
        OntologyService(dao=dao).set_source_binding_async(
            "Order",
            {
                "datasource_group_id": "group-1",
                "physical_table": "orders",
                "source_kind": "view",
                "column_mappings": {"order_id": "order_id", "amount": "amount"},
            },
        )
    )

    assert result["source_kind"] == "view"


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"datasource_group_id": "", "physical_table": "orders", "source_kind": "table"}, "datasource_group_id"),
        ({"datasource_group_id": "group-1", "physical_table": "", "source_kind": "table"}, "physical_table"),
        (
            {
                "datasource_group_id": "group-1",
                "physical_table": "orders",
                "source_kind": "view",
            },
            "source_kind",
        ),
        (
            {
                "datasource_group_id": "group-1",
                "physical_table": "orders",
                "source_kind": "table",
                "column_mappings": ["bad"],
            },
            "column_mappings",
        ),
        (
            {
                "datasource_group_id": "group-1",
                "physical_table": "orders",
                "source_kind": "table",
                "column_mappings": {"ghost": "order_id"},
            },
            "对象属性不存在",
        ),
        (
            {
                "datasource_group_id": "group-1",
                "physical_table": "orders",
                "source_kind": "table",
                "column_mappings": {"order_id": "ghost"},
            },
            "物理列不存在",
        ),
        (
            {
                "datasource_group_id": "group-1",
                "physical_table": "orders",
                "source_kind": "table",
                "column_mappings": {"display_amount": "amount"},
            },
            "派生属性不映射物理列",
        ),
    ],
)
def test_set_source_binding_validation(monkeypatch, payload, message):
    _install_table(monkeypatch, _table())

    with pytest.raises(OntologyInvalidError, match=message):
        asyncio.run(OntologyService(dao=_Dao()).set_source_binding_async("Order", payload))


def test_set_source_binding_rejects_missing_table_and_occupied_source(monkeypatch):
    _install_table(monkeypatch, None)
    with pytest.raises(OntologyInvalidError, match="不存在物理表或 View"):
        asyncio.run(
            OntologyService(dao=_Dao()).set_source_binding_async(
                "Order",
                {
                    "datasource_group_id": "group-1",
                    "physical_table": "orders",
                    "source_kind": "table",
                    "column_mappings": {},
                },
            )
        )

    _install_table(monkeypatch, _table())
    with pytest.raises(OntologyInvalidError, match="已被本体内对象类型 Customer"):
        asyncio.run(
            OntologyService(
                dao=_Dao(conflicts=[{"object_type_id": 8, "object_type_name": "Customer"}])
            ).set_source_binding_async(
                "Order",
                {
                    "datasource_group_id": "group-1",
                    "physical_table": "orders",
                    "source_kind": "table",
                    "column_mappings": {},
                },
            )
        )


def test_set_source_binding_rejects_type_mismatch(monkeypatch):
    _install_table(monkeypatch, _table(amount_type="varchar(128)"))

    with pytest.raises(OntologyInvalidError, match="不兼容"):
        asyncio.run(
            OntologyService(dao=_Dao()).set_source_binding_async(
                "Order",
                {
                    "datasource_group_id": "group-1",
                    "physical_table": "orders",
                    "source_kind": "table",
                    "column_mappings": {"amount": "amount"},
                },
            )
        )


def test_certified_binding_requires_identifier_columns(monkeypatch):
    _install_table(monkeypatch, _table())

    with pytest.raises(OntologyInvalidError, match="必须覆盖全部标识属性"):
        asyncio.run(
            OntologyService(dao=_Dao(detail=_detail(status="certified"))).set_source_binding_async(
                "Order",
                {
                    "datasource_group_id": "group-1",
                    "physical_table": "orders",
                    "source_kind": "table",
                    "column_mappings": {"amount": "amount"},
                },
            )
        )


def test_require_certifiable_rejects_legacy_cross_group_ontology(monkeypatch):
    """发布态校验同样拦截历史跨数据源组，不允许带进 certified 物化范围。"""

    class _CrossGroupDao(_Dao):
        async def get_source_binding_async(self, _object_type_id: int):
            return {
                "datasource_group_id": "group-2",
                "physical_table": "orders",
                "source_kind": "table",
                "column_mappings": {"order_id": "order_id", "amount": "amount"},
            }

        async def list_datasource_group_ids_by_ontology_async(
            self,
            _ontology_id: int,
            *,
            active_only: bool = True,
            exclude_object_type_id: int = 0,
        ):
            assert active_only is False
            assert exclude_object_type_id == 7
            return ["group-1", "group-2"]

    _install_table(monkeypatch, _table())

    with pytest.raises(OntologyInvalidError, match="本体现有多个历史数据源组"):
        asyncio.run(OntologyService(dao=_CrossGroupDao())._require_certifiable("Order"))


def test_list_object_types_attaches_source_binding_in_one_batch():
    class Dao:
        async def list_object_types_async(self, _keyword, _status, _ontology_id):
            return [{"id": 7, "object_type_name": "Order"}, {"id": 8, "object_type_name": "Customer"}]

        async def list_source_bindings_async(self, object_type_ids):
            assert object_type_ids == [7, 8]
            return [
                {
                    "object_type_id": 7,
                    "datasource_group_id": "group-1",
                    "physical_table": "orders",
                    "source_kind": "view",
                    "column_mappings": {"order_id": "ORDER_ID"},
                }
            ]

    items = asyncio.run(OntologyService(dao=Dao()).list_object_types_async())

    assert items[0]["source_binding"] == {
        "object_type_id": 7,
        "datasource_group_id": "group-1",
        "physical_table": "orders",
        "source_kind": "view",
        "column_mappings": {"order_id": "ORDER_ID"},
    }
    assert "source_binding" not in items[1]
