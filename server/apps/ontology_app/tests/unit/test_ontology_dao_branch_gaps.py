"""OntologyDao 分支单测：JSON 容错、软删复活、过滤构造与绑定更新路径。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

from apps.ontology_app.daos import ontology_dao as dao_module
from apps.ontology_app.daos.ontology_dao import OntologyDao


class _Scalars:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _Result:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return _Scalars(self._rows)

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, *batches):
        self.queue = [list(batch) for batch in batches]
        self.added: list[SimpleNamespace] = []
        self.execute_count = 0

    async def execute(self, _stmt):
        self.execute_count += 1
        return _Result(self.queue.pop(0) if self.queue else [])

    def add(self, obj):
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = 100 + len(self.added)

    async def flush(self):
        return None


def _install(monkeypatch, session):
    @asynccontextmanager
    async def scope():
        yield session

    monkeypatch.setattr(dao_module, "session_scope", scope)


def _object_type_row(**overrides):
    row = {
        "id": 1,
        "object_type_name": "order",
        "display_name": "订单",
        "description_text": "订单对象",
        "lifecycle_status": "certified",
        "ontology_id": 9,
        "successor_object_type_name": "",
        "delete_flag": 0,
        "create_time": None,
        "update_time": None,
        "create_by": "u1",
        "create_by_name": "张三",
        "update_by": "u1",
        "update_by_name": "张三",
    }
    row.update(overrides)
    return SimpleNamespace(**row)


def _relation_row(**overrides):
    row = {
        "id": 1,
        "ontology_id": 7,
        "relation_type_name": "order_customer",
        "from_object_type_id": 1,
        "to_object_type_id": 2,
        "relation_kind": "foreign_key",
        "backing_object_type_id": None,
        "left_to_backing_link_type_id": None,
        "backing_to_right_link_type_id": None,
        "from_columns_json": '["buyer_id"]',
        "to_columns_json": '["customer_id"]',
        "multiplicity_type": "many_to_one",
        "from_display_name": "订单",
        "to_display_name": "客户",
        "from_verbalize": "belongs_to",
        "to_verbalize": "has_orders",
        "description_text": "",
        "lifecycle_status": "certified",
        "delete_flag": 0,
        "create_time": None,
        "update_time": None,
        "update_by": "u1",
        "update_by_name": "张三",
    }
    row.update(overrides)
    return SimpleNamespace(**row)


def _property_row(**overrides):
    row = {
        "id": 5,
        "object_type_id": 1,
        "property_name": "order_id",
        "display_name": "订单号",
        "description_text": "",
        "value_type": "String",
        "enum_ref": "",
        "render_hints_json": '{"width": 100}',
        "derivation_json": None,
        "is_identifier": 1,
        "is_title": 1,
        "delete_flag": 0,
        "create_by": "",
        "create_by_name": "",
        "update_by": "",
        "update_by_name": "",
    }
    row.update(overrides)
    return SimpleNamespace(**row)


def test_parse_json_returns_defaults_for_invalid_input():
    assert dao_module._parse_json({"a": 1}, dict) == {"a": 1}
    assert dao_module._parse_json([1], list) == [1]
    assert dao_module._parse_json("", dict) == {}
    assert dao_module._parse_json(None, dict) == {}
    assert dao_module._parse_json("not-json", dict) == {}
    assert dao_module._parse_json("[]", dict) == {}
    assert dao_module._parse_json("[1]", list) == [1]


def test_get_ontology_row_returns_none_for_blank_name():
    assert asyncio.run(OntologyDao().get_ontology_row_async("  ")) is None


def test_upsert_ontology_returns_none_when_active_without_overwrite(monkeypatch):
    session = _FakeSession([SimpleNamespace(id=1, delete_flag=0, update_by="", update_by_name="")])
    _install(monkeypatch, session)

    result = asyncio.run(
        OntologyDao().upsert_ontology_async("order_domain", {"display_name": "订单域"}, allow_overwrite=False)
    )

    assert result is None


def test_upsert_ontology_revives_deleted_row(monkeypatch):
    row = SimpleNamespace(id=1, delete_flag=1, update_by="", update_by_name="")
    session = _FakeSession([row])
    _install(monkeypatch, session)

    result = asyncio.run(
        OntologyDao().upsert_ontology_async(
            "order_domain",
            {"display_name": "订单域", "description": "描述"},
            allow_overwrite=False,
            update_by="u2",
            update_by_name="李四",
        )
    )

    assert result == {"ontology_name": "order_domain", "display_name": "订单域", "description": "描述"}
    assert row.delete_flag == 0
    assert row.description_text == "描述"
    assert row.update_by == "u2"


def test_soft_delete_ontology_returns_false_when_missing(monkeypatch):
    session = _FakeSession([])
    _install(monkeypatch, session)

    assert asyncio.run(OntologyDao().soft_delete_ontology_async("missing")) is False


def test_count_objects_short_circuits_and_skips_null_ids(monkeypatch):
    dao = OntologyDao()
    assert asyncio.run(dao.count_objects_by_ontology_ids_async([])) == {}

    session = _FakeSession([(1, 3), (None, 2), (2, 1)])
    _install(monkeypatch, session)

    assert asyncio.run(dao.count_objects_by_ontology_ids_async([1, 2])) == {1: 3, 2: 1}


def test_list_object_types_applies_all_filters(monkeypatch):
    session = _FakeSession([_object_type_row()])
    _install(monkeypatch, session)

    rows = asyncio.run(OntologyDao().list_object_types_async(keyword="订单", status="certified", ontology_id="9"))

    assert rows[0]["object_type_name"] == "order"
    assert rows[0]["ontology_id"] == 9
    assert rows[0]["create_by"] == "u1"


def test_list_object_types_without_filters(monkeypatch):
    session = _FakeSession([_object_type_row()])
    _install(monkeypatch, session)

    rows = asyncio.run(OntologyDao().list_object_types_async())

    assert rows[0]["object_type_name"] == "order"


def test_get_object_type_row_blank_name_and_include_deleted(monkeypatch):
    dao = OntologyDao()
    assert asyncio.run(dao.get_object_type_row_async(" ")) is None
    assert asyncio.run(dao.get_object_type_row_scoped_async(" ", 1)) is None

    session = _FakeSession([_object_type_row(delete_flag=1)], [_object_type_row()], [_object_type_row()])
    _install(monkeypatch, session)

    result = asyncio.run(dao.get_object_type_row_async("order", include_deleted=True))
    assert result is not None
    assert result["delete_flag"] == 1
    # 精确作用域读取：ontology_id=None 走 IS NULL，指定本体走等值；两者都不跨本体取第一行
    assert asyncio.run(dao.get_object_type_row_scoped_async("order", None))["ontology_id"] == 9
    assert asyncio.run(dao.get_object_type_row_scoped_async("order", 9))["id"] == 1


def test_upsert_object_type_creates_new_row(monkeypatch):
    session = _FakeSession([])
    _install(monkeypatch, session)

    result = asyncio.run(
        OntologyDao().upsert_object_type_async(
            "order",
            {"display_name": "订单", "status": "draft"},
            allow_overwrite=False,
            create_by="u1",
        )
    )

    assert result == {"object_type_name": "order", "display_name": "订单", "status": "draft"}
    assert session.added[0].object_type_name == "order"
    assert session.added[0].lifecycle_status == "draft"


def test_upsert_object_type_revives_and_respects_overwrite(monkeypatch):
    revived = _object_type_row(delete_flag=1)
    session = _FakeSession([revived])
    _install(monkeypatch, session)
    dao = OntologyDao()

    assert asyncio.run(dao.upsert_object_type_async("order", {"display_name": "新"}, allow_overwrite=False))
    assert revived.delete_flag == 0
    assert revived.display_name == "新"

    active = _object_type_row()
    session = _FakeSession([active])
    _install(monkeypatch, session)
    assert asyncio.run(dao.upsert_object_type_async("order", {"display_name": "改"}, allow_overwrite=False)) is None

    session = _FakeSession([active])
    _install(monkeypatch, session)
    assert asyncio.run(dao.upsert_object_type_async("order", {"display_name": "改"}, allow_overwrite=True))
    assert active.display_name == "改"


def test_upsert_object_type_full_skips_property_delete_when_not_allowed(monkeypatch):
    property_row = _property_row()
    session = _FakeSession([_object_type_row()], [property_row])
    _install(monkeypatch, session)

    result = asyncio.run(
        OntologyDao().upsert_object_type_full_async(
            "order",
            {"display_name": "订单"},
            [{"property_name": "order_id", "display_name": "主键"}],
            allow_property_delete=False,
        )
    )

    assert result == {"object_type_name": "order", "display_name": "订单"}
    assert property_row.delete_flag == 0
    assert property_row.display_name == "主键"


def test_soft_delete_object_type_short_circuits_on_blank_name(monkeypatch):
    session = _FakeSession()
    _install(monkeypatch, session)
    dao = OntologyDao()

    asyncio.run(dao.soft_delete_object_type_async(" ", ontology_id=None))
    assert session.execute_count == 0

    asyncio.run(dao.soft_delete_object_type_async("order", update_by="u2", update_by_name="李四", ontology_id=None))
    assert session.execute_count == 1
    asyncio.run(dao.soft_delete_object_type_async("order", ontology_id=7))
    assert session.execute_count == 2


def test_load_injection_bundle_returns_empty_without_certified_types(monkeypatch):
    session = _FakeSession([])
    _install(monkeypatch, session)

    assert asyncio.run(OntologyDao().load_injection_bundle_async()) == {
        "object_types": [],
        "properties": [],
        "relation_types": [],
        "mappings": [],
    }


def test_replace_properties_without_delete_keeps_missing_rows(monkeypatch):
    property_row = _property_row()
    session = _FakeSession([property_row], [property_row])
    _install(monkeypatch, session)

    result = asyncio.run(
        OntologyDao().replace_properties_async(
            1,
            [{"property_name": "order_id", "display_name": "主键"}],
            allow_delete=False,
        )
    )

    assert result[0]["property_name"] == "order_id"
    assert property_row.delete_flag == 0


def test_list_relations_applies_keyword_and_endpoint_filters(monkeypatch):
    session = _FakeSession([_relation_row()])
    _install(monkeypatch, session)

    rows = asyncio.run(
        OntologyDao().list_relations_async(keyword="订单", from_object_type_id="1", to_object_type_id="2")
    )

    assert rows[0]["relation_type_name"] == "order_customer"
    assert rows[0]["from_columns"] == ["buyer_id"]


def test_get_relation_row_blank_name_and_include_deleted(monkeypatch):
    dao = OntologyDao()
    assert asyncio.run(dao.get_relation_row_async("")) is None

    session = _FakeSession([_relation_row(delete_flag=1)])
    _install(monkeypatch, session)
    assert asyncio.run(dao.get_relation_row_async("order_customer", include_deleted=True))["delete_flag"] == 1


def test_upsert_relation_active_overwrite_and_insert(monkeypatch):
    active = _relation_row()
    session = _FakeSession([active])
    _install(monkeypatch, session)
    dao = OntologyDao()
    payload = {"from_columns_json": '["buyer_id"]', "to_columns_json": '["customer_id"]'}

    assert asyncio.run(dao.upsert_relation_async("order_customer", payload, allow_overwrite=False)) is None
    result = asyncio.run(dao.upsert_relation_async("order_customer", payload, allow_overwrite=True))
    assert result["from_columns"] == ["buyer_id"]

    session = _FakeSession([])
    _install(monkeypatch, session)
    created = asyncio.run(dao.upsert_relation_async("new_rel", payload, allow_overwrite=False))
    assert created is not None
    assert session.added[0].relation_type_name == "new_rel"


def test_relation_scoped_reads_and_soft_delete_by_id(monkeypatch):
    """关系写路径按 (本体, 名字) 精确读取；删除按主键，避免跨本体同名误删。"""
    active = _relation_row()
    session = _FakeSession([active], [active], [active])
    _install(monkeypatch, session)
    dao = OntologyDao()

    assert asyncio.run(dao.get_relation_row_scoped_async("order_customer", 7))["ontology_id"] == 7
    assert asyncio.run(dao.get_relation_row_scoped_async("order_customer", None))["id"] == 1
    assert len(asyncio.run(dao.list_relation_rows_by_name_async("order_customer"))) == 1

    session = _FakeSession()
    _install(monkeypatch, session)
    asyncio.run(dao.soft_delete_relation_by_id_async(1, "u1", "张三"))
    assert session.execute_count == 1


def test_set_relations_status_short_circuits_on_empty_ids(monkeypatch):
    session = _FakeSession()
    _install(monkeypatch, session)
    dao = OntologyDao()

    asyncio.run(dao.set_relations_status_async([], "certified"))
    assert session.execute_count == 0
    asyncio.run(dao.set_relations_status_async([0, 1], " certified "))
    assert session.execute_count == 1


def test_list_source_binding_conflicts_excludes_self(monkeypatch):
    session = _FakeSession([(1, "order")])
    _install(monkeypatch, session)

    rows = asyncio.run(
        OntologyDao().list_source_binding_conflicts_async(
            "group_a",
            "orders",
            exclude_object_type_id=2,
        )
    )

    assert rows == [{"object_type_id": 1, "object_type_name": "order"}]


def test_list_source_binding_conflicts_without_exclusion(monkeypatch):
    session = _FakeSession([(1, "order")])
    _install(monkeypatch, session)

    rows = asyncio.run(OntologyDao().list_source_binding_conflicts_async("group_a", "orders"))

    assert rows == [{"object_type_id": 1, "object_type_name": "order"}]


def test_upsert_source_binding_updates_existing_row(monkeypatch):
    existing = SimpleNamespace(
        object_type_id=1,
        datasource_group_id="old_group",
        physical_table="old_table",
        source_kind="table",
        column_mappings_json="{}",
        delete_flag=0,
        create_by="",
        create_by_name="",
        update_by="",
        update_by_name="",
    )
    session = _FakeSession([existing])
    _install(monkeypatch, session)

    result = asyncio.run(
        OntologyDao().upsert_source_binding_async(
            1,
            ontology_id=7,
            datasource_group_id="group_a",
            physical_table="orders",
            source_kind="view",
            column_mappings={"order_id": "ORDER_ID"},
            operator="u2",
            operator_name="李四",
        )
    )

    assert existing.ontology_id == 7
    assert existing.datasource_group_id == "group_a"
    assert existing.physical_table == "orders"
    assert existing.source_kind == "view"
    assert existing.update_by == "u2"
    assert result["column_mappings"] == {"order_id": "ORDER_ID"}


def test_list_source_bindings_ignores_invalid_ids(monkeypatch):
    session = _FakeSession()
    _install(monkeypatch, session)
    dao = OntologyDao()

    assert asyncio.run(dao.list_source_bindings_async([0, ""])) == []
    assert session.execute_count == 0
