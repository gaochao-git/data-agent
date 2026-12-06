"""智能体人工评测路由 API 契约测试。

service 行为由 unit 测试覆盖；这里验证请求解析、操作人透传、
统一响应和错误码映射。
"""

import pytest

from apps.agent_app.agent_admin.services.evaluation_service import EvaluationNotFoundError
from apps.agent_app.routers.admin import evaluation as evaluation_routes
from utils.error_codes import ErrorCode

API_PREFIX = "/api/chatdata/admin/agent-evaluations"


class FakeEvaluationService:
    def __init__(self):
        self.calls: dict[str, dict] = {}
        self.results: dict[str, object] = {}
        self.errors: dict[str, Exception] = {}

    def _record(self, name: str, kwargs: dict, default=None):
        self.calls[name] = kwargs
        if name in self.errors:
            raise self.errors[name]
        return self.results.get(name, default)

    async def list_case_sets(self):
        return self._record("list_case_sets", {}, [])

    async def save_case_set(self, **kwargs):
        return self._record("save_case_set", kwargs)

    async def get_case_set(self, case_set_id: str):
        return self._record("get_case_set", {"case_set_id": case_set_id})

    async def delete_case_set(self, **kwargs):
        return self._record("delete_case_set", kwargs, False)

    async def create_run(self, **kwargs):
        return self._record("create_run", kwargs)

    async def list_runs(self, **kwargs):
        return self._record("list_runs", kwargs, {"runs": [], "total": 0})

    async def get_run(self, run_id: str):
        return self._record("get_run", {"run_id": run_id})

    async def save_run(self, **kwargs):
        return self._record("save_run", kwargs)

    async def update_task_status(self, **kwargs):
        return self._record("update_task_status", kwargs)

    async def delete_run(self, **kwargs):
        return self._record("delete_run", kwargs, False)


@pytest.fixture()
def fake_service(monkeypatch):
    service = FakeEvaluationService()
    monkeypatch.setattr(evaluation_routes, "build_evaluation_service", lambda: service)
    return service


def test_list_case_sets_contract_requires_forwarded_user(client, auth_headers, fake_service):
    fake_service.results["list_case_sets"] = [{"case_set_id": "sales"}]

    response = client.get(f"{API_PREFIX}/case-sets", headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["data"]["case_sets"] == [{"case_set_id": "sales"}]

    service_only_headers = {"X-Service-Token": auth_headers["X-Service-Token"]}
    denied = client.get(f"{API_PREFIX}/case-sets", headers=service_only_headers)
    assert denied.status_code == 401


def test_save_case_set_contract(client, auth_headers, fake_service):
    fake_service.results["save_case_set"] = {"case_set_id": "sales"}
    body = {
        "case_set_id": "sales",
        "case_set_name": "销售评测",
        "cases": [
            {
                "case_no": "case1",
                "question_text": "订单数？",
                "expected_answer": "5000",
                "remark_text": "",
                "sort_no": 0,
            }
        ],
    }

    response = client.post(f"{API_PREFIX}/case-sets", json=body, headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["data"]["case_set_id"] == "sales"
    assert fake_service.calls["save_case_set"] == {
        **body,
        "user_id": "user_a",
        "username": "测试用户",
    }


def test_save_case_set_rejects_invalid_cases(client, auth_headers, fake_service):
    empty_response = client.post(
        f"{API_PREFIX}/case-sets",
        json={"case_set_name": "空评测", "cases": []},
        headers=auth_headers,
    )
    assert empty_response.status_code == 422

    blank_question = client.post(
        f"{API_PREFIX}/case-sets",
        json={
            "case_set_name": "空问题",
            "cases": [{"question_text": "   ", "expected_answer": "5000"}],
        },
        headers=auth_headers,
    )
    assert blank_question.status_code == 422

    missing_answer = client.post(
        f"{API_PREFIX}/case-sets",
        json={"case_set_name": "空答案", "cases": [{"question_text": "订单数？"}]},
        headers=auth_headers,
    )
    assert missing_answer.status_code == 422


def test_get_and_delete_case_set_not_found(client, auth_headers, fake_service):
    get_response = client.get(f"{API_PREFIX}/case-sets/missing", headers=auth_headers)
    assert get_response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND

    delete_response = client.delete(f"{API_PREFIX}/case-sets/missing", headers=auth_headers)
    assert delete_response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND


def test_create_run_contract(client, auth_headers, fake_service):
    fake_service.results["create_run"] = {"run_id": "run_1"}
    body = {"case_set_id": "sales", "task_description": "验证订单查询"}

    response = client.post(f"{API_PREFIX}/runs", json=body, headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["data"]["run_id"] == "run_1"
    assert fake_service.calls["create_run"] == {
        **body,
        "user_id": "user_a",
        "username": "测试用户",
    }


def test_list_runs_contract(client, auth_headers, fake_service):
    fake_service.results["list_runs"] = {"runs": [{"run_id": "run_1"}], "total": 1, "page": 2, "page_size": 50}

    response = client.get(
        f"{API_PREFIX}/runs?case_set_id=sales&page=2&page_size=50",
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["total"] == 1
    assert fake_service.calls["list_runs"] == {"case_set_id": "sales", "page": 2, "page_size": 50}


def test_get_save_and_update_run_status_contract(client, auth_headers, fake_service):
    fake_service.results["get_run"] = {"run_id": "run_1", "task_status": "not_started"}
    get_response = client.get(f"{API_PREFIX}/runs/run_1", headers=auth_headers)
    assert get_response.json()["data"]["run_id"] == "run_1"

    save_body = {
        "task_description": "验证订单查询",
        "env_description": "测试环境",
        "task_status": "in_progress",
        "task_result": "问题1通过",
    }
    fake_service.results["save_run"] = {"run_id": "run_1", **save_body}
    save_response = client.put(f"{API_PREFIX}/runs/run_1", json=save_body, headers=auth_headers)
    assert save_response.status_code == 200
    assert fake_service.calls["save_run"] == {
        "run_id": "run_1",
        **save_body,
        "results": None,
        "user_id": "user_a",
        "username": "测试用户",
    }

    fake_service.results["update_task_status"] = {"run_id": "run_1", "task_status": "completed"}
    status_response = client.put(
        f"{API_PREFIX}/runs/run_1/status",
        json={"task_status": "completed"},
        headers=auth_headers,
    )
    assert status_response.status_code == 200
    assert fake_service.calls["update_task_status"] == {
        "run_id": "run_1",
        "task_status": "completed",
        "user_id": "user_a",
        "username": "测试用户",
    }


def test_save_run_forwards_case_results(client, auth_headers, fake_service):
    fake_service.results["save_run"] = {"run_id": "run_1"}
    body = {
        "task_description": "验证结果明细",
        "env_description": "dev",
        "task_status": "completed",
        "task_result": "",
        "results": [
            {
                "case_no": "case1",
                "actual_answer": "5000",
                "result_status": "passed",
                "fail_reason": "",
            }
        ],
    }

    response = client.put(f"{API_PREFIX}/runs/run_1", json=body, headers=auth_headers)

    assert response.status_code == 200
    assert fake_service.calls["save_run"] == {
        "run_id": "run_1",
        "task_description": "验证结果明细",
        "env_description": "dev",
        "task_status": "completed",
        "task_result": "",
        "results": [
            {
                "case_no": "case1",
                "actual_answer": "5000",
                "result_status": "passed",
                "fail_reason": "",
            }
        ],
        "user_id": "user_a",
        "username": "测试用户",
    }


def test_save_run_not_found_and_delete_run_contract(client, auth_headers, fake_service):
    body = {
        "task_description": "验证订单查询",
        "env_description": "测试环境",
        "task_status": "completed",
        "task_result": "通过",
    }
    missing_response = client.put(f"{API_PREFIX}/runs/missing", json=body, headers=auth_headers)
    assert missing_response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND

    fake_service.results["delete_run"] = True
    delete_response = client.delete(f"{API_PREFIX}/runs/run_1", headers=auth_headers)
    assert delete_response.status_code == 200
    assert fake_service.calls["delete_run"] == {
        "run_id": "run_1",
        "user_id": "user_a",
        "username": "测试用户",
    }


@pytest.mark.parametrize(
    ("method", "path", "service_name", "expected_code", "body"),
    [
        ("get", "/case-sets", "list_case_sets", ErrorCode.CHATDATA_AGENT_EVAL_CASE_SET_LIST_FAILED, None),
        (
            "post",
            "/case-sets",
            "save_case_set",
            ErrorCode.CHATDATA_AGENT_EVAL_CASE_SET_SAVE_FAILED,
            {
                "case_set_name": "t",
                "cases": [{"case_no": "case1", "question_text": "q", "expected_answer": "a"}],
            },
        ),
        (
            "delete",
            "/case-sets/a",
            "delete_case_set",
            ErrorCode.CHATDATA_AGENT_EVAL_CASE_SET_DELETE_FAILED,
            None,
        ),
        (
            "post",
            "/runs",
            "create_run",
            ErrorCode.CHATDATA_AGENT_EVAL_RUN_FAILED,
            {"case_set_id": "a", "task_description": "t"},
        ),
        ("get", "/runs", "list_runs", ErrorCode.CHATDATA_AGENT_EVAL_RUN_LIST_FAILED, None),
        ("get", "/runs/a", "get_run", ErrorCode.CHATDATA_AGENT_EVAL_RUN_DETAIL_FAILED, None),
        (
            "put",
            "/runs/a",
            "save_run",
            ErrorCode.CHATDATA_AGENT_EVAL_RUN_FAILED,
            {
                "task_description": "t",
                "env_description": "e",
                "task_status": "completed",
                "task_result": "",
            },
        ),
        (
            "put",
            "/runs/a/status",
            "update_task_status",
            ErrorCode.CHATDATA_AGENT_EVAL_RUN_FAILED,
            {"task_status": "completed"},
        ),
        ("delete", "/runs/a", "delete_run", ErrorCode.CHATDATA_AGENT_EVAL_RUN_DELETE_FAILED, None),
    ],
)
def test_route_unexpected_errors_use_endpoint_error_codes(
    client,
    auth_headers,
    fake_service,
    method,
    path,
    service_name,
    expected_code,
    body,
):
    fake_service.errors[service_name] = RuntimeError("boom")

    response = client.request(method.upper(), f"{API_PREFIX}{path}", json=body, headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["status"] == "error"
    assert response.json()["code"] == expected_code


def test_create_run_maps_not_found_error(client, auth_headers, fake_service):
    fake_service.errors["create_run"] = EvaluationNotFoundError("评测集不存在")

    response = client.post(
        f"{API_PREFIX}/runs",
        json={"case_set_id": "missing", "task_description": "验证"},
        headers=auth_headers,
    )

    assert response.json()["status"] == "error"
    assert response.json()["code"] == ErrorCode.CHATDATA_NOT_FOUND
