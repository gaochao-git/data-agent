"""Action Type 服务分支补齐：参数/编辑归一化、提交条件求值、执行/撤销异常路径。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast

import pytest
from sqlalchemy.exc import IntegrityError

from apps.chat_data_app.services.ontology import action_type_service as m
from apps.chat_data_app.services.ontology.action_type_service import OntologyActionTypeService
from apps.chat_data_app.services.ontology.errors import (
    OntologyInvalidError,
    OntologyNotFoundError,
)
from apps.chat_data_app.services.ontology.object_errors import ObjectProjectionError

# ---------- 纯函数：对象键与编辑归一化 ----------


def test_local_object_key_variants():
    assert m._local_object_key("member:sales_order:ORD1", "sales_order") == "ORD1"
    assert m._local_object_key("sales_order:ORD1", "sales_order") == "ORD1"
    assert m._local_object_key("ORD1", "sales_order") == "ORD1"


@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("not-a-dict", "编辑值必须是对象"),
        ({"kind": "formula"}, "编辑值来源不支持"),
        ({"kind": "static"}, "缺少 value"),
        ({"kind": "parameter", "parameter": "missing"}, "不存在的参数"),
    ],
)
def test_normalize_edit_value_errors(value, match):
    with pytest.raises(OntologyInvalidError, match=match):
        m._normalize_edit_value(value, property_name="pay_status", parameter_names={"status"})


def _properties() -> dict:
    return {
        "order_no": {"property_name": "order_no", "is_identifier": True, "value_type": "String"},
        "pay_status": {"property_name": "pay_status", "value_type": "String"},
        "derived": {"property_name": "derived", "value_type": "String", "derivation": {"kind": "expression"}},
    }


def test_normalize_edit_item_rejects_derived_property():
    with pytest.raises(OntologyInvalidError, match="派生属性只读"):
        m._normalize_edit_item(
            {"property": "derived", "value": {"kind": "static", "value": "x"}},
            properties=_properties(),
            parameter_names=set(),
            edited_properties=set(),
        )


def test_validate_resolved_edits_missing_and_derived():
    with pytest.raises(OntologyInvalidError, match="目标属性不存在"):
        m._validate_resolved_edits([{"property": "missing", "resolved_value": "x"}], {})
    with pytest.raises(OntologyInvalidError, match="派生属性只读"):
        m._validate_resolved_edits(
            [{"property": "d", "resolved_value": "x"}],
            {"d": {"derivation": {"kind": "expression"}}},
        )


def test_resolve_create_values_missing_property_and_value():
    with pytest.raises(OntologyInvalidError, match="create_object 属性不存在"):
        m._resolve_create_values({"properties": [{"property": "missing", "resolved_value": "x"}]}, {})
    with pytest.raises(OntologyInvalidError, match="属性值缺失"):
        m._resolve_create_values(
            {"properties": [{"property": "a", "resolved_value": ""}]},
            {"a": {"value_type": "String"}},
        )


def test_normalize_create_object_edit_errors():
    props = _properties()
    with pytest.raises(OntologyInvalidError, match="非空 properties"):
        m._normalize_create_object_edit({}, properties=props, parameter_names=set())
    with pytest.raises(OntologyInvalidError, match="不能超过 20"):
        m._normalize_create_object_edit(
            {"properties": [{"property": "order_no", "value": {"kind": "static", "value": "x"}}] * 21},
            properties=props,
            parameter_names=set(),
        )
    with pytest.raises(OntologyInvalidError, match="属性不存在"):
        m._normalize_create_object_edit(
            {"properties": [{"property": "missing", "value": {"kind": "static", "value": "x"}}]},
            properties=props,
            parameter_names=set(),
        )
    with pytest.raises(OntologyInvalidError, match="派生属性只读"):
        m._normalize_create_object_edit(
            {"properties": [{"property": "derived", "value": {"kind": "static", "value": "x"}}]},
            properties=props,
            parameter_names=set(),
        )
    entry = {"property": "order_no", "value": {"kind": "static", "value": "x"}}
    with pytest.raises(OntologyInvalidError, match="属性重复"):
        m._normalize_create_object_edit(
            {"properties": [entry, dict(entry)]},
            properties=props,
            parameter_names=set(),
        )


def test_single_create_and_delete_edit_require_one_item():
    with pytest.raises(OntologyInvalidError, match="只能单独一条"):
        m._normalize_single_create_edit([{}, {}], properties={}, parameter_names=set(), write_mode="action_created")
    with pytest.raises(OntologyInvalidError, match="只能单独一条"):
        m._normalize_single_delete_edit([{}, {}], write_mode="action_writable")


def test_normalize_edits_rejects_empty_and_oversized():
    with pytest.raises(OntologyInvalidError, match="至少需要一个编辑操作"):
        m._normalize_edits([], properties={}, parameter_names=set(), write_mode="action_writable")
    with pytest.raises(OntologyInvalidError, match="编辑不能超过 20"):
        m._normalize_edits(
            [{"operation": "set_property"}] * 21,
            properties={},
            parameter_names=set(),
            write_mode="action_writable",
        )


def test_attach_object_type_name_reads_object_row(monkeypatch):
    async def _get_objects(self, _ids):
        return {2: {"object_type_name": "sales_order"}}

    monkeypatch.setattr(m.OntologyDao, "get_objects_by_ids_async", _get_objects)
    result = asyncio.run(m._attach_object_type_name({"object_type_id": 2}))
    assert result["object_type_name"] == "sales_order"

    # 查不到对象行时退回空名称，而不是抛错
    async def _empty(self, _ids):
        return {}

    monkeypatch.setattr(m.OntologyDao, "get_objects_by_ids_async", _empty)
    assert asyncio.run(m._attach_object_type_name({"object_type_id": 99}))["object_type_name"] == ""


def test_target_object_type_missing_raises(monkeypatch):
    async def _none(_name):
        return None

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _none)
    with pytest.raises(OntologyNotFoundError, match="不存在"):
        asyncio.run(m._target_object_type("missing"))


# ---------- 纯函数：参数与属性值类型 ----------


@pytest.mark.parametrize(
    ("param_type", "value", "ok"),
    [
        ("String", "x", True),
        ("Date", "2024-01-01", True),
        ("DateTime", "2024-01-01 00:00:00", True),
        ("Integer", 1, True),
        ("Integer", True, False),
        ("Integer", "1", False),
        ("Decimal", 1.5, True),
        ("Decimal", True, False),
        ("Boolean", True, True),
        ("Boolean", 1, False),
        ("Unknown", "x", False),
    ],
)
def test_validate_parameter_value(param_type, value, ok):
    param = {"type": param_type, "name": "p"}
    if ok:
        m._validate_parameter_value(param, value)
    else:
        with pytest.raises(OntologyInvalidError, match="类型应为"):
            m._validate_parameter_value(param, value)


@pytest.mark.parametrize(
    ("value_type", "value", "ok"),
    [
        ("String", "x", True),
        ("Integer", 1, True),
        ("Integer", True, False),
        ("Decimal", 1.5, True),
        ("Decimal", False, False),
        ("Boolean", False, True),
        ("Date", "2024-01-01", True),
        ("DateTime", "2024-01-01", True),
        ("enum", "A", True),
        ("Unknown", "x", False),
    ],
)
def test_validate_property_value(value_type, value, ok):
    prop = {"value_type": value_type}
    if ok:
        m._validate_property_value("a", prop, value)
    else:
        with pytest.raises(OntologyInvalidError, match="编辑值类型不符合"):
            m._validate_property_value("a", prop, value)


# ---------- 纯函数：提交条件 ----------


def test_normalize_submission_subject_variants():
    props = {"pay_status": {}}
    assert m._normalize_submission_subject(
        {"kind": "parameter", "name": "status"}, properties=props, parameter_names={"status"}
    ) == {"kind": "parameter", "name": "status"}
    assert m._normalize_submission_subject(
        {"kind": "object_property", "property": "pay_status"}, properties=props, parameter_names=set()
    ) == {"kind": "object_property", "property": "pay_status"}
    with pytest.raises(OntologyInvalidError, match="不存在的参数"):
        m._normalize_submission_subject(
            {"kind": "parameter", "name": "missing"}, properties=props, parameter_names=set()
        )
    with pytest.raises(OntologyInvalidError, match="不支持"):
        m._normalize_submission_subject({"kind": "user"}, properties=props, parameter_names=set())


def test_normalize_submission_condition_errors():
    props = {"pay_status": {}}
    with pytest.raises(OntologyInvalidError, match="算子不支持"):
        m._normalize_submission_condition(
            {"subject": {"kind": "object_property", "property": "pay_status"}, "operator": "like"},
            properties=props,
            parameter_names=set(),
        )
    with pytest.raises(OntologyInvalidError, match="缺少比较值"):
        m._normalize_submission_condition(
            {
                "subject": {"kind": "object_property", "property": "pay_status"},
                "operator": "is",
                "failure_message": "失败",
            },
            properties=props,
            parameter_names=set(),
        )


def test_normalize_submission_criteria_errors_and_valid():
    props = {"pay_status": {}}
    assert m._normalize_submission_criteria(None, properties=props, parameter_names=set()) == {}
    with pytest.raises(OntologyInvalidError, match="必须是对象"):
        m._normalize_submission_criteria("bad", properties=props, parameter_names=set())
    with pytest.raises(OntologyInvalidError, match="逻辑算子不支持"):
        m._normalize_submission_criteria(
            {"logic": "xor", "conditions": [{"x": 1}]}, properties=props, parameter_names=set()
        )
    with pytest.raises(OntologyInvalidError, match="至少需要一个条件项"):
        m._normalize_submission_criteria({"logic": "all", "conditions": []}, properties=props, parameter_names=set())
    condition = {
        "subject": {"kind": "object_property", "property": "pay_status"},
        "operator": "is_null",
        "failure_message": "不能为空",
    }
    with pytest.raises(OntologyInvalidError, match="不能超过 10"):
        m._normalize_submission_criteria(
            {"logic": "all", "conditions": [condition] * 11}, properties=props, parameter_names=set()
        )
    result = m._normalize_submission_criteria(
        {"logic": "any", "conditions": [condition]}, properties=props, parameter_names=set()
    )
    assert result["logic"] == "any"
    assert result["conditions"][0]["operator"] == "is_null"
    assert result["conditions"][0]["value"] is None


# ---------- 纯函数：比较与求值 ----------


@pytest.mark.parametrize(
    ("actual", "operator", "expected", "result"),
    [
        ("", "is_null", None, True),
        ("x", "is_null", None, False),
        (None, "is_not_null", None, False),
        ("x", "is_not_null", None, True),
        ("a", "in", ["a", "b"], True),
        ("c", "in", ["a", "b"], False),
        (["a", "b"], "includes_any", "a", True),
        (None, "includes_any", "a", False),
        (1, "is", 1.0, True),
        (1, "is_not", 2, True),
        (2, "gt", 1, True),
        (1, "lt", 2, True),
        ("a", "gt", 1, False),
        ("a", "like", "a", False),
        (Decimal("1.5"), "is", 1.5, True),
        (datetime(2024, 1, 1), "is", datetime(2024, 1, 1), True),
    ],
)
def test_compare_values(actual, operator, expected, result):
    assert m._compare_values(actual, operator, expected) is result


def test_coerce_comparable_handles_decimal_and_isoformat():
    assert m._coerce_comparable(Decimal("1.50")) == 1.5
    assert m._coerce_comparable(date(2024, 1, 1)) == "2024-01-01"


def test_evaluate_submission_criteria_parameter_and_any_logic():
    criteria = {
        "logic": "all",
        "conditions": [
            {
                "subject": {"kind": "parameter", "name": "status"},
                "operator": "is",
                "value": {"kind": "static", "value": "paid"},
                "failure_message": "状态必须是已支付",
            }
        ],
    }
    assert m._evaluate_submission_criteria(criteria, parameters={"status": "paid"}, row_properties={}) == []
    assert m._evaluate_submission_criteria(criteria, parameters={"status": "unpaid"}, row_properties={}) == [
        "状态必须是已支付"
    ]

    any_criteria = {
        "logic": "any",
        "conditions": [
            {
                "subject": {"kind": "object_property", "property": "pay_status"},
                "operator": "is",
                "value": {"kind": "static", "value": "paid"},
                "failure_message": "a",
            },
            {
                "subject": {"kind": "object_property", "property": "pay_status"},
                "operator": "is",
                "value": {"kind": "static", "value": "unpaid"},
                "failure_message": "b",
            },
        ],
    }
    assert m._evaluate_submission_criteria(any_criteria, parameters={}, row_properties={"pay_status": "unpaid"}) == []
    assert m._evaluate_submission_criteria(None, parameters={}, row_properties={}) == []


# ---------- 纯函数：编辑编译与 proposed changes ----------


def test_compile_edits_keeps_unknown_operation_raw():
    compiled = m._compile_edits([{"operation": "unknown", "x": 1}], object_key="k")
    assert compiled["property_changes"] == {}
    assert compiled["effects"] == [{"operation": "unknown", "raw": {"operation": "unknown", "x": 1}}]


def test_proposed_property_changes_skips_unchanged():
    compiled = {"object_key": "k", "property_changes": {"pay_status": "paid"}}
    result = m._proposed_property_changes(compiled, {"pay_status": "paid"})
    assert result["objects"][0]["kind"] == "unchanged"
    assert result["objects"][0]["property_changes"] == []


def test_proposed_effect_changes_create_and_unknown():
    created = m._proposed_effect_changes(
        {"operation": "create_object", "properties": {"order_no": "A1"}},
        {"object_key": "A1"},
    )
    assert created["objects"][0]["kind"] == "created"
    assert created["objects"][0]["property_changes"] == [{"property": "order_no", "current": None, "proposed": "A1"}]
    assert m._proposed_effect_changes({"operation": "unknown"}, {"object_key": "k"}) is None


def test_build_proposed_changes_falls_back_to_empty():
    compiled = {"object_key": "k", "property_changes": {}, "effects": [{"operation": "unknown"}]}
    assert m._build_proposed_changes(compiled, None) == {"objects": [], "links": []}


def test_test_run_edit_key_variants():
    props = {"order_no": {"is_identifier": True, "value_type": "String"}}
    key, errors = m._test_run_edit_key(
        "create_object",
        [{"properties": [{"property": "order_no", "resolved_value": "A1"}]}],
        props,
        "",
    )
    assert (key, errors) == ("A1", [])
    assert m._test_run_edit_key("delete_object", [{}], {}, "") == ("", ["delete_object 必须指定 object_key"])
    # properties 为空时跳过属性值校验
    assert m._test_run_edit_key("set_property", [{"property": "a"}], {}, "k") == ("k", [])


def test_fingerprint_value_normalizes_scalars():
    assert m._fingerprint_value(None) is None
    assert m._fingerprint_value(True) is True
    assert m._fingerprint_value(1.50) == "1.5"
    assert m._fingerprint_value(date(2024, 1, 1)) == "2024-01-01"
    assert m._fingerprint_value("  x  ") == "x"
    assert m._fingerprint_value(1) == "1"


def test_normalize_conflict_check_level_rejects_unknown():
    assert m._normalize_conflict_check_level("property") == "property"
    with pytest.raises(OntologyInvalidError, match="冲突检测级别不支持"):
        m._normalize_conflict_check_level("row")


# ---------- 服务：定义校验与执行前置 ----------


def _detail(*, object_type_name: str = "sales_order", write_mode: str = "action_writable") -> dict:
    return {
        "id": 2,
        "object_type_name": object_type_name,
        "status": "certified",
        "write_mode": write_mode,
        "properties": [
            {"property_name": "order_no", "is_identifier": True, "is_title": True, "value_type": "String"},
            {"property_name": "pay_status", "value_type": "String"},
            {"property_name": "amount", "value_type": "Decimal"},
        ],
    }


class _FakeDao:
    def __init__(self, items: dict[str, dict] | None = None):
        self.items = {name: dict(row) for name, row in (items or {}).items()}

    async def list_action_types_async(self, object_type_id=None):
        return [dict(row) for row in self.items.values()]

    async def get_action_type_async(self, name, **_kwargs):
        row = self.items.get(name)
        return dict(row) if row else None

    async def upsert_action_type_async(self, name, payload, *, allow_overwrite, **_kwargs):
        if name in self.items and not allow_overwrite:
            return None
        version = int(self.items.get(name, {}).get("config_version") or 1) + 1
        row = {"id": 1, "action_type_name": name, "config_version": version, **payload}
        self.items[name] = row
        return dict(row)

    async def soft_delete_action_type_async(self, name, **_kwargs):
        return self.items.pop(name, None) is not None


class _FakeExecutionDao:
    def __init__(self):
        self.executions: list[dict] = []
        self.edits: list[dict] = []
        self.execution: dict | None = None
        self.latest: dict | None = None
        self.replay: dict | None = None

    async def create_execution_async(self, **kwargs):
        row = {"id": len(self.executions) + 1, **kwargs}
        self.executions.append(row)
        return row

    async def append_edit_async(self, **kwargs):
        self.edits.append(kwargs)

    async def list_executions_async(self, **_kwargs):
        return []

    async def find_execution_by_idempotency_async(self, _name, _key):
        return self.replay

    async def get_execution_async(self, _execution_id):
        return dict(self.execution) if self.execution else None

    async def latest_edit_async(self, *_args):
        return self.latest

    async def mark_reverted_async(self, _execution_id, *, operator=""):
        return True


class _FakeInstanceDao:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.marked: list[dict] = []
        self.restored: list[dict] = []

    def _row(self, object_key):
        return self.rows.setdefault(
            object_key,
            {"generation": 1, "lifecycle_status": "active", "last_execution_id": 0},
        )

    async def get_instance_async(self, _object_type_id, object_key):
        row = self.rows.get(object_key)
        return dict(row) if row else None

    async def ensure_active_async(self, *, object_key, execution_id=0, **_kwargs):
        row = self._row(object_key)
        row["last_execution_id"] = int(execution_id or 0)
        return dict(row)

    async def mark_deleted_async(self, *, object_key, execution_id=0, **_kwargs):
        row = self._row(object_key)
        row["lifecycle_status"] = "deleted"
        row["last_execution_id"] = int(execution_id or 0)
        self.marked.append(dict(row))
        return dict(row)

    async def restore_async(self, *, object_key, execution_id=0, **_kwargs):
        row = self._row(object_key)
        row["lifecycle_status"] = "active"
        row["last_execution_id"] = int(execution_id or 0)
        self.restored.append(dict(row))
        return dict(row)

    async def revive_async(self, *, object_key, execution_id=0, **_kwargs):
        row = self._row(object_key)
        row["generation"] = int(row.get("generation") or 1) + 1
        row["lifecycle_status"] = "active"
        row["last_execution_id"] = int(execution_id or 0)
        return dict(row)


class _FakeActionObjectDao:
    def __init__(self):
        self.deleted: list[dict] = []
        self.restored: list[dict] = []
        self.created: list[dict] = []

    async def create_object_async(self, **kwargs):
        self.created.append(kwargs)
        return {"id": 1, **kwargs}

    async def soft_delete_object_async(self, **kwargs):
        self.deleted.append(kwargs)
        return True

    async def restore_object_async(self, **kwargs):
        self.restored.append(kwargs)
        return True

    async def get_object_including_deleted_async(self, _object_type_id, _object_key):
        return None


def _action_row(**overrides) -> dict:
    row = {
        "id": 5,
        "action_type_name": "update_order_status",
        "action_type_version": 1,
        "status": "certified",
        "object_type_id": 2,
        "object_type_name": "sales_order",
        "config_version": 1,
        "parameters": [{"name": "status", "type": "String", "required": False}],
        "edits": [
            {
                "operation": "set_property",
                "property": "pay_status",
                "value": {"kind": "static", "value": "paid"},
            }
        ],
        "submission_criteria": None,
    }
    row.update(overrides)
    return row


@pytest.fixture()
def _patched_object(monkeypatch):
    async def _object_detail(_name):
        return _detail()

    async def _attach(item):
        return {**item, "object_type_name": item.get("object_type_name", "sales_order")}

    async def _ensure(*_args, **_kwargs):
        return None

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _object_detail)
    monkeypatch.setattr(m, "_attach_object_type_name", _attach)
    monkeypatch.setattr(m, "ensure_object_type_in_datasource_group", _ensure)
    monkeypatch.setenv("CHAT_DATA_QUERY_MODE", "ontology")
    monkeypatch.setenv("CHAT_DATA_ONTOLOGY_ACTION_ENABLED", "1")


@asynccontextmanager
async def _noop_transaction():
    yield None


def _patch_execution(monkeypatch, target: dict | None = None) -> None:
    async def _read(*_args, **_kwargs):
        return target or {"object_key": "sales_order:ORD1", "properties": {"pay_status": "unpaid"}}

    monkeypatch.setattr(m, "transaction_scope", _noop_transaction)
    monkeypatch.setattr(m, "read_object_projection", _read)


def _service(row: dict | None = None, **kwargs) -> OntologyActionTypeService:
    return OntologyActionTypeService(
        dao=cast(Any, _FakeDao({row["action_type_name"]: row} if row else {})),
        execution_dao=cast(Any, kwargs.get("execution_dao") or _FakeExecutionDao()),
        action_object_dao=cast(Any, kwargs.get("action_object_dao") or _FakeActionObjectDao()),
        instance_dao=cast(Any, kwargs.get("instance_dao") or _FakeInstanceDao()),
    )


def test_upsert_rejects_overlong_display_name(_patched_object):
    row = _action_row()
    row["submission_criteria"] = None
    payload = {
        "object_type_name": "sales_order",
        "display_name": "x" * 129,
        "parameters": [{"name": "status", "type": "String"}],
        "edits": [
            {"operation": "set_property", "property": "pay_status", "value": {"kind": "static", "value": "paid"}}
        ],
    }
    with pytest.raises(OntologyInvalidError, match="长度限制"):
        asyncio.run(_service().upsert_action_type_async("update_order_status", payload))


def test_execute_missing_action_and_missing_object_type(_patched_object):
    with pytest.raises(OntologyNotFoundError, match="Action Type 不存在"):
        asyncio.run(_service().execute_action_type_async("missing", object_key="ORD1", parameters={}))
    with pytest.raises(OntologyInvalidError, match="缺少目标对象类型"):
        asyncio.run(
            _service(_action_row(object_type_name="")).execute_action_type_async(
                "update_order_status", object_key="ORD1", parameters={}
            )
        )


def test_execute_replay_finder_absent_still_executes(_patched_object, monkeypatch):
    class _NoFinderDao(_FakeExecutionDao):
        find_execution_by_idempotency_async = None

    _patch_execution(monkeypatch)
    service = _service(_action_row(), execution_dao=_NoFinderDao())
    result = asyncio.run(
        service.execute_action_type_async(
            "update_order_status", object_key="ORD1", parameters={"status": "paid"}, idempotency_key="k"
        )
    )
    assert result["idempotent_replay"] is False


# ---------- 服务：create_object 执行 ----------


def test_create_object_rejects_read_only_write_mode(_patched_object, monkeypatch):
    async def _read_only(_name):
        return _detail(write_mode="read_only")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _read_only)
    row = _action_row(
        edits=[
            {
                "operation": "create_object",
                "properties": [{"property": "order_no", "value": {"kind": "static", "value": "A1"}}],
            }
        ]
    )
    with pytest.raises(OntologyInvalidError, match="create_object 仅支持写性为 action_created"):
        asyncio.run(_service(row).execute_action_type_async("update_order_status", object_key="", parameters={}))


def test_create_object_submission_failure_blocks_write(_patched_object, monkeypatch):
    async def _action_created(_name):
        return _detail(write_mode="action_created")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _action_created)
    _patch_execution(monkeypatch)
    criteria = {
        "logic": "all",
        "conditions": [
            {
                "subject": {"kind": "object_property", "property": "order_no"},
                "operator": "is",
                "value": {"kind": "static", "value": "B1"},
                "failure_message": "订单号不匹配",
            }
        ],
    }
    row = _action_row(
        submission_criteria=criteria,
        edits=[
            {
                "operation": "create_object",
                "properties": [{"property": "order_no", "value": {"kind": "static", "value": "A1"}}],
            }
        ],
    )
    with pytest.raises(OntologyInvalidError, match="订单号不匹配"):
        asyncio.run(_service(row).execute_action_type_async("update_order_status", object_key="", parameters={}))


# ---------- 服务：delete_object 执行 ----------


def test_delete_object_rejects_read_only_and_missing_key(_patched_object, monkeypatch):
    async def _read_only(_name):
        return _detail(write_mode="read_only")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _read_only)
    row = _action_row(edits=[{"operation": "delete_object"}])
    with pytest.raises(OntologyInvalidError, match="read_only 对象类型禁止删除"):
        asyncio.run(_service(row).execute_action_type_async("update_order_status", object_key="ORD1", parameters={}))

    async def _writable(_name):
        return _detail(write_mode="action_writable")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _writable)
    with pytest.raises(OntologyInvalidError, match="必须指定 object_key"):
        asyncio.run(_service(row).execute_action_type_async("update_order_status", object_key="", parameters={}))


def test_delete_object_submission_failure_blocks_write(_patched_object, monkeypatch):
    _patch_execution(monkeypatch, {"object_key": "sales_order:ORD1", "properties": {"pay_status": "paid"}})
    criteria = {
        "logic": "all",
        "conditions": [
            {
                "subject": {"kind": "object_property", "property": "pay_status"},
                "operator": "is",
                "value": {"kind": "static", "value": "unpaid"},
                "failure_message": "只有未支付订单可删除",
            }
        ],
    }
    row = _action_row(submission_criteria=criteria, edits=[{"operation": "delete_object"}])
    with pytest.raises(OntologyInvalidError, match="只有未支付订单可删除"):
        asyncio.run(_service(row).execute_action_type_async("update_order_status", object_key="ORD1", parameters={}))


def test_delete_action_created_calls_soft_delete(_patched_object, monkeypatch):
    async def _action_created(_name):
        return _detail(write_mode="action_created")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _action_created)
    _patch_execution(monkeypatch, {"object_key": "sales_order:SO-1", "properties": {}})
    action_dao = _FakeActionObjectDao()
    service = _service(_action_row(edits=[{"operation": "delete_object"}]), action_object_dao=action_dao)
    result = asyncio.run(service.execute_action_type_async("update_order_status", object_key="SO-1", parameters={}))
    assert result["lifecycle_status"] == "deleted"
    assert action_dao.deleted[0]["object_key"] == "SO-1"


def test_delete_action_created_skips_missing_soft_delete(_patched_object, monkeypatch):
    class _NoSoftDeleteDao(_FakeActionObjectDao):
        soft_delete_object_async = None

    async def _action_created(_name):
        return _detail(write_mode="action_created")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _action_created)
    _patch_execution(monkeypatch, {"object_key": "sales_order:SO-1", "properties": {}})
    service = _service(_action_row(edits=[{"operation": "delete_object"}]), action_object_dao=_NoSoftDeleteDao())
    result = asyncio.run(service.execute_action_type_async("update_order_status", object_key="SO-1", parameters={}))
    assert result["lifecycle_status"] == "deleted"


# ---------- 服务：IntegrityError 幂等重放 ----------


def _integrity_error() -> IntegrityError:
    return IntegrityError("stmt", {}, Exception("dup"))


def test_execute_integrity_error_reraises_when_no_replay(_patched_object, monkeypatch):
    class _BrokenDao(_FakeExecutionDao):
        async def create_execution_async(self, **_kwargs):
            raise _integrity_error()

    _patch_execution(monkeypatch)
    service = _service(_action_row(), execution_dao=_BrokenDao())
    with pytest.raises(IntegrityError):
        asyncio.run(
            service.execute_action_type_async(
                "update_order_status", object_key="ORD1", parameters={"status": "paid"}, idempotency_key="k"
            )
        )


def test_execute_integrity_error_returns_replay_if_found(_patched_object, monkeypatch):
    class _ReplayOnRetryDao(_FakeExecutionDao):
        def __init__(self):
            super().__init__()
            self.calls = 0
            self.replay = {"object_key": "sales_order:ORD1", "edits": [], "compiled_edits": {}}

        async def find_execution_by_idempotency_async(self, _name, _key):
            self.calls += 1
            return None if self.calls == 1 else dict(self.replay)

        async def create_execution_async(self, **_kwargs):
            raise _integrity_error()

    _patch_execution(monkeypatch)
    service = _service(_action_row(), execution_dao=_ReplayOnRetryDao())
    result = asyncio.run(
        service.execute_action_type_async(
            "update_order_status", object_key="ORD1", parameters={"status": "paid"}, idempotency_key="k"
        )
    )
    assert result["idempotent_replay"] is True
    assert result["object_key"] == "sales_order:ORD1"


# ---------- 服务：test run ----------


def test_test_run_missing_action_raises(_patched_object):
    with pytest.raises(OntologyNotFoundError, match="Action Type 不存在"):
        asyncio.run(_service().test_run_action_type_async("missing", {}))


def test_test_run_object_not_visible_reports_end_user_error(_patched_object, monkeypatch):
    async def _invisible(*_args, **_kwargs):
        raise ObjectProjectionError("对象不存在: sales_order:ORD1")

    monkeypatch.setattr(m, "read_object_projection", _invisible)
    result = asyncio.run(
        _service(_action_row()).test_run_action_type_async("update_order_status", {}, object_key="ORD1")
    )
    assert result["errors"]["end_user_facing"] == ["对象不存在: sales_order:ORD1"]
    assert result["baseline"] is None
    step = next(item for item in result["execution_log"] if item["step"] == "submission_criteria")
    assert step["status"] == "skipped"


def test_test_run_create_object_builds_create_baseline(_patched_object, monkeypatch):
    async def _action_created(_name):
        return _detail(write_mode="action_created")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _action_created)
    row = _action_row(
        edits=[
            {
                "operation": "create_object",
                "properties": [{"property": "order_no", "value": {"kind": "static", "value": "A1"}}],
            }
        ]
    )
    result = asyncio.run(_service(row).test_run_action_type_async("update_order_status", {}))
    assert result["baseline"]["row_hash_scope"] == "create"
    assert result["baseline"]["object_key"] == "A1"
    step = next(item for item in result["execution_log"] if item["step"] == "submission_criteria")
    assert step["status"] == "ok"


# ---------- 服务：撤销异常路径 ----------


def _execution_row(**overrides) -> dict:
    row = {
        "id": 42,
        "action_type_name": "update_order_status",
        "status": "succeeded",
        "create_by": "u1",
        "object_key": "sales_order:ORD1",
        "edited_object_keys": ["sales_order:ORD1"],
        "action_type_version": 1,
        "revert_of_execution_id": 0,
        "edits": [{"operation": "set_property", "property": "pay_status"}],
        "baseline": {"object_generation": 1, "effective_values": {"pay_status": "unpaid"}},
    }
    row.update(overrides)
    return row


def test_revert_missing_action_raises(_patched_object):
    with pytest.raises(OntologyNotFoundError, match="Action Type 不存在"):
        asyncio.run(_service().revert_execution_async("missing", 42, operator="u1"))


def test_revert_missing_execution_and_name_mismatch(_patched_object):
    service = _service(_action_row())
    with pytest.raises(OntologyNotFoundError, match="执行记录不存在"):
        asyncio.run(service.revert_execution_async("update_order_status", 42, operator="u1"))

    execution_dao = _FakeExecutionDao()
    execution_dao.execution = _execution_row(action_type_name="other_action")
    service = _service(_action_row(), execution_dao=execution_dao)
    with pytest.raises(OntologyNotFoundError, match="执行记录不存在"):
        asyncio.run(service.revert_execution_async("update_order_status", 42, operator="u1"))


def test_revert_unsupported_operation_raises(_patched_object):
    execution_dao = _FakeExecutionDao()
    execution_dao.execution = _execution_row(edits=[{"operation": "insert_object"}])
    service = _service(_action_row(), execution_dao=execution_dao)
    with pytest.raises(OntologyInvalidError, match="不支持的撤销操作"):
        asyncio.run(service.revert_execution_async("update_order_status", 42, operator="u1"))


def test_revert_create_rejects_missing_or_changed_instance(_patched_object):
    execution_dao = _FakeExecutionDao()
    execution_dao.execution = _execution_row(
        object_key="SO-1",
        edits=[{"operation": "create_object", "properties": []}],
        baseline={"object_generation": 0},
    )
    with pytest.raises(OntologyInvalidError, match="不能再撤销这次创建"):
        asyncio.run(
            _service(_action_row(), execution_dao=execution_dao).revert_execution_async(
                "update_order_status", 42, operator="u1"
            )
        )

    instance_dao = _FakeInstanceDao()
    instance_dao.rows["sales_order:SO-1"] = {"generation": 1, "lifecycle_status": "active", "last_execution_id": 42}
    execution_dao.latest = {"execution_id": 99}
    with pytest.raises(OntologyInvalidError, match="创建后又被编辑过"):
        asyncio.run(
            _service(_action_row(), execution_dao=execution_dao, instance_dao=instance_dao).revert_execution_async(
                "update_order_status", 42, operator="u1"
            )
        )


def test_revert_delete_action_created_skips_missing_restore(_patched_object, monkeypatch):
    class _NoRestoreDao(_FakeActionObjectDao):
        restore_object_async = None

    async def _action_created(_name):
        return _detail(write_mode="action_created")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _action_created)
    monkeypatch.setattr(m, "transaction_scope", _noop_transaction)
    instance_dao = _FakeInstanceDao()
    instance_dao.rows["sales_order:ORD1"] = {"generation": 1, "lifecycle_status": "deleted", "last_execution_id": 42}
    execution_dao = _FakeExecutionDao()
    execution_dao.execution = _execution_row(
        edits=[{"operation": "delete_object"}],
        baseline={"object_generation": 1, "effective_values": {}},
    )
    service = _service(
        _action_row(),
        execution_dao=execution_dao,
        action_object_dao=_NoRestoreDao(),
        instance_dao=instance_dao,
    )
    asyncio.run(service.revert_execution_async("update_order_status", 42, operator="u1"))
    assert instance_dao.rows["sales_order:ORD1"]["lifecycle_status"] == "active"


def test_revert_create_without_soft_delete_marks_instance_deleted(_patched_object, monkeypatch):
    class _NoSoftDeleteDao(_FakeActionObjectDao):
        soft_delete_object_async = None

    monkeypatch.setattr(m, "transaction_scope", _noop_transaction)
    instance_dao = _FakeInstanceDao()
    instance_dao.rows["sales_order:SO-1"] = {"generation": 1, "lifecycle_status": "active", "last_execution_id": 42}
    execution_dao = _FakeExecutionDao()
    execution_dao.execution = _execution_row(
        object_key="SO-1",
        edits=[{"operation": "create_object", "properties": []}],
        baseline={"object_generation": 0},
    )
    execution_dao.latest = {"execution_id": 42}
    service = _service(
        _action_row(),
        execution_dao=execution_dao,
        action_object_dao=_NoSoftDeleteDao(),
        instance_dao=instance_dao,
    )
    result = asyncio.run(service.revert_execution_async("update_order_status", 42, operator="u1"))
    assert result["operation"] == "create_object"
    assert instance_dao.rows["sales_order:SO-1"]["lifecycle_status"] == "deleted"


def test_revert_delete_action_created_calls_restore(_patched_object, monkeypatch):
    async def _action_created(_name):
        return _detail(write_mode="action_created")

    monkeypatch.setattr(m.ontology_service, "get_object_type_async", _action_created)
    monkeypatch.setattr(m, "transaction_scope", _noop_transaction)
    instance_dao = _FakeInstanceDao()
    instance_dao.rows["sales_order:ORD1"] = {"generation": 1, "lifecycle_status": "deleted", "last_execution_id": 42}
    action_dao = _FakeActionObjectDao()
    execution_dao = _FakeExecutionDao()
    execution_dao.execution = _execution_row(
        edits=[{"operation": "delete_object"}],
        baseline={"object_generation": 1, "effective_values": {}},
    )
    service = _service(
        _action_row(),
        execution_dao=execution_dao,
        action_object_dao=action_dao,
        instance_dao=instance_dao,
    )
    result = asyncio.run(service.revert_execution_async("update_order_status", 42, operator="u1"))
    assert result["operation"] == "delete_object"
    assert action_dao.restored[0]["object_key"] == "ORD1"
    assert instance_dao.rows["sales_order:ORD1"]["lifecycle_status"] == "active"
