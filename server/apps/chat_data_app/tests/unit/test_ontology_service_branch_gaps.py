"""本体服务内部校验与状态机分支单测（补齐主链路未覆盖分支）。"""

from __future__ import annotations

import asyncio
import importlib
from contextlib import asynccontextmanager

import pytest

from apps.chat_data_app.services.ontology.errors import (
    OntologyInvalidError,
    OntologyNotFoundError,
    OntologyStateInvalidError,
)

service_module = importlib.import_module("apps.chat_data_app.services.ontology.ontology_service")
S = service_module.OntologyService


@pytest.fixture(autouse=True)
def _no_db_transaction(monkeypatch):
    """写方法带事务装饰器，这里用无 DB 的事务作用域替换。"""

    @asynccontextmanager
    async def _scope():
        yield None

    monkeypatch.setattr(service_module, "transaction_scope", _scope)


class FakeDao:
    """按需配置返回值的最小 DAO 替身（未配置的方法返回 None/空）。"""

    def __init__(self, **kwargs):
        self.object_type = kwargs.get("object_type")
        self.properties = kwargs.get("properties") or []
        self.binding = kwargs.get("binding")
        self.relations = kwargs.get("relations") or []
        self.relations_for_type = kwargs.get("relations_for_type") or []
        self.derivation_refs = kwargs.get("derivation_refs") or []
        self.object_names = kwargs.get("object_names") or []
        self.objects_by_ids = kwargs.get("objects_by_ids") or {}
        self.relation_row = kwargs.get("relation_row")
        self.ontology_row = kwargs.get("ontology_row")
        self.ontology_by_id = kwargs.get("ontology_by_id")
        self.conflicts = kwargs.get("conflicts") or []
        self.object_types = kwargs.get("object_types") or []
        self.saved_source_binding: dict | None = None
        self.calls: list[tuple] = []

    async def list_object_types_async(self, *_args):
        return list(self.object_types)

    async def list_source_bindings_async(self, ids):
        self.calls.append(("list_source_bindings", tuple(ids)))
        return [{"object_type_id": 7, "physical_table": "orders"}]

    async def get_object_type_row_async(self, name, include_deleted=False, **_kwargs):
        return self.object_type

    async def list_properties_async(self, object_type_id):
        return list(self.properties)

    async def get_source_binding_async(self, object_type_id):
        return self.binding

    async def list_source_binding_conflicts_async(self, *_args, **_kwargs):
        return list(self.conflicts)

    async def upsert_source_binding_async(self, object_type_id, **kwargs):
        self.saved_source_binding = kwargs
        return kwargs

    async def get_ontology_row_async(self, name, include_deleted=False):
        return self.ontology_row

    async def upsert_ontology_async(self, name, payload, **kwargs):
        return kwargs

    async def count_objects_by_ontology_ids_async(self, ids):
        return {int(ids[0]): 0}

    async def soft_delete_ontology_async(self, *_args, **_kwargs):
        return None

    async def get_ontology_row_by_id_async(self, ontology_id):
        return self.ontology_by_id

    async def list_relations_for_object_type_async(self, object_type_id):
        return list(self.relations_for_type)

    async def list_derivation_properties_async(self):
        return list(self.derivation_refs)

    async def soft_delete_relation_async(self, *_args, **_kwargs):
        return None

    async def list_object_type_names_async(self):
        return list(self.object_names)

    async def get_objects_by_ids_async(self, ids):
        return dict(self.objects_by_ids)

    async def list_relations_async(self, keyword="", **_kwargs):
        return list(self.relations)

    async def get_relation_row_async(self, name, include_deleted=False, **_kwargs):
        return self.relation_row

    async def upsert_relation_async(self, name, payload, **kwargs):
        return payload

    async def set_relations_status_async(self, ids, status, operator, operator_name):
        self.calls.append(("set_relations_status", tuple(ids), status))

    async def upsert_object_type_async(self, name, payload, **kwargs):
        return payload

    async def soft_delete_object_type_async(self, *_args, **_kwargs):
        return None

    async def replace_properties_async(self, *_args, **_kwargs):
        return None


def _svc(**kwargs):
    return S(dao=FakeDao(**kwargs))


def _table(**overrides):
    table = {
        "datasource_group_id": "g1",
        "physical_table": "orders",
        "source_kind": "table",
        "columns": [
            {"name": "order_id", "type": "varchar(64)"},
            {"name": "amount", "type": "decimal(18,2)"},
        ],
        "column_types": {"order_id": "varchar(64)", "amount": "decimal(18,2)"},
        "member_datasource_ids": ["m1"],
        "member_count": 1,
    }
    table.update(overrides)
    return table


def _props():
    return [
        {"property_name": "order_id", "value_type": "String", "is_identifier": True},
        {"property_name": "amount", "value_type": "Decimal"},
        {"property_name": "ts", "value_type": "DateTime"},
        {"property_name": "computed", "value_type": "Decimal", "derivation": {"kind": "expression"}},
    ]


def test_property_type_compatibility_branches():
    op = service_module._ensure_property_type_compatible
    op("p", "c", "", "String")
    op("p", "c", "varchar(10)", "")
    op("p", "c", "varchar(10)", "String")
    op("p", "c", "varchar(10)", "enum")
    with pytest.raises(OntologyInvalidError, match="不兼容"):
        op("p", "c", "varchar(10)", "Integer")
    with pytest.raises(OntologyInvalidError, match="只能映射 String"):
        op("p", "c", "int", "enum")


def test_validate_binding_item_branches():
    base = {
        "derived_names": {"computed"},
        "property_names": {"order_id", "amount"},
        "physical_columns": {"order_id", "amount"},
        "physical_column_types": {"order_id": "varchar(64)", "amount": "decimal"},
        "property_value_types": {"order_id": "String", "amount": "Decimal"},
    }
    with pytest.raises(OntologyInvalidError, match="派生属性不映射物理列"):
        service_module._validate_binding_item("computed", "order_id", **base)
    with pytest.raises(OntologyInvalidError, match="对象属性不存在"):
        service_module._validate_binding_item("ghost", "order_id", **base)
    with pytest.raises(OntologyInvalidError, match="物理列不存在"):
        service_module._validate_binding_item("order_id", "ghost", **base)
    with pytest.raises(OntologyInvalidError, match="不兼容"):
        service_module._validate_binding_item(
            "amount",
            "order_id",
            **{**base, "property_value_types": {"amount": "Integer"}},
        )
    service_module._validate_binding_item("order_id", "order_id", **base)


def test_list_object_types_empty_and_without_binding_lister():
    assert asyncio.run(_svc().list_object_types_async()) == []

    class MinimalDao:
        async def list_object_types_async(self, *_args):
            return [{"id": 1, "object_type_name": "Order"}]

    service = S(dao=MinimalDao())
    assert asyncio.run(service.list_object_types_async()) == [{"id": 1, "object_type_name": "Order"}]


def test_list_object_types_attaches_bindings():
    dao = FakeDao(object_types=[{"id": 7, "object_type_name": "Order"}, {"id": 0}])
    items = asyncio.run(S(dao=dao).list_object_types_async())
    assert items[0]["source_binding"]["physical_table"] == "orders"
    assert dao.calls == [("list_source_bindings", (7,))]


def test_get_object_type_without_binding_getter(monkeypatch):
    class MinimalDao:
        async def get_object_type_row_async(self, name, **_kwargs):
            return {"id": 1, "object_type_name": "Order"} if name == "Order" else None

        async def list_properties_async(self, _id):
            return [{"property_name": "order_id"}]

    data = asyncio.run(S(dao=MinimalDao()).get_object_type_async("Order"))
    assert data["source_binding"] is None
    assert data["properties"] == [{"property_name": "order_id"}]
    assert asyncio.run(S(dao=MinimalDao()).get_object_type_async("Missing")) is None


def test_get_object_type_enriches_binding(monkeypatch):
    async def fake_table(_group, _table_name):
        return _table(source_kind="view", member_count=2, member_datasource_ids=["m1", "m2"])

    monkeypatch.setattr(service_module, "get_group_table_async", fake_table)
    dao = FakeDao(object_type={"id": 7}, binding={"datasource_group_id": "g1", "physical_table": "orders"})
    data = asyncio.run(S(dao=dao).get_object_type_async("Order"))
    assert data["source_binding"]["source_kind"] == "view"
    assert data["source_binding"]["member_count"] == 2
    assert data["source_binding"]["column_types"] == {"order_id": "varchar(64)", "amount": "decimal(18,2)"}


def test_get_object_type_skips_enrichment_when_table_missing(monkeypatch):
    async def missing_table(_group, _table):
        return None

    monkeypatch.setattr(service_module, "get_group_table_async", missing_table)
    dao = FakeDao(object_type={"id": 7}, binding={"datasource_group_id": "g1", "physical_table": "orders"})
    data = asyncio.run(S(dao=dao).get_object_type_async("Order"))
    assert data["source_binding"] == {"datasource_group_id": "g1", "physical_table": "orders"}


def test_attach_property_dictionaries_branches(monkeypatch):
    async def get_object_type(*_args, **_kwargs):
        return {"properties": _props(), "properties_orig": True}

    service = _svc()
    properties = [
        {"property_name": "order_id", "derivation": {"kind": "x"}},
        {"property_name": "amount"},
        {"property_name": "ghost"},
    ]
    # 无 datasource_group_id 直接返回
    asyncio.run(service._attach_property_dictionaries_async(properties, {}, {}))

    class BrokenManager:
        async def get_datasource_column_dicts_async(self, _group):
            raise RuntimeError("db down")

    monkeypatch.setattr(service_module, "get_datasource_manager", lambda: BrokenManager())
    asyncio.run(service._attach_property_dictionaries_async(properties, {"datasource_group_id": "g1"}, {}))

    class EmptyManager:
        async def get_datasource_column_dicts_async(self, _group):
            return {}

    monkeypatch.setattr(service_module, "get_datasource_manager", lambda: EmptyManager())
    asyncio.run(service._attach_property_dictionaries_async(properties, {"datasource_group_id": "g1"}, {}))

    class Manager:
        async def get_datasource_column_dicts_async(self, _group):
            return {("orders", "amount"): {"unit": "元"}}

    async def broken_resolve(_raw):
        raise RuntimeError("enum down")

    monkeypatch.setattr(service_module, "get_datasource_manager", lambda: Manager())
    binding = {"datasource_group_id": "g1", "column_mappings": {"amount": "amount"}}
    monkeypatch.setattr(service_module.global_enum_service, "resolve_column_dicts_async", broken_resolve)
    asyncio.run(service._attach_property_dictionaries_async(properties, binding, _table()))
    assert properties[1]["dictionary"] == {"unit": "元"}
    assert properties[1]["dictionary_source"]["table"] == "orders"
    assert "dictionary" not in properties[0]
    assert "dictionary" not in properties[2]
    assert get_object_type is not None


def test_ensure_source_table_not_reused():
    service = _svc(conflicts=[])
    asyncio.run(service._ensure_source_table_not_reused_async("g1", "orders", 7))
    service = _svc(conflicts=[{"object_type_name": "Customer"}])
    with pytest.raises(OntologyInvalidError, match="已被对象类型 Customer 绑定"):
        asyncio.run(service._ensure_source_table_not_reused_async("g1", "orders", 7))


def test_validate_source_binding_columns_branches():
    detail = {"properties": _props()}
    with pytest.raises(OntologyInvalidError, match="必须是对象"):
        S._validate_source_binding_columns(detail, _table(), ["bad"])
    with pytest.raises(OntologyInvalidError, match="派生属性不映射物理列"):
        S._validate_source_binding_columns(detail, _table(), {"computed": "amount"})
    normalized = S._validate_source_binding_columns(detail, _table(), {"order_id": "order_id", "amount": "amount"})
    assert normalized == {"order_id": "order_id", "amount": "amount"}


def test_validate_write_mode_binding():
    async def run(existing, payload, binding=None):
        await _svc(binding=binding)._validate_write_mode_binding(existing, payload)

    asyncio.run(run(None, {"write_mode": "action_created"}))
    asyncio.run(run({"id": 1}, {"write_mode": "read_only"}))
    asyncio.run(run({"id": 1}, {"write_mode": "action_created"}))
    with pytest.raises(OntologyInvalidError, match="不能改为动作对象"):
        asyncio.run(run({"id": 1}, {"write_mode": "action_created"}, binding={"physical_table": "x"}))


def test_validate_conflict_resolution_branches():
    asyncio.run(_run_conflict({"conflict_resolution": "apply_user_edits"}, []))
    with pytest.raises(OntologyInvalidError, match="动作对象"):
        asyncio.run(
            _run_conflict({"conflict_resolution": "apply_most_recent_value", "write_mode": "action_created"}, [])
        )
    with pytest.raises(OntologyInvalidError, match="必须配置 conflict_timestamp_property"):
        asyncio.run(_run_conflict({"conflict_resolution": "apply_most_recent_value"}, []))
    with pytest.raises(OntologyInvalidError, match="时间戳属性不存在"):
        asyncio.run(
            _run_conflict({"conflict_resolution": "apply_most_recent_value", "conflict_timestamp_property": "ts"}, [])
        )
    with pytest.raises(OntologyInvalidError, match="必须是存储属性"):
        asyncio.run(
            _run_conflict(
                {"conflict_resolution": "apply_most_recent_value", "conflict_timestamp_property": "computed"},
                _props(),
            )
        )
    with pytest.raises(OntologyInvalidError, match="必须为 DateTime"):
        asyncio.run(
            _run_conflict(
                {"conflict_resolution": "apply_most_recent_value", "conflict_timestamp_property": "amount"},
                _props(),
            )
        )
    asyncio.run(
        _run_conflict({"conflict_resolution": "apply_most_recent_value", "conflict_timestamp_property": "ts"}, _props())
    )


async def _run_conflict(payload, properties):
    return S._validate_conflict_resolution(payload, properties)


def test_validate_conflict_timestamp_binding():
    asyncio.run(_run_ts_binding({"conflict_resolution": "apply_user_edits"}, {}))
    with pytest.raises(OntologyInvalidError, match="必须绑定到数据源列"):
        asyncio.run(
            _run_ts_binding(
                {"conflict_resolution": "apply_most_recent_value", "conflict_timestamp_property": "ts"},
                {"order_id": "order_id"},
            )
        )
    asyncio.run(
        _run_ts_binding(
            {"conflict_resolution": "apply_most_recent_value", "conflict_timestamp_property": "ts"},
            {"ts": "ts"},
        )
    )


async def _run_ts_binding(detail, mappings):
    return S._validate_conflict_timestamp_binding(detail, mappings)


def test_set_source_binding_missing_detail_and_action_object(monkeypatch):
    service = _svc(object_type=None)
    with pytest.raises(OntologyNotFoundError, match="对象类型不存在"):
        asyncio.run(service.set_source_binding_async("Order", {}))

    service = _svc(object_type={"id": 7, "write_mode": "action_created"})
    with pytest.raises(OntologyInvalidError, match="动作对象"):
        asyncio.run(service.set_source_binding_async("Order", {}))


def test_set_source_binding_integrity_error(monkeypatch):
    async def fake_table(_group, _table_name):
        return _table()

    monkeypatch.setattr(service_module, "get_group_table_async", fake_table)
    dao = FakeDao(
        object_type={"id": 7, "write_mode": "read_only"},
        properties=[
            {"property_name": "order_id", "value_type": "String"},
            {"property_name": "amount", "value_type": "Decimal"},
        ],
    )

    async def raising(*_args, **_kwargs):
        raise service_module.IntegrityError("stmt", {}, Exception("dup"))

    dao.upsert_source_binding_async = raising
    with pytest.raises(service_module.OntologyAlreadyExistsError, match="物理来源已绑定其他对象类型"):
        asyncio.run(
            S(dao=dao).set_source_binding_async(
                "Order",
                {
                    "datasource_group_id": "g1",
                    "physical_table": "orders",
                    "source_kind": "table",
                    "column_mappings": {"order_id": "order_id", "amount": "amount"},
                },
            )
        )


def test_validate_relation_column_problems():
    problems = S._relation_column_problems(["ghost"], {"ghost"})
    assert problems == ["引用了被移除的属性 ghost"]
    assert S._relation_column_problems(["a"], set()) == []
    assert S._relation_column_problems(["a"], set(), True, {"b"}) == ["不再是标识属性（主键组合变更）: a"]
    assert S._relation_column_problems(["b"], set(), True, {"b"}) == []


def test_enforce_relation_column_guard_raises():
    service = _svc(
        properties=[],
        relations_for_type=[
            {"relation_type_name": "r", "from_object_type_id": 7, "from_columns": ["ghost"]},
        ],
    )
    with pytest.raises(OntologyInvalidError, match="破坏关系类型 r"):
        asyncio.run(
            service._enforce_relation_column_guard(
                {"id": 7},
                [{"property_name": "ghost"}],
                [],
                [],
                [],
            )
        )
    service = _svc(
        relations_for_type=[
            {"relation_type_name": "r", "to_object_type_id": 7, "to_columns": ["order_id"]},
        ]
    )
    with pytest.raises(OntologyInvalidError, match="破坏关系类型 r"):
        asyncio.run(service._enforce_relation_column_guard({"id": 7}, [], [], ["order_id"], ["amount"]))


def test_enforce_derivation_edit_guard_paths():
    service = _svc(
        derivation_refs=[{"property_name": "d", "derivation": {"target_property": "ghost"}}],
    )
    with pytest.raises(OntologyInvalidError, match="悬空派生属性引用"):
        asyncio.run(service._enforce_derivation_edit_guard({"id": 7}, [{"property_name": "ghost"}], []))

    service = _svc(relations_for_type=[{"relation_type_name": "r", "from_columns": ["amount"], "to_columns": []}])
    with pytest.raises(OntologyInvalidError, match="不能再被关系类型关联列引用"):
        asyncio.run(
            service._enforce_derivation_edit_guard(
                {"id": 7},
                [{"property_name": "amount"}],
                [{"property_name": "amount", "derivation": {"kind": "expression"}}],
            )
        )
    asyncio.run(
        service._enforce_derivation_edit_guard({"id": 7}, [{"property_name": "amount"}], [{"property_name": "amount"}])
    )


def test_enforce_certified_freeze():
    with pytest.raises(OntologyStateInvalidError, match="主键组合与标题键冻结"):
        _svc()._enforce_certified_freeze({}, [], ["a"], ["b"], [], [], [])
    with pytest.raises(OntologyStateInvalidError, match="禁止删除属性"):
        _svc()._enforce_certified_freeze({}, [{"property_name": "a"}], ["a"], ["a"], [], [], [{"property_name": "b"}])


def test_require_destructive_confirm():
    with pytest.raises(OntologyStateInvalidError, match="显式确认"):
        _svc()._require_destructive_confirm({}, "变更")
    _svc()._require_destructive_confirm({"confirm_destructive": True}, "变更")


def test_prepare_object_type_edit_paths(monkeypatch):
    service = _svc()
    with pytest.raises(OntologyStateInvalidError, match="废弃且不可逆"):
        asyncio.run(service._prepare_object_type_edit({"status": "deprecated"}, [], {}))

    async def noop(*_args):
        return None

    monkeypatch.setattr(service, "_enforce_edit_guards", noop)
    allowed = asyncio.run(service._prepare_object_type_edit({"status": "experimental"}, [], {}))
    assert allowed is True
    frozen = asyncio.run(service._prepare_object_type_edit({"status": "certified"}, [], {}))
    assert frozen is False


def test_delete_object_type_paths(monkeypatch):
    with pytest.raises(OntologyNotFoundError, match="对象类型不存在"):
        asyncio.run(_svc(object_type=None).delete_object_type_async("Order"))
    with pytest.raises(OntologyStateInvalidError, match="certified 对象类型禁止删除"):
        asyncio.run(_svc(object_type={"id": 7, "status": "certified"}).delete_object_type_async("Order"))

    async def no_ref(*_args):
        return None

    service = _svc(
        object_type={"id": 7, "status": "experimental"},
        relations_for_type=[{"relation_type_name": "r"}],
    )
    monkeypatch.setattr(service, "_ensure_relation_not_referenced_by_derivation", no_ref)
    asyncio.run(service.delete_object_type_async("Order"))


def test_set_object_type_status_branches(monkeypatch):
    with pytest.raises(OntologyNotFoundError):
        asyncio.run(_svc(object_type=None).set_object_type_status_async("Order", "draft", {}))
    with pytest.raises(OntologyStateInvalidError, match="目标状态必须是"):
        asyncio.run(_svc(object_type={"status": "draft"}).set_object_type_status_async("Order", "bad", {}))
    with pytest.raises(OntologyStateInvalidError, match="deprecated 为终态"):
        asyncio.run(_svc(object_type={"status": "deprecated"}).set_object_type_status_async("Order", "draft", {}))
    same = {"id": 1, "status": "draft"}
    assert asyncio.run(_svc(object_type=same).set_object_type_status_async("Order", "draft", {})) == same

    service = _svc(object_type={"id": 1, "status": "certified"})
    with pytest.raises(OntologyStateInvalidError, match="显式确认"):
        asyncio.run(service.set_object_type_status_async("Order", "draft", {}))

    async def noop(*_args, **_kwargs):
        return None

    service = _svc(object_type={"id": 1, "status": "experimental"}, objects_by_ids={})
    monkeypatch.setattr(service, "_require_certifiable", noop)
    monkeypatch.setattr(service, "_cascade_relation_statuses", noop)
    result = asyncio.run(service.set_object_type_status_async("Order", "certified", {}))
    assert result["status"] == "experimental"


def test_set_object_type_ontology_paths(monkeypatch):
    with pytest.raises(OntologyNotFoundError):
        asyncio.run(_svc(object_type=None).set_object_type_ontology_async("Order", 1))
    with pytest.raises(OntologyNotFoundError, match="目标本体不存在"):
        asyncio.run(_svc(object_type={"id": 1}, ontology_by_id=None).set_object_type_ontology_async("Order", 2))
    same = {"id": 1, "ontology_id": 3}
    assert (
        asyncio.run(_svc(object_type=same, ontology_by_id={"id": 3}).set_object_type_ontology_async("Order", 3)) == same
    )
    dao = FakeDao(object_type={"id": 1, "ontology_id": 1}, ontology_by_id={"id": 3})
    dao.object_type = {"id": 1, "ontology_id": 3}
    result = asyncio.run(S(dao=dao).set_object_type_ontology_async("Order", 3))
    assert result["ontology_id"] == 3


def test_deprecate_object_type_paths(monkeypatch):
    service = _svc()
    with pytest.raises(OntologyStateInvalidError, match="必须填写废弃原因"):
        asyncio.run(service._deprecate_object_type({"object_type_name": "Order"}, {}, operator="", operator_name=""))
    with pytest.raises(OntologyStateInvalidError, match="不能是对象类型自身"):
        asyncio.run(
            service._deprecate_object_type(
                {"object_type_name": "Order"},
                {"deprecation_reason": "x", "successor_object_type_name": "Order"},
                operator="",
                operator_name="",
            )
        )
    with pytest.raises(OntologyNotFoundError, match="替代对象类型不存在"):
        asyncio.run(
            service._deprecate_object_type(
                {"object_type_name": "Order"},
                {"deprecation_reason": "x", "successor_object_type_name": "New"},
                operator="",
                operator_name="",
            )
        )

    async def noop(*_args, **_kwargs):
        return None

    service = _svc(object_type={"id": 1, "object_type_name": "Order"}, object_names=["New"])
    monkeypatch.setattr(service, "_cascade_relation_statuses", noop)
    result = asyncio.run(
        service._deprecate_object_type(
            {"object_type_name": "Order"},
            {
                "deprecation_reason": "x",
                "successor_object_type_name": "New",
                "deprecated_until": "2099-01-01",
            },
            operator="",
            operator_name="",
        )
    )
    assert result["id"] == 1


def test_require_certifiable_paths(monkeypatch):
    async def detail(value):
        return value

    service = _svc()
    monkeypatch.setattr(service, "get_object_type_async", lambda _n, **_kwargs: detail(None))
    with pytest.raises(OntologyNotFoundError):
        asyncio.run(service._require_certifiable("Order"))

    monkeypatch.setattr(service, "get_object_type_async", lambda _n, **_kwargs: detail({"properties": []}))
    with pytest.raises(OntologyInvalidError, match="标识属性"):
        asyncio.run(service._require_certifiable("Order"))

    monkeypatch.setattr(
        service,
        "get_object_type_async",
        lambda _n, **_kwargs: detail(
            {
                "properties": [{"property_name": "order_id", "is_identifier": True}],
                "write_mode": "action_created",
                "source_binding": {"physical_table": "x"},
            }
        ),
    )
    with pytest.raises(OntologyInvalidError, match="动作对象必须无源"):
        asyncio.run(service._require_certifiable("Order"))

    monkeypatch.setattr(
        service,
        "get_object_type_async",
        lambda _n, **_kwargs: detail(
            {
                "properties": [{"property_name": "order_id", "is_identifier": True}],
                "write_mode": "action_created",
            }
        ),
    )
    asyncio.run(service._require_certifiable("Order"))

    monkeypatch.setattr(
        service,
        "get_object_type_async",
        lambda _n, **_kwargs: detail({"properties": [{"property_name": "order_id", "is_identifier": True}]}),
    )
    with pytest.raises(OntologyInvalidError, match="必须配置数据源绑定"):
        asyncio.run(service._require_certifiable("Order"))

    monkeypatch.setattr(
        service,
        "get_object_type_async",
        lambda _n, **_kwargs: detail(
            {
                "properties": [{"property_name": "order_id", "is_identifier": True}],
                "source_binding": {"column_mappings": {}},
            }
        ),
    )
    with pytest.raises(OntologyInvalidError, match="必须覆盖全部标识属性"):
        asyncio.run(service._require_certifiable("Order"))

    async def missing_table(_group, _table):
        return None

    monkeypatch.setattr(service_module, "get_group_table_async", missing_table)
    monkeypatch.setattr(
        service,
        "get_object_type_async",
        lambda _n, **_kwargs: detail(
            {
                "properties": [{"property_name": "order_id", "is_identifier": True, "value_type": "String"}],
                "source_binding": {
                    "column_mappings": {"order_id": "order_id"},
                    "datasource_group_id": "g1",
                    "physical_table": "orders",
                    "source_kind": "table",
                },
            }
        ),
    )
    with pytest.raises(OntologyInvalidError, match="物理来源不存在"):
        asyncio.run(service._require_certifiable("Order"))

    async def fake_table(_group, _table_name):
        return _table(source_kind="view")

    monkeypatch.setattr(service_module, "get_group_table_async", fake_table)
    monkeypatch.setattr(
        service,
        "get_object_type_async",
        lambda _n, **_kwargs: detail(
            {
                "properties": [{"property_name": "order_id", "is_identifier": True, "value_type": "String"}],
                "source_binding": {
                    "column_mappings": {"order_id": "order_id"},
                    "datasource_group_id": "g1",
                    "physical_table": "orders",
                    "source_kind": "table",
                },
            }
        ),
    )
    with pytest.raises(OntologyInvalidError, match="物理来源类型"):
        asyncio.run(service._require_certifiable("Order"))

    async def good_table(_group, _table_name):
        return _table()

    monkeypatch.setattr(service_module, "get_group_table_async", good_table)
    asyncio.run(service._require_certifiable("Order"))


def test_cascade_relation_statuses(monkeypatch):
    service = _svc(object_type=None)
    asyncio.run(service._cascade_relation_statuses("Order", "", ""))

    service = _svc(
        object_type={"id": 1},
        relations_for_type=[
            {"id": 10, "from_object_type_id": 1, "to_object_type_id": 2, "status": "certified"},
            {"id": 11, "from_object_type_id": 1, "to_object_type_id": 3, "status": "certified"},
        ],
        objects_by_ids={
            1: {"status": "draft"},
            2: {"status": "experimental"},
            3: {},
        },
    )
    asyncio.run(service._cascade_relation_statuses("Order", "", ""))
    assert ("set_relations_status", (11,), "certified") not in service._dao.calls
    assert ("set_relations_status", (10,), "draft") in service._dao.calls


def test_list_relations_filters():
    dao = FakeDao(
        relations=[
            {"from_object_type_id": 1, "to_object_type_id": 2},
            {"from_object_type_id": 1, "to_object_type_id": 3},
        ],
        objects_by_ids={1: {"object_type_name": "Order"}, 2: {"object_type_name": "Customer"}},
    )
    service = S(dao=dao)
    by_from = asyncio.run(service.list_relations_async(from_object_type_name="Order"))
    assert len(by_from) == 2
    by_both = asyncio.run(service.list_relations_async(to_object_type_name="Customer"))
    assert len(by_both) == 1


def test_upsert_relation_rejects_cross_ontology(monkeypatch):
    """对象名只在本体内唯一：关系两端分属不同本体时必须拒绝，避免跨本体连线。"""
    rows = {
        "a": {"id": 1, "object_type_name": "a", "ontology_id": 7, "status": "draft"},
        "b": {"id": 2, "object_type_name": "b", "ontology_id": 8, "status": "draft"},
    }
    service = S(dao=FakeDao())
    monkeypatch.setattr(service_module.validator, "validate_api_name", lambda v, *a, **k: v)
    monkeypatch.setattr(
        service_module.validator,
        "validate_relation_payload",
        lambda p: {"from_columns": ["a"], "to_columns": ["b"], "multiplicity": "many_to_one"},
    )
    monkeypatch.setattr(
        service, "_resolve_active_object_type", lambda name, **_kw: _async(rows[name])
    )

    with pytest.raises(service_module.OntologyInvalidError, match="同一本体"):
        asyncio.run(
            service.upsert_relation_async(
                "r", {"from_object_type_name": "a", "to_object_type_name": "b"}, allow_overwrite=True
            )
        )


def test_upsert_relation_guards(monkeypatch):
    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service_module.validator, "validate_api_name", lambda v, *a, **k: v)
    monkeypatch.setattr(
        service_module.validator,
        "validate_relation_payload",
        lambda p: {
            "from_columns": p.get("from_columns") or ["a"],
            "to_columns": p.get("to_columns") or ["b"],
            "multiplicity": "many_to_one",
        },
    )

    dao = FakeDao(
        relation_row={"id": 1, "status": "draft", "from_object_type_id": 1, "to_object_type_id": 2},
    )
    service = S(dao=dao)
    monkeypatch.setattr(
        service, "_resolve_active_object_type", lambda _n, **_kw: _async({"id": 1, "status": "draft"})
    )
    monkeypatch.setattr(service, "_validate_relation_from_columns", noop)
    monkeypatch.setattr(service, "_validate_relation_columns", noop)
    with pytest.raises(service_module.OntologyAlreadyExistsError, match="关系类型已存在"):
        asyncio.run(service.upsert_relation_async("r", {}, allow_overwrite=False))

    monkeypatch.setattr(service, "_ensure_relation_not_referenced_by_derivation", noop)
    with pytest.raises(OntologyStateInvalidError, match="显式确认"):
        asyncio.run(service.upsert_relation_async("r", {}, allow_overwrite=True))

    service = S(dao=FakeDao(relation_row=None))
    monkeypatch.setattr(
        service, "_resolve_active_object_type", lambda _n, **_kw: _async({"id": 1, "status": "draft"})
    )
    monkeypatch.setattr(service, "_validate_relation_from_columns", noop)
    monkeypatch.setattr(service, "_validate_relation_columns", noop)

    async def no_save(*_args, **_kwargs):
        return None

    service._dao.upsert_relation_async = no_save
    with pytest.raises(service_module.OntologyAlreadyExistsError, match="关系类型已存在"):
        asyncio.run(service.upsert_relation_async("r", {}, allow_overwrite=True))

    service = S(dao=FakeDao(relation_row=None, objects_by_ids={1: {"object_type_name": "A"}}))
    monkeypatch.setattr(
        service, "_resolve_active_object_type", lambda _n, **_kw: _async({"id": 1, "status": "draft"})
    )
    monkeypatch.setattr(service, "_validate_relation_from_columns", noop)
    monkeypatch.setattr(service, "_validate_relation_columns", noop)
    with pytest.raises(OntologyStateInvalidError, match="保存后读取失败"):
        asyncio.run(service.upsert_relation_async("r", {}, allow_overwrite=True))

    good_dao = FakeDao(objects_by_ids={1: {"object_type_name": "A"}})
    good_dao.upsert_relation_async = lambda name, payload, **_kwargs: _async(payload)

    async def get_relation(name, include_deleted=False, **_kwargs):
        if include_deleted:
            return None
        return {"id": 1, "from_object_type_id": 1, "to_object_type_id": 1}

    good_dao.get_relation_row_async = get_relation
    service = S(dao=good_dao)
    monkeypatch.setattr(
        service, "_resolve_active_object_type", lambda _n, **_kw: _async({"id": 1, "status": "draft"})
    )
    monkeypatch.setattr(service, "_validate_relation_from_columns", noop)
    monkeypatch.setattr(service, "_validate_relation_columns", noop)
    result = asyncio.run(service.upsert_relation_async("r", {}, allow_overwrite=True))
    assert result["from_object_type_name"] == "A"


async def _async(value):
    return value


def test_relation_status_helpers():
    service = _svc()
    assert service._resolve_relation_status(None, False, {"status": "draft"}, {"status": "experimental"}) == "draft"
    assert (
        service._resolve_relation_status({"status": "certified"}, True, {"status": "draft"}, {"status": "experimental"})
        == "draft"
    )
    existing = {
        "from_object_type_id": 1,
        "to_object_type_id": 2,
        "from_columns": ["a"],
        "to_columns": ["b"],
        "multiplicity": "many_to_one",
    }
    fields = {"from_columns": ["a"], "to_columns": ["b"], "multiplicity": "many_to_one"}
    assert service._relation_structural_changed(existing, {"id": 1}, {"id": 2}, fields) is False
    assert service._relation_structural_changed(existing, {"id": 2}, {"id": 2}, fields) is True


def test_delete_relation_missing():
    with pytest.raises(OntologyNotFoundError):
        asyncio.run(_svc().delete_relation_async("r"))


def test_set_relation_status_paths(monkeypatch):
    with pytest.raises(OntologyNotFoundError):
        asyncio.run(_svc().set_relation_status_async("r", "draft"))
    with pytest.raises(OntologyStateInvalidError, match="目标状态必须是"):
        asyncio.run(_svc(relation_row={"status": "draft"}).set_relation_status_async("r", "bad"))
    with pytest.raises(OntologyStateInvalidError, match="deprecated 为终态"):
        asyncio.run(_svc(relation_row={"status": "deprecated"}).set_relation_status_async("r", "draft"))
    same = {"id": 1, "status": "draft"}
    assert asyncio.run(_svc(relation_row=same).set_relation_status_async("r", "draft")) == same
    with pytest.raises(OntologyStateInvalidError, match="连接对象类型已废弃"):
        asyncio.run(
            _svc(
                relation_row={"id": 1, "status": "draft", "from_object_type_id": 1, "to_object_type_id": 2},
                objects_by_ids={1: {"status": "deprecated"}, 2: {"status": "draft"}},
            ).set_relation_status_async("r", "experimental")
        )
    with pytest.raises(OntologyStateInvalidError, match="不存在或已被删除"):
        asyncio.run(
            _svc(
                relation_row={"id": 1, "status": "draft", "from_object_type_id": 1, "to_object_type_id": 2},
                objects_by_ids={1: {"status": "draft"}},
            ).set_relation_status_async("r", "experimental")
        )

    service = _svc(
        relation_row={"id": 1, "status": "draft", "from_object_type_id": 1, "to_object_type_id": 2},
        objects_by_ids={1: {"status": "draft"}, 2: {"status": "draft"}},
    )
    with pytest.raises(OntologyStateInvalidError, match="不得高于两侧对象类型"):
        asyncio.run(service.set_relation_status_async("r", "certified"))

    async def noop(*_args, **_kwargs):
        return None

    service = _svc(
        relation_row={"id": 1, "status": "experimental", "from_object_type_id": 1, "to_object_type_id": 2},
        objects_by_ids={1: {"status": "experimental"}, 2: {"status": "experimental"}},
    )
    monkeypatch.setattr(service, "_ensure_relation_not_referenced_by_derivation", noop)
    result = asyncio.run(service.set_relation_status_async("r", "draft"))
    assert ("set_relations_status", (1,), "draft") in service._dao.calls
    assert result["id"] == 1


def test_resolve_active_object_type_and_deprecated_rejection():
    with pytest.raises(OntologyNotFoundError):
        asyncio.run(_svc(object_type=None)._resolve_active_object_type("Missing"))
    with pytest.raises(OntologyStateInvalidError, match="废弃对象类型禁止"):
        _svc()._reject_relations_on_deprecated({"status": "deprecated", "object_type_name": "A"}, {"status": "draft"})
    _svc()._reject_relations_on_deprecated({"status": "draft"}, {"status": "experimental"})


def test_ensure_relation_not_referenced_by_derivation():
    asyncio.run(_svc(derivation_refs=[])._ensure_relation_not_referenced_by_derivation("r", "删除"))
    with pytest.raises(OntologyStateInvalidError, match="被派生属性引用"):
        asyncio.run(
            _svc(
                derivation_refs=[{"property_name": "d", "derivation": {"relation_type_name": "r"}}]
            )._ensure_relation_not_referenced_by_derivation("r", "删除")
        )


def test_validate_relation_columns():
    service = _svc(
        properties=[
            {"property_name": "order_id", "is_identifier": True},
            {"property_name": "computed", "is_identifier": False, "derivation": {"kind": "x"}},
        ]
    )
    with pytest.raises(OntologyInvalidError, match="不能引用派生属性"):
        asyncio.run(service._validate_relation_columns({"id": 1}, ["computed"]))
    with pytest.raises(OntologyInvalidError, match="必须引用对象类型"):
        asyncio.run(service._validate_relation_columns({"id": 1, "object_type_name": "Order"}, ["ghost"]))
    asyncio.run(service._validate_relation_columns({"id": 1}, ["order_id"]))


def test_validate_relation_from_columns():
    service = _svc(
        properties=[
            {"property_name": "order_id", "is_identifier": True},
            {"property_name": "customer_id", "is_identifier": False},
            {"property_name": "computed", "is_identifier": False, "derivation": {"kind": "x"}},
        ]
    )
    with pytest.raises(OntologyInvalidError, match="不能引用派生属性"):
        asyncio.run(service._validate_relation_from_columns({"id": 1}, ["computed"], "many_to_one"))
    with pytest.raises(OntologyInvalidError, match="已定义的属性"):
        asyncio.run(service._validate_relation_from_columns({"id": 1}, ["ghost"], "many_to_one"))
    with pytest.raises(OntologyInvalidError, match="one_to_one"):
        asyncio.run(service._validate_relation_from_columns({"id": 1}, ["customer_id"], "one_to_one"))
    asyncio.run(service._validate_relation_from_columns({"id": 1}, ["customer_id"], "many_to_one"))
    asyncio.run(service._validate_relation_from_columns({"id": 1}, ["order_id"], "one_to_one"))


def test_validate_enum_refs(monkeypatch):
    service = _svc()
    asyncio.run(service._validate_enum_refs([{"property_name": "p"}]))

    async def missing(_name, _domain):
        raise service_module.MetaGlobalEnumNotFoundError("missing")

    monkeypatch.setattr(service_module.global_enum_service, "get_enum_async", missing)
    with pytest.raises(OntologyInvalidError, match="全局枚举不存在"):
        asyncio.run(service._validate_enum_refs([{"property_name": "p", "enum_ref": "d:n"}]))

    async def found(_name, _domain):
        return {"name": "n"}

    monkeypatch.setattr(service_module.global_enum_service, "get_enum_async", found)
    asyncio.run(service._validate_enum_refs([{"property_name": "p", "enum_ref": "d:n"}]))


def test_restore_omitted_derivations():
    service = _svc(properties=[{"property_name": "d", "derivation": {"kind": "aggregate"}}])
    props = [{"property_name": "d"}, {"property_name": "d2", "derivation_provided": True}]
    asyncio.run(service._restore_omitted_derivations({"id": 1}, props))
    assert props[0]["derivation"] == {"kind": "aggregate"}
    assert props[1] == {"property_name": "d2", "derivation_provided": True}
    asyncio.run(_svc(properties=[])._restore_omitted_derivations({"id": 1}, props))


def test_ensure_derived_not_physically_mapped():
    service = _svc()
    asyncio.run(service._ensure_derived_not_physically_mapped(None, False, []))
    asyncio.run(service._ensure_derived_not_physically_mapped({"id": 1}, True, []))
    asyncio.run(service._ensure_derived_not_physically_mapped({"id": 1}, True, [{"property_name": "d"}]))
    service = _svc(binding={"column_mappings": {}})
    asyncio.run(
        service._ensure_derived_not_physically_mapped({"id": 1}, True, [{"property_name": "d", "derivation": {"k": 1}}])
    )
    service = _svc(binding={"column_mappings": {"d": "col"}})
    with pytest.raises(OntologyInvalidError, match="派生属性不能保留物理列映射"):
        asyncio.run(
            service._ensure_derived_not_physically_mapped(
                {"id": 1}, True, [{"property_name": "d", "derivation": {"k": 1}}]
            )
        )


def test_validate_expression_binding_mapping_error():
    with pytest.raises(OntologyInvalidError, match="表达式与物理列映射不兼容"):
        S._validate_expression_binding_mapping(
            [{"property_name": "d", "derivation": {"kind": "expression", "expression": "missing + 1"}}],
            {},
        )


def test_validate_existing_expression_bindings():
    service = _svc(binding=None)
    asyncio.run(service._validate_existing_expression_bindings({"id": 1}, []))
    service = _svc(binding={"column_mappings": {"amount": "amount"}})
    with pytest.raises(OntologyInvalidError):
        asyncio.run(
            service._validate_existing_expression_bindings(
                {"id": 1},
                [{"property_name": "d", "derivation": {"kind": "expression", "expression": "missing + 1"}}],
            )
        )
    asyncio.run(service._validate_existing_expression_bindings({"id": 1}, []))


def test_validate_derivation_items_expression(monkeypatch):
    service = _svc()
    asyncio.run(service._validate_derivation_items(None, []))
    props = [
        {
            "property_name": "d",
            "derivation": {"kind": "expression", "expression": "amount + 1"},
        },
        {"property_name": "amount"},
    ]
    asyncio.run(service._validate_derivation_items(None, props))
    bad = [
        {"property_name": "d", "derivation": {"kind": "expression", "expression": "missing + 1"}},
        {"property_name": "amount"},
    ]
    with pytest.raises(OntologyInvalidError, match="派生属性 d"):
        asyncio.run(service._validate_derivation_items(None, bad))


def test_validate_derivation_items_legacy(monkeypatch):
    unchanged = {
        "kind": "aggregate",
        "relation_type_name": "r",
        "operator": "count",
        "target_property": "",
    }
    service = _svc(
        properties=[{"property_name": "d", "derivation": dict(unchanged)}],
        relations=[
            {
                "relation_type_name": "r",
                "from_object_type_id": 1,
                "to_object_type_id": 2,
                "status": "draft",
                "from_columns": ["fk"],
                "to_columns": ["id"],
            }
        ],
    )
    props = [
        {
            "property_name": "d",
            "value_type": "String",
            "derivation": {
                "kind": "aggregate",
                "relation_type_name": "r",
                "operator": "count",
                "target_property": "",
            },
        }
    ]
    asyncio.run(service._validate_derivation_items({"id": 2}, props))
    assert props[0]["value_type"] == "Integer"

    changed = [
        {
            "property_name": "d",
            "derivation": {
                "kind": "aggregate",
                "relation_type_name": "r",
                "operator": "sum",
                "target_property": "amount",
            },
        }
    ]
    with pytest.raises(OntologyInvalidError, match="旧关系型派生"):
        asyncio.run(service._validate_derivation_items({"id": 2}, changed))


def test_derivation_relation_guards():
    label = "派生属性 d"
    with pytest.raises(OntologyInvalidError, match="关系类型不存在"):
        S._derivation_relation({}, {"relation_type_name": "r"}, label)
    with pytest.raises(OntologyInvalidError, match="已废弃"):
        S._derivation_relation({"r": {"status": "deprecated"}}, {"relation_type_name": "r"}, label)
    with pytest.raises(OntologyInvalidError, match="单列关联"):
        S._derivation_relation(
            {"r": {"status": "draft", "from_columns": ["a", "b"], "to_columns": ["c"]}},
            {"relation_type_name": "r"},
            label,
        )
    relation = {"status": "draft", "from_columns": ["a"], "to_columns": ["b"]}
    assert S._derivation_relation({"r": relation}, {"relation_type_name": "r"}, label) is relation


def test_derivation_other_object_type_guards():
    relation = {"from_object_type_id": 1, "to_object_type_id": 2}
    with pytest.raises(OntologyInvalidError, match="to 侧"):
        S._derivation_other_object_type(relation, {"kind": "aggregate", "relation_type_name": "r"}, 1, "l")
    with pytest.raises(OntologyInvalidError, match="from 侧"):
        S._derivation_other_object_type(relation, {"kind": "select", "relation_type_name": "r"}, 2, "l")
    with pytest.raises(OntologyInvalidError, match="自关联"):
        S._derivation_other_object_type(
            {"from_object_type_id": 1, "to_object_type_id": 1},
            {"kind": "aggregate", "relation_type_name": "r"},
            1,
            "l",
        )
    assert S._derivation_other_object_type(relation, {"kind": "aggregate", "relation_type_name": "r"}, 2, "l") == 1


def test_validate_derivation_filters_and_target():
    service = _svc(
        properties=[
            {"property_name": "status", "value_type": "String"},
            {"property_name": "computed", "derivation": {"kind": "x"}},
            {"property_name": "ts", "value_type": "DateTime"},
        ]
    )
    cache: dict[int, dict] = {}
    with pytest.raises(OntologyInvalidError, match="过滤属性不存在"):
        asyncio.run(service._validate_derivation_filters(1, {"filters": [{"property": "ghost"}]}, cache, "l"))
    with pytest.raises(OntologyInvalidError, match="过滤属性不能是派生属性"):
        asyncio.run(service._validate_derivation_filters(1, {"filters": [{"property": "computed"}]}, cache, "l"))
    with pytest.raises(OntologyInvalidError, match="时间窗属性不存在"):
        asyncio.run(service._validate_derivation_filters(1, {"period": {"time_property": "ghost"}}, cache, "l"))
    with pytest.raises(OntologyInvalidError, match="时间窗属性不能是派生属性"):
        asyncio.run(service._validate_derivation_filters(1, {"period": {"time_property": "computed"}}, cache, "l"))
    with pytest.raises(OntologyInvalidError, match="必须是 Date/DateTime"):
        asyncio.run(service._validate_derivation_filters(1, {"period": {"time_property": "status"}}, cache, "l"))
    asyncio.run(
        service._validate_derivation_filters(
            1, {"filters": [{"property": "status"}], "period": {"time_property": "ts"}}, cache, "l"
        )
    )

    with pytest.raises(OntologyInvalidError, match="目标属性不存在"):
        asyncio.run(
            service._derivation_target_property(
                1, {"kind": "aggregate", "operator": "sum", "target_property": "ghost"}, cache, "l"
            )
        )
    with pytest.raises(OntologyInvalidError, match="目标属性不能是派生属性"):
        asyncio.run(
            service._derivation_target_property(
                1, {"kind": "aggregate", "operator": "sum", "target_property": "computed"}, cache, "l"
            )
        )
    with pytest.raises(OntologyInvalidError, match="必须是数值类型"):
        asyncio.run(
            service._derivation_target_property(
                1, {"kind": "aggregate", "operator": "sum", "target_property": "status"}, cache, "l"
            )
        )
    count_target = asyncio.run(
        service._derivation_target_property(1, {"kind": "aggregate", "operator": "count"}, cache, "l")
    )
    assert count_target is None


def test_apply_derivation_value_type():
    item: dict = {}
    S._apply_derivation_value_type(item, {"operator": "count"}, None)
    assert item["value_type"] == "Integer"
    S._apply_derivation_value_type(item, {"operator": "sum"}, None)
    assert item["value_type"] == "Decimal"
    S._apply_derivation_value_type(item, {"operator": "select"}, {"value_type": "DateTime"})
    assert item["value_type"] == "DateTime"


def test_attach_object_type_names():
    dao = FakeDao(objects_by_ids={1: {"object_type_name": "A"}})
    relations = [{"from_object_type_id": 1, "to_object_type_id": 2}]
    result = asyncio.run(S(dao=dao)._attach_object_type_names(relations))
    assert result[0]["from_object_type_name"] == "A"
    assert result[0]["to_object_type_name"] == ""
