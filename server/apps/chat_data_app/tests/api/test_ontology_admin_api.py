"""本体一致性检查（Admin）接口契约测试：组合层打桩，纯函数行为不在此重复验证。"""

import pytest

from apps.chat_data_app.routers import ontology_admin as ontology_admin_routes

_URL = "/api/chatdata/admin/meta/ontology/consistency-check"


def _install_stubs(monkeypatch, *, bundle, findings=None, bindings=None, table=None):
    class _StubDao:
        def __init__(self):
            self.captured_binding_ids = None
            self.bundle_calls = 0

        async def load_injection_bundle_async(self):
            self.bundle_calls += 1
            return bundle

        async def list_source_bindings_async(self, object_type_ids):
            self.captured_binding_ids = sorted(object_type_ids)
            return list(bindings or [])

    stub_dao = _StubDao()
    monkeypatch.setattr(ontology_admin_routes, "OntologyDao", lambda: stub_dao)

    async def _table(_group_id, _table_name):
        return table

    monkeypatch.setattr(ontology_admin_routes, "get_group_table_async", _table)
    if findings is not None:
        monkeypatch.setattr(ontology_admin_routes, "_run_consistency_check", lambda _bundle: findings)
    return stub_dao


def _async_return(value):
    async def _inner(*args, **kwargs):
        return value

    return _inner


def test_consistency_check_contract(client, auth_headers, monkeypatch):
    bundle = {
        "object_types": [{"id": 1, "object_type_name": "customer", "write_mode": "read_only"}],
        "properties": [{"object_type_id": 1, "property_name": "customer_id"}],
        "relation_types": [],
        "mappings": [],
    }
    bindings = [
        {
            "object_type_id": 1,
            "datasource_group_id": "group-1",
            "physical_table": "customers",
            "source_kind": "table",
            "column_mappings": {"customer_id": "CUSTOMER_ID"},
        }
    ]
    table = {
        "datasource_group_id": "group-1",
        "physical_table": "customers",
        "source_kind": "table",
        "columns": [{"name": "CUSTOMER_ID", "type": "varchar"}],
    }
    findings = [
        {
            "code": "ONT_SOURCE_BINDING_MISSING",
            "severity": "error",
            "category": "ontology",
            "message": "对象类型「customer」没有物理来源绑定",
            "targets": ["customer"],
        },
        {
            "code": "ONT_PROP_UNMAPPED",
            "severity": "info",
            "category": "ontology",
            "message": "对象类型「customer」有 1 个属性未映射到模型维度",
            "targets": ["customer"],
        },
    ]
    stub_dao = _install_stubs(
        monkeypatch,
        bundle=bundle,
        findings=findings,
        bindings=bindings,
        table=table,
    )

    response = client.get(_URL, headers=auth_headers)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    data = payload["data"]
    assert data["group_count"] == 1
    assert data["object_type_count"] == 1
    assert stub_dao.captured_binding_ids == [1]
    assert stub_dao.bundle_calls == 1
    assert data["findings"] == findings
    assert data["summary"] == {"error": 1, "warning": 0, "info": 1}
    assert data["healthy"] is False


def test_consistency_check_scopes_bundle_by_ontology(client, auth_headers, monkeypatch):
    bundle = {
        "object_types": [
            {"id": 1, "object_type_name": "customer", "ontology_id": 2},
            {"id": 2, "object_type_name": "order", "ontology_id": 3},
        ],
        "properties": [{"id": 1, "object_type_id": 1}, {"id": 2, "object_type_id": 2}],
        "relation_types": [
            {"id": 1, "from_object_type_id": 1, "to_object_type_id": 2},
            {"id": 2, "from_object_type_id": 2, "to_object_type_id": 2},
        ],
        "mappings": [{"object_type_id": 1}, {"object_type_id": 2}],
    }
    source_bindings = [
        {
            "object_type_id": 1,
            "datasource_group_id": "group-1",
            "physical_table": "customers",
            "source_kind": "table",
            "column_mappings": {"customer_id": "CUSTOMER_ID"},
        }
    ]
    _install_stubs(
        monkeypatch,
        bundle=bundle,
        findings=[],
        bindings=source_bindings,
        table={
            "datasource_group_id": "group-1",
            "physical_table": "customers",
            "source_kind": "table",
            "columns": [{"name": "CUSTOMER_ID", "type": "varchar"}],
        },
    )
    captured: dict = {}

    def fake_check(filtered_bundle):
        captured["bundle"] = filtered_bundle
        return []

    monkeypatch.setattr(ontology_admin_routes, "_run_consistency_check", fake_check)
    response = client.get(_URL, params={"ontology_id": 2}, headers=auth_headers)
    assert response.status_code == 200
    filtered = captured["bundle"]
    assert [item["object_type_name"] for item in filtered["object_types"]] == ["customer"]
    assert [item["id"] for item in filtered["properties"]] == [1]
    assert filtered["relation_types"] == []
    assert filtered["mappings"][0]["physical_columns"] == {"CUSTOMER_ID": {"name": "CUSTOMER_ID", "type": "varchar"}}


def test_consistency_check_healthy(client, auth_headers, monkeypatch):
    _install_stubs(
        monkeypatch,
        bundle={"object_types": [], "properties": [], "relation_types": [], "mappings": []},
        findings=[],
    )
    response = client.get(_URL, headers=auth_headers)
    payload = response.json()
    assert payload["data"]["healthy"] is True
    assert payload["data"]["summary"] == {"error": 0, "warning": 0, "info": 0}


def test_consistency_check_empty_bundle(client, auth_headers, monkeypatch):
    """无 AI 可见对象时返回健康空报告。"""
    stub_dao = _install_stubs(
        monkeypatch,
        bundle={"object_types": [], "properties": [], "relation_types": [], "mappings": []},
        findings=[],
    )
    response = client.get(_URL, headers=auth_headers)
    payload = response.json()
    assert payload["data"]["group_count"] == 0
    assert payload["data"]["healthy"] is True
    assert stub_dao.bundle_calls == 1


def test_severity_summary_ignores_unknown_levels():
    from apps.chat_data_app.routers.ontology_admin import _severity_summary

    assert _severity_summary([{"severity": "fatal"}, {"severity": "info"}]) == {
        "error": 0,
        "warning": 0,
        "info": 1,
    }


def test_consistency_check_requires_auth(client, missing_header):
    response = client.get(_URL, **missing_header)
    assert response.status_code in (401, 403)


@pytest.fixture
def missing_header():
    return {"headers": {}}


def test_list_ontology_objects_contract(client, auth_headers, monkeypatch):
    async def fake_list(object_type_name, *, keyword="", limit=20, offset=0, **kwargs):
        assert keyword == "A00"
        return {
            "objects": [
                {"object_type": object_type_name, "object_key": "Order:A001", "properties": {"order_id": "A001"}}
            ],
            "has_more": False,
            "limit": limit,
            "offset": offset,
            "title_property": "order_id",
            "properties": ["order_id"],
        }

    monkeypatch.setattr(ontology_admin_routes, "list_object_projection", fake_list)
    response = client.get(
        "/api/chatdata/admin/meta/ontology/object-types/Order/objects",
        params={"keyword": "A00", "limit": 20, "offset": 0},
        headers=auth_headers,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["data"]["objects"][0]["object_key"] == "Order:A001"


def test_search_ontology_objects_contract(client, auth_headers, monkeypatch):
    async def fake_search(object_type_name, **kwargs):
        assert kwargs["filters"][0]["property"] == "amount"
        return {
            "objects": [{"object_type": object_type_name, "object_key": "Order:A001", "properties": {"amount": 10}}],
            "has_more": False,
            "limit": 20,
            "offset": 0,
            "total": 1,
            "title_property": "order_id",
            "properties": ["order_id", "amount"],
        }

    monkeypatch.setattr(ontology_admin_routes, "search_object_projection", fake_search)
    response = client.post(
        "/api/chatdata/admin/meta/ontology/object-types/Order/objects/search",
        json={
            "keyword": "A",
            "filters": [{"property": "amount", "operator": "gte", "value": "10"}],
            "sort": [{"property": "amount", "direction": "desc"}],
            "limit": 20,
            "offset": 0,
        },
        headers=auth_headers,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["data"]["total"] == 1
    assert payload["data"]["objects"][0]["object_key"] == "Order:A001"


def test_read_ontology_object_contract(client, auth_headers, monkeypatch):
    async def fake_read(object_type_name, object_key, **kwargs):
        return {
            "object_type": object_type_name,
            "object_key": f"{object_type_name}:{object_key}",
            "properties": {"order_id": object_key, "amount": 100},
            "links": {},
        }

    monkeypatch.setattr(ontology_admin_routes, "read_object_projection", fake_read)
    response = client.get(
        "/api/chatdata/admin/meta/ontology/object-types/Order/objects/read",
        params={"object_key": "A001"},
        headers=auth_headers,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["data"]["object_key"] == "Order:A001"
    assert payload["data"]["properties"]["amount"] == 100


_ACTION_BASE = "/api/chatdata/admin/meta/ontology/action-types"


def _action_payload():
    return {
        "object_type_name": "sales_order",
        "display_name": "更新订单状态",
        "parameters": [{"name": "status", "type": "String", "required": True}],
        "edits": [
            {
                "operation": "set_property",
                "property": "pay_status",
                "value": {"kind": "parameter", "parameter": "status"},
            }
        ],
        "status": "draft",
    }


def test_action_type_crud_and_test_run_contract(client, auth_headers, monkeypatch):
    class FakeService:
        def __init__(self):
            self.saved = None

        async def upsert_action_type_async(self, name, payload, **kwargs):
            self.saved = {"action_type_name": name, "object_type_name": payload["object_type_name"], **payload}
            return self.saved

        async def list_action_types_async(self, object_type_name=""):
            return [self.saved] if self.saved else []

        async def get_action_type_async(self, name):
            return self.saved if self.saved and self.saved["action_type_name"] == name else None

        async def delete_action_type_async(self, name, **kwargs):
            return None

        async def test_run_action_type_async(self, name, parameters, **_kwargs):
            return {"action_type_name": name, "parameters": parameters, "edits": [], "executed": False}

        async def list_executions_async(self, name, *, object_key="", limit=50):
            return [{"id": 7, "action_type_name": name, "object_key": object_key or "ORD2024000001"}]

        async def execute_action_type_async(self, name, *, object_key, parameters, **kwargs):
            return {
                "execution": {"id": 99, "action_type_name": name, "object_key": object_key},
                "object_type_name": "sales_order",
                "object_key": object_key,
                "edits": [],
            }

    fake = FakeService()
    monkeypatch.setattr(ontology_admin_routes, "_action_type_service", fake)

    saved = client.put(f"{_ACTION_BASE}/update_order_status", json=_action_payload(), headers=auth_headers)
    assert saved.status_code == 200
    assert saved.json()["data"]["action_type_name"] == "update_order_status"

    listed = client.get(_ACTION_BASE, headers=auth_headers)
    assert listed.json()["data"]["action_types"][0]["object_type_name"] == "sales_order"

    detail = client.get(f"{_ACTION_BASE}/update_order_status", headers=auth_headers)
    assert detail.json()["data"]["display_name"] == "更新订单状态"

    execution_list = client.get(
        f"{_ACTION_BASE}/update_order_status/executions",
        headers=auth_headers,
    )
    assert execution_list.json()["data"]["executions"][0]["id"] == 7

    test_run = client.post(
        f"{_ACTION_BASE}/update_order_status/test-run",
        json={"parameters": {"status": "paid"}},
        headers=auth_headers,
    )
    assert test_run.json()["data"]["executed"] is False

    executed = client.post(
        f"{_ACTION_BASE}/update_order_status/execute",
        json={"object_key": "ORD2024000001", "parameters": {"status": "paid"}},
        headers=auth_headers,
    )
    assert executed.json()["data"]["execution"]["id"] == 99
    assert executed.json()["data"]["object_key"] == "ORD2024000001"

    missing = client.get(f"{_ACTION_BASE}/missing_action", headers=auth_headers)
    assert missing.json()["status"] == "error"

    deleted = client.delete(f"{_ACTION_BASE}/update_order_status", headers=auth_headers)
    assert deleted.json()["status"] == "success"


def test_upsert_object_type_omits_unset_derivation_in_service_payload(client, auth_headers, monkeypatch):
    """HTTP 请求未传 derivation 时，service 收到的属性 payload 不能带 derivation: null（否则会清空定义）。"""
    captured: dict = {}

    async def fake_upsert(object_type_name, payload, **_kwargs):
        captured["payload"] = payload
        return {"object_type_name": object_type_name, "properties": payload["properties"]}

    monkeypatch.setattr(ontology_admin_routes.ontology_service, "upsert_object_type_async", fake_upsert)
    response = client.put(
        "/api/chatdata/admin/meta/ontology/object-types/Order",
        json={
            "display_name": "订单",
            "properties": [
                {"property_name": "order_id", "display_name": "订单ID", "is_identifier": True, "is_title": True}
            ],
        },
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert "derivation" not in captured["payload"]["properties"][0]


def test_object_search_multi_member_returns_results_contract(client, auth_headers, monkeypatch):
    captured: dict = {}

    async def fake_multi(object_type_name, **kwargs):
        captured["object_type"] = object_type_name
        captured["members"] = kwargs.get("member_datasource_ids")
        return {
            "status": "succeeded",
            "sql": "SELECT 1",
            "total_count": 2,
            "execution_time_ms": 6,
            "error": None,
            "query_mode": "ontology_find_objects",
            "results": [
                {
                    "member_datasource_id": member,
                    "member_name": member,
                    "status": "succeeded",
                    "sql": "SELECT 1",
                    "columns": ["object_key"],
                    "data": [{"object_key": f"{member}:customer:C1"}],
                    "total_count": 1,
                    "execution_time_ms": 6,
                    "error": None,
                }
                for member in ["ORG_CODE1", "ORG_CODE2"]
            ],
        }

    monkeypatch.setattr(ontology_admin_routes, "search_objects_multi_projection", fake_multi)
    response = client.post(
        "/api/chatdata/admin/meta/ontology/object-types/customer/objects/search",
        json={"member_datasource_ids": ["ORG_CODE1", "ORG_CODE2"], "limit": 10},
        headers=auth_headers,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert captured == {"object_type": "customer", "members": ["ORG_CODE1", "ORG_CODE2"]}
    assert [item["member_datasource_id"] for item in payload["data"]["results"]] == ["ORG_CODE1", "ORG_CODE2"]
    assert payload["data"]["total_count"] == 2


# ---------- Action 执行 / 撤销 接口契约（L2.2-b 新增参数透传） ----------


def test_execute_action_passes_baseline_and_conflict_level(client, auth_headers, monkeypatch):
    captured = {}

    class _StubService:
        async def execute_action_type_async(self, name, **kwargs):
            captured["name"] = name
            captured["kwargs"] = kwargs
            return {"execution": {"id": 7}, "idempotent_replay": False}

    monkeypatch.setattr(ontology_admin_routes, "_action_type_service", _StubService())
    response = client.post(
        "/api/chatdata/admin/meta/ontology/action-types/update_order/execute",
        json={
            "object_key": "ORD1",
            "parameters": {"status": "paid"},
            "expected_baseline": "sha256:abc",
            "conflict_check_level": "property",
        },
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert captured["name"] == "update_order"
    assert captured["kwargs"]["expected_baseline"] == "sha256:abc"
    assert captured["kwargs"]["conflict_check_level"] == "property"
    assert captured["kwargs"]["object_key"] == "ORD1"


def test_execute_action_rejects_unknown_conflict_level(client, auth_headers):
    response = client.post(
        "/api/chatdata/admin/meta/ontology/action-types/update_order/execute",
        json={"object_key": "ORD1", "parameters": {}, "conflict_check_level": "row"},
        headers=auth_headers,
    )
    assert response.status_code == 422


def test_revert_execution_passes_execution_id_and_operator(client, auth_headers, monkeypatch):
    captured = {}

    class _StubService:
        async def revert_execution_async(self, name, execution_id, **kwargs):
            captured["call"] = (name, execution_id)
            captured["kwargs"] = kwargs
            return {"reverted_execution_id": execution_id, "execution": {"id": 8}}

    monkeypatch.setattr(ontology_admin_routes, "_action_type_service", _StubService())
    response = client.post(
        "/api/chatdata/admin/meta/ontology/action-types/update_order/executions/42/revert",
        headers=auth_headers,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["data"]["reverted_execution_id"] == 42
    assert captured["call"] == ("update_order", 42)
    assert "operator" in captured["kwargs"]
