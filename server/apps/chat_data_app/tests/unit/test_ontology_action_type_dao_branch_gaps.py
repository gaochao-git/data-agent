"""OntologyActionTypeDao 分支单测：JSON 容错、审计裁剪、版本自增与软删。"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

from apps.chat_data_app.daos import ontology_action_type_dao as dao_module
from apps.chat_data_app.daos.ontology_action_type_dao import OntologyActionTypeDao


class _Scalars:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _Result:
    def __init__(self, rows):
        self._scalars = _Scalars(rows)

    def scalars(self):
        return self._scalars


class _FakeSession:
    def __init__(self, *result_batches):
        self.queue = [list(batch) for batch in result_batches]
        self.added: list[SimpleNamespace] = []
        self.flush_count = 0
        self.refresh_count = 0
        self.execute_count = 0

    async def execute(self, _stmt):
        self.execute_count += 1
        return _Result(self.queue.pop(0) if self.queue else [])

    def add(self, obj):
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = 100 + len(self.added)

    async def flush(self):
        self.flush_count += 1

    async def refresh(self, _obj):
        self.refresh_count += 1


def _install_session(monkeypatch, session):
    @asynccontextmanager
    async def scope():
        yield session

    monkeypatch.setattr(dao_module, "session_scope", scope)


def _row(**overrides):
    row = {
        "id": 1,
        "action_type_name": "update_order",
        "display_name": "更新订单",
        "description_text": "描述",
        "object_type_id": 2,
        "parameter_schema_json": json.dumps([{"name": "status"}]),
        "edit_schema_json": json.dumps([{"operation": "set_property"}]),
        "submission_criteria_json": json.dumps({"required": True}),
        "config_version": 1,
        "lifecycle_status": "draft",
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


def _payload():
    return {
        "display_name": "更新订单",
        "description": "描述",
        "object_type_id": 2,
        "parameters": [{"name": "status"}],
        "edits": [{"operation": "set_property"}],
        "submission_criteria": {"required": True},
        "status": "active",
    }


def test_json_helpers_tolerate_empty_and_invalid_values():
    assert dao_module._parse_json_list("") == []
    assert dao_module._parse_json_list(None) == []
    assert dao_module._parse_json_list("not-json") == []
    assert dao_module._parse_json_list('{"a": 1}') == []
    assert dao_module._parse_json_list('[{"a": 1}, 2, "x"]') == [{"a": 1}]

    assert dao_module._parse_json_obj(None) == {}
    assert dao_module._parse_json_obj("") == {}
    assert dao_module._parse_json_obj("not-json") == {}
    assert dao_module._parse_json_obj("[1, 2]") == {}
    assert dao_module._parse_json_obj('{"a": 1}') == {"a": 1}

    assert dao_module._format_time(None) == ""


def test_row_to_dict_can_skip_audit_fields():
    data = dao_module._row_to_dict(_row(create_time=None), include_audit=False)

    assert data["action_type_name"] == "update_order"
    assert data["parameters"] == [{"name": "status"}]
    assert data["submission_criteria"] == {"required": True}
    assert "create_time" not in data
    assert "update_by_name" not in data


def test_list_action_types_filters_by_object_type(monkeypatch):
    session = _FakeSession([_row()])
    _install_session(monkeypatch, session)

    rows = asyncio.run(OntologyActionTypeDao().list_action_types_async(object_type_id="2"))

    assert [item["action_type_name"] for item in rows] == ["update_order"]
    assert session.execute_count == 1


def test_get_action_type_include_deleted(monkeypatch):
    session = _FakeSession([_row(delete_flag=1)])
    _install_session(monkeypatch, session)

    result = asyncio.run(OntologyActionTypeDao().get_action_type_async("update_order", include_deleted=True))

    assert result is not None
    assert result["delete_flag"] == 1


def test_list_and_get_default_to_active_rows_only(monkeypatch):
    session = _FakeSession([_row()], [_row()])
    _install_session(monkeypatch, session)
    dao = OntologyActionTypeDao()

    assert [item["delete_flag"] for item in asyncio.run(dao.list_action_types_async())] == [0]
    assert asyncio.run(dao.get_action_type_async("update_order"))["delete_flag"] == 0
    assert session.execute_count == 2


def test_upsert_rejects_active_duplicate_without_overwrite(monkeypatch):
    session = _FakeSession([_row()])
    _install_session(monkeypatch, session)

    result = asyncio.run(
        OntologyActionTypeDao().upsert_action_type_async("update_order", _payload(), allow_overwrite=False)
    )

    assert result is None
    assert session.added == []


def test_upsert_increments_version_for_active_row(monkeypatch):
    session = _FakeSession([_row(config_version=3)])
    _install_session(monkeypatch, session)

    result = asyncio.run(
        OntologyActionTypeDao().upsert_action_type_async("update_order", _payload(), allow_overwrite=True)
    )

    assert result is not None
    assert result["config_version"] == 4
    assert result["status"] == "active"
    assert session.refresh_count == 1
    assert session.flush_count == 1


def test_upsert_creates_new_definition_with_version_one(monkeypatch):
    session = _FakeSession([])
    _install_session(monkeypatch, session)

    result = asyncio.run(
        OntologyActionTypeDao().upsert_action_type_async("new_action", _payload(), allow_overwrite=False)
    )

    assert result is not None
    assert result["id"] == 101
    assert result["config_version"] == 1
    created = session.added[0]
    assert created.action_type_name == "new_action"
    assert created.create_by == ""


def test_upsert_revives_soft_deleted_row_and_resets_version(monkeypatch):
    session = _FakeSession([_row(delete_flag=1, config_version=8)])
    _install_session(monkeypatch, session)

    result = asyncio.run(
        OntologyActionTypeDao().upsert_action_type_async("update_order", _payload(), allow_overwrite=False)
    )

    assert result is not None
    assert result["config_version"] == 1
    assert result["delete_flag"] == 0
    assert session.added == []


def test_soft_delete_returns_true_then_false(monkeypatch):
    session = _FakeSession([_row()], [])
    _install_session(monkeypatch, session)
    dao = OntologyActionTypeDao()

    assert asyncio.run(dao.soft_delete_action_type_async("update_order", update_by="u2", update_by_name="李四")) is True
    assert asyncio.run(dao.soft_delete_action_type_async("missing")) is False
