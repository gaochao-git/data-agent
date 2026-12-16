import asyncio
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

from apps.chat_data_app.routers import semantic_config
from apps.chat_data_app.services.semantic.core.common import build_table_columns_map
from apps.chat_data_app.services.semantic.run.semantic_quality_checker import first_structure_error
from utils.error_codes import ErrorCode


def _structure_error(datasource, metrics=None, dimensions=None, relationships=None):
    """结构硬门槛薄壳测试辅助：datasource 形态转 table_columns_map 后走统一入口。"""
    return first_structure_error(
        metrics or [],
        dimensions or [],
        relationships or [],
        table_columns_map=build_table_columns_map(datasource),
    )


from apps.chat_data_app.schema import (
    SemanticConfigBatchToggleRequest,
    SemanticConfigCreateRequest,
    SemanticConfigUpdateRequest,
)
from apps.chat_data_app.services.semantic.run import semantic_config_service


def test_semantic_permission_helpers():
    public = {"id": "cfg_b", "create_by": "admin"}

    assert semantic_config._with_semantic_config_permissions(public, "user_a")["scope_type"] == "public"
    assert semantic_config._with_semantic_config_permissions(public, "user_a")["can_manage"] is False
    assert semantic_config._with_semantic_config_permissions(public, "user_a", admin_manage=True)["can_manage"] is True


def test_first_structure_error_checks_dimensions_and_metrics():
    datasource = {
        "ds_tables": [
            {"table_name": "orders", "columns": [{"name": "amount"}, {"name": "city"}]},
        ]
    }

    assert (
        _structure_error(
            datasource,
            metrics=[{"name": "销售额", "table": "orders", "expression": "SUM(amount)"}],
            dimensions=[{"name": "城市", "table": "orders", "column": "city"}],
        )
        is None
    )
    assert "所属表不存在" in _structure_error(datasource, [], [{"name": "城市", "table": "missing", "column": "city"}])
    assert "字段不存在" in _structure_error(datasource, [], [{"name": "城市", "table": "orders", "column": "missing"}])
    assert "必须引用表" in _structure_error(
        datasource, [{"name": "销售额", "table": "orders", "expression": "SUM(price)"}], []
    )
    assert "字段显示名称重复" in _structure_error(
        datasource,
        metrics=[{"name": "数量", "table": "orders", "expression": "SUM(amount)"}],
        dimensions=[{"name": "数量", "table": "orders", "column": "city"}],
    )
    assert "字段显示名称不能为空" in _structure_error(
        datasource,
        metrics=[{"name": " ", "table": "orders", "expression": "SUM(amount)"}],
        dimensions=[],
    )
    assert "所属表不存在" in _structure_error(
        datasource,
        metrics=[{"name": "销售额", "table": "missing", "expression": "SUM(amount)"}],
        dimensions=[],
    )
    assert "缺少表结构" in _structure_error({"ds_tables": []}, [], [])


def test_first_structure_error_checks_operators_and_relationships():
    datasource = {
        "ds_tables": [
            {"table_name": "orders", "columns": [{"name": "user_id"}, {"name": "status"}]},
            {"table_name": "users", "columns": [{"name": "id"}, {"name": "level"}]},
        ]
    }
    dimensions = [
        {"name": "订单状态", "table": "orders", "column": "status", "allowed_operators": ["=", "IN"]},
        {"name": "用户等级", "table": "users", "table_alias": "u", "column": "level"},
    ]
    valid_relationship = [
        {
            "left_table": "orders",
            "right_table": "users",
            "right_alias": "u",
            "left_column": "user_id",
            "right_column": "id",
        }
    ]

    assert _structure_error(datasource, [], dimensions, valid_relationship) is None
    assert "不支持的过滤操作符" in _structure_error(
        datasource,
        [],
        [{**dimensions[0], "allowed_operators": ["contains"]}],
        [],
    )
    assert "右字段不存在" in _structure_error(
        datasource,
        [],
        dimensions,
        [{**valid_relationship[0], "right_column": "missing"}],
    )
    assert "缺少关联条件" in _structure_error(
        datasource,
        [],
        dimensions,
        [
            {
                "left_table": "orders",
                "right_table": "users",
                "right_alias": "u",
                "left_column": "",
                "right_column": "",
            }
        ],
    )
    assert "缺少关联路径" in _structure_error(datasource, [], dimensions, [])


def test_validate_semantic_logical_types_requires_enum_column_dict():
    class Manager:
        async def get_column_dict_async(self, datasource_id, table_name, column_name):
            if column_name == "status":
                return {"enum_values": [{"value": "1", "label": "有效"}]}
            if column_name == "empty_enum":
                return {"enum_values": []}
            return None

    manager = Manager()
    assert (
        asyncio.run(
            semantic_config_service.validate_semantic_logical_types(
                manager,
                "ds_a",
                [{"name": "状态", "table": "orders", "column": "status", "logical_type": "enum"}],
            )
        )
        is None
    )
    assert "请先维护字段字典枚举值" in asyncio.run(
        semantic_config_service.validate_semantic_logical_types(
            manager,
            "ds_a",
            [{"name": "空枚举", "table": "orders", "column": "empty_enum", "logical_type": "enum"}],
        )
    )
    assert (
        asyncio.run(
            semantic_config_service.validate_semantic_logical_types(
                manager,
                "ds_a",
                [{"name": "城市", "table": "orders", "column": "city", "logical_type": "text"}],
            )
        )
        is None
    )


def test_semantic_config_update_delete_toggle_error_edges(monkeypatch):
    manager = _patch_semantic_route_user_and_manager(monkeypatch)

    missing_ds = _response_payload(
        asyncio.run(
            semantic_config.update_admin_semantic_config(
                "missing",
                "cfg_public",
                SemanticConfigUpdateRequest(name="x"),
                object(),
            )
        )
    )
    invalid_update = _response_payload(
        asyncio.run(
            semantic_config.update_admin_semantic_config(
                "ds_a",
                "cfg_public",
                SemanticConfigUpdateRequest(
                    metrics=[{"name": "坏指标", "table": "orders", "expression": "SUM(missing_col)"}]
                ),
                object(),
            )
        )
    )

    original_update = manager.update_async

    async def update_missing_after_validate(**kwargs):
        return None

    manager.update_async = update_missing_after_validate
    vanished_update = _response_payload(
        asyncio.run(
            semantic_config.update_admin_semantic_config(
                "ds_a",
                "cfg_public",
                SemanticConfigUpdateRequest(name="x"),
                object(),
            )
        )
    )
    vanished_toggle = _response_payload(
        asyncio.run(semantic_config.toggle_admin_semantic_config("ds_a", "cfg_public", True, object()))
    )

    manager.update_async = original_update

    async def delete_returns_false(datasource_id, config_id, update_by="", update_by_name=""):
        return False

    manager.delete_async = delete_returns_false
    vanished_delete = _response_payload(
        asyncio.run(semantic_config.delete_admin_semantic_config("ds_a", "cfg_public", object()))
    )

    assert missing_ds["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert invalid_update["code"] == ErrorCode.CHATDATA_VALIDATION_FAILED
    assert vanished_update["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert vanished_toggle["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert vanished_delete["code"] == ErrorCode.CHATDATA_NOT_FOUND


def _response_payload(response):
    return json.loads(response.body.decode("utf-8"))


class _FakeSemanticManager:
    def __init__(self):
        self.datasource = {
            "id": "ds_a",
            "source_type": "mysql",
            "ds_tables": [
                {
                    "table_name": "orders",
                    "columns": [
                        {"name": "amount", "type": "decimal"},
                        {"name": "city", "type": "varchar"},
                        {"name": "order_id", "type": "varchar"},
                    ],
                }
            ],
        }
        self.config = {
            "id": "cfg_a",
            "name": "订单分析",
            "create_by": "user_a",
            "scope_type": "private",
            "metrics": [{"name": "销售额", "table": "orders", "expression": "SUM(amount)"}],
            "dimensions": [{"name": "城市", "table": "orders", "column": "city", "logical_type": "text"}],
            "relationships": [],
        }
        self.public_config = {
            "id": "cfg_public",
            "name": "公共指标",
            "create_by": "admin",
            "scope_type": "public",
            "metrics": [{"name": "销售额", "table": "orders", "expression": "SUM(amount)"}],
            "dimensions": [{"name": "城市", "table": "orders", "column": "city", "logical_type": "text"}],
            "relationships": [],
        }
        self.created_kwargs = None
        self.updated_kwargs = None
        self.deleted = None
        self.batch_toggle_error = None
        self.batch_toggle_result = None

    async def has_datasource_async(self, datasource_id):
        return datasource_id == "ds_a"

    async def get_datasource_async(self, datasource_id):
        return self.datasource if datasource_id == "ds_a" else None

    async def get_configs_async(self, datasource_id, user_id="", include_tables=True):
        if datasource_id != "ds_a":
            return []
        configs = [dict(self.public_config), dict(self.config)]
        if not user_id:
            return configs
        return [
            config
            for config in configs
            if config.get("scope_type") == "public"
            or (config.get("scope_type") == "private" and config.get("create_by") == user_id)
        ]

    async def get_config_async(self, datasource_id, config_id):
        if datasource_id != "ds_a":
            return None
        if config_id == "cfg_a":
            return dict(self.config)
        if config_id == "cfg_public":
            return dict(self.public_config)
        return None

    async def create_async(self, **kwargs):
        self.created_kwargs = dict(kwargs)
        return {"id": "cfg_new", "create_by": kwargs.get("create_by"), "scope_type": kwargs.get("scope_type"), **kwargs}

    async def update_async(self, **kwargs):
        self.updated_kwargs = dict(kwargs)
        if kwargs.get("config_id") == "cfg_a":
            result = dict(self.config)
        elif kwargs.get("config_id") == "cfg_public":
            result = dict(self.public_config)
        else:
            return None
        result.update({key: value for key, value in kwargs.items() if key not in {"datasource_id", "config_id"}})
        return result

    async def delete_async(self, datasource_id, config_id, update_by="", update_by_name=""):
        self.deleted = (datasource_id, config_id)
        return datasource_id == "ds_a" and config_id in {"cfg_a", "cfg_public"}

    async def batch_toggle_enabled_async(self, **kwargs):
        self.batch_toggle_kwargs = dict(kwargs)
        if self.batch_toggle_error:
            raise self.batch_toggle_error
        if self.batch_toggle_result is not None:
            return self.batch_toggle_result
        config_ids = kwargs.get("config_ids") or []
        updated = [config_id for config_id in config_ids if config_id != "missing"]
        return {
            "updated_ids": updated,
            "skipped_ids": [],
            "not_found_ids": ["missing"] if "missing" in config_ids else [],
            "updated_count": len(updated),
        }


def _patch_semantic_route_user_and_manager(monkeypatch, manager=None, user_id="user_a"):
    fake_manager = manager or _FakeSemanticManager()
    monkeypatch.setattr(semantic_config, "_get_current_user", lambda _request: SimpleNamespace(user_id=user_id))
    monkeypatch.setattr(semantic_config, "get_datasource_manager", lambda: fake_manager)
    monkeypatch.setattr(semantic_config, "get_semantic_config_service", lambda: fake_manager)
    return fake_manager


def test_semantic_config_list_create_update_delete_toggle_routes(monkeypatch):
    manager = _patch_semantic_route_user_and_manager(monkeypatch)

    list_payload = _response_payload(asyncio.run(semantic_config.list_semantic_configs("ds_a", object())))
    admin_list_payload = _response_payload(asyncio.run(semantic_config.list_admin_semantic_configs("ds_a", object())))
    missing_list = _response_payload(asyncio.run(semantic_config.list_semantic_configs("missing", object())))
    create_payload = SemanticConfigCreateRequest(
        name="新指标集",
        description="描述",
        enabled=True,
        metrics=[{"name": "销售额", "table": "orders", "expression": "SUM(amount)"}],
        dimensions=[{"name": "城市", "table": "orders", "column": "city", "logical_type": "text"}],
        relationships=[],
    )
    create_response = _response_payload(
        asyncio.run(semantic_config.create_admin_semantic_config("ds_a", create_payload, object()))
    )
    admin_create_response = _response_payload(
        asyncio.run(semantic_config.create_admin_semantic_config("ds_a", create_payload, object()))
    )
    update_payload = SemanticConfigUpdateRequest(
        name="订单分析V2",
        metrics=[{"name": "销售额", "table": "orders", "expression": "SUM(amount)"}],
        dimensions=[{"name": "城市", "table": "orders", "column": "city", "logical_type": "text"}],
        relationships=[],
    )
    update_response = _response_payload(
        asyncio.run(semantic_config.update_admin_semantic_config("ds_a", "cfg_public", update_payload, object()))
    )
    admin_update_response = _response_payload(
        asyncio.run(semantic_config.update_admin_semantic_config("ds_a", "cfg_public", update_payload, object()))
    )
    toggle_response = _response_payload(
        asyncio.run(semantic_config.toggle_admin_semantic_config("ds_a", "cfg_public", False, object()))
    )
    admin_toggle_response = _response_payload(
        asyncio.run(semantic_config.toggle_admin_semantic_config("ds_a", "cfg_public", False, object()))
    )
    delete_response = _response_payload(
        asyncio.run(semantic_config.delete_admin_semantic_config("ds_a", "cfg_public", object()))
    )
    admin_delete_response = _response_payload(
        asyncio.run(semantic_config.delete_admin_semantic_config("ds_a", "cfg_public", object()))
    )

    assert [item["id"] for item in list_payload["data"]["configs"]] == ["cfg_public", "cfg_a"]
    assert [item["can_manage"] for item in list_payload["data"]["configs"]] == [False, True]
    assert [item["id"] for item in admin_list_payload["data"]["configs"]] == ["cfg_public"]
    assert admin_list_payload["data"]["configs"][0]["can_manage"] is True
    assert missing_list["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert create_response["data"]["name"] == "新指标集"
    assert create_response["data"]["scope_type"] == "public"
    assert admin_create_response["data"]["scope_type"] == "public"
    assert manager.created_kwargs["scope_type"] == "public"
    assert update_response["data"]["name"] == "订单分析V2"
    assert admin_update_response["data"]["can_manage"] is True
    assert manager.updated_kwargs["update_by"] == "user_a"
    assert toggle_response["data"]["id"] == "cfg_public"
    assert toggle_response["data"]["enabled"] is False
    assert admin_toggle_response["data"]["id"] == "cfg_public"
    assert admin_toggle_response["data"]["enabled"] is False
    assert delete_response["data"]["config_id"] == "cfg_public"
    assert admin_delete_response["data"]["config_id"] == "cfg_public"
    assert manager.deleted == ("ds_a", "cfg_public")


def test_semantic_config_route_error_mappings(monkeypatch):
    manager = _patch_semantic_route_user_and_manager(monkeypatch, user_id="other_user")
    other_user_update = _response_payload(
        asyncio.run(
            semantic_config.update_admin_semantic_config(
                "ds_a",
                "cfg_a",
                SemanticConfigUpdateRequest(name="其他管理员可维护"),
                object(),
            )
        )
    )
    other_user_delete = _response_payload(
        asyncio.run(semantic_config.delete_admin_semantic_config("ds_a", "cfg_a", object()))
    )
    other_user_toggle = _response_payload(
        asyncio.run(semantic_config.toggle_admin_semantic_config("ds_a", "cfg_a", True, object()))
    )

    _patch_semantic_route_user_and_manager(monkeypatch, manager=manager, user_id="user_a")
    invalid_create = _response_payload(
        asyncio.run(
            semantic_config.create_admin_semantic_config(
                "ds_a",
                SemanticConfigCreateRequest(
                    name="坏指标集",
                    metrics=[{"name": "坏指标", "table": "orders", "expression": "SUM(missing_col)"}],
                    dimensions=[],
                    relationships=[],
                ),
                object(),
            )
        )
    )
    missing_update = _response_payload(
        asyncio.run(
            semantic_config.update_admin_semantic_config(
                "ds_a", "missing", SemanticConfigUpdateRequest(name="x"), object()
            )
        )
    )

    assert other_user_update["code"] == ErrorCode.CHATDATA_SEMANTIC_CONFIG_PERMISSION_DENIED
    assert other_user_delete["code"] == ErrorCode.CHATDATA_SEMANTIC_CONFIG_PERMISSION_DENIED
    assert other_user_toggle["code"] == ErrorCode.CHATDATA_SEMANTIC_CONFIG_PERMISSION_DENIED
    assert invalid_create["code"] == ErrorCode.CHATDATA_VALIDATION_FAILED
    assert missing_update["code"] == ErrorCode.CHATDATA_NOT_FOUND


def test_semantic_helper_edge_cases():
    class FakeManager:
        async def get_configs_async(self, datasource_id, user_id="", include_tables=True):
            assert datasource_id == "ds_a"
            assert user_id == "user_a"
            # HTTP 列表链路必须传 include_tables=False（表结构由独立 /schema 接口供给）
            assert include_tables is False
            return [
                {"id": "cfg_a", "scope_type": "public", "create_by": "admin"},
                {"id": "cfg_b", "scope_type": "private", "create_by": "user_a"},
            ]

    configs = asyncio.run(semantic_config._get_semantic_configs_for_user(FakeManager(), "ds_a", "user_a"))

    assert configs[0]["can_manage"] is False
    assert configs[1]["can_manage"] is True
    assert semantic_config_service.expression_uses_physical_column("", {"amount"}) is False
    assert semantic_config_service.expression_uses_physical_column("SUM(o.AMOUNT)", {"amount"}) is True
    assert semantic_config_service.expression_uses_physical_column("SUM(total_amount)", {"amount"}) is False


def test_list_semantic_configs_passes_current_user_to_manager(monkeypatch):
    captured = {}

    class FakeManager:
        async def has_datasource_async(self, datasource_id):
            assert datasource_id == "ds_a"
            return True

        async def get_configs_async(self, datasource_id, user_id="", include_tables=True):
            captured["datasource_id"] = datasource_id
            captured["user_id"] = user_id
            captured["include_tables"] = include_tables
            return [
                {"id": "public", "scope_type": "public"},
                {"id": "mine", "scope_type": "private", "create_by": "user_a"},
            ]

    monkeypatch.setattr(
        semantic_config, "_get_current_user", lambda _request: SimpleNamespace(user_id="user_a", username="张三")
    )
    manager = FakeManager()
    monkeypatch.setattr(semantic_config, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(semantic_config, "get_semantic_config_service", lambda: manager)

    payload = _response_payload(asyncio.run(semantic_config.list_semantic_configs("ds_a", object())))

    assert captured == {"datasource_id": "ds_a", "user_id": "user_a", "include_tables": False}
    assert [item["id"] for item in payload["data"]["configs"]] == ["public", "mine"]
    assert [item["can_manage"] for item in payload["data"]["configs"]] == [False, True]


def test_semantic_config_route_failure_branches(monkeypatch):
    class FailingCreateManager(_FakeSemanticManager):
        async def create_async(self, **kwargs):
            self.created_kwargs = kwargs
            return None

        async def update_async(self, **kwargs):
            self.updated_kwargs = kwargs
            return None

        async def delete_async(self, datasource_id, config_id, update_by="", update_by_name=""):
            return False

    manager = _patch_semantic_route_user_and_manager(monkeypatch, FailingCreateManager())

    missing_create_ds = _response_payload(
        asyncio.run(
            semantic_config.create_admin_semantic_config(
                "missing",
                SemanticConfigCreateRequest(name="x", metrics=[], dimensions=[], relationships=[]),
                object(),
            )
        )
    )
    create_failed = _response_payload(
        asyncio.run(
            semantic_config.create_admin_semantic_config(
                "ds_a",
                SemanticConfigCreateRequest(name="x", metrics=[], dimensions=[], relationships=[]),
                object(),
            )
        )
    )
    update_failed = _response_payload(
        asyncio.run(
            semantic_config.update_admin_semantic_config(
                "ds_a",
                "cfg_public",
                SemanticConfigUpdateRequest(name="x"),
                object(),
            )
        )
    )
    delete_failed = _response_payload(
        asyncio.run(semantic_config.delete_admin_semantic_config("ds_a", "cfg_public", object()))
    )
    toggle_failed = _response_payload(
        asyncio.run(semantic_config.toggle_admin_semantic_config("ds_a", "cfg_public", True, object()))
    )

    assert missing_create_ds["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert create_failed["code"] == ErrorCode.CHATDATA_SERVICE_ERROR
    assert update_failed["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert delete_failed["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert toggle_failed["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert manager.updated_kwargs["enabled"] is True


def test_semantic_route_exception_branches(monkeypatch):
    class RaisingManager(_FakeSemanticManager):
        async def has_datasource_async(self, datasource_id):
            raise RuntimeError("list failed")

        async def get_datasource_async(self, datasource_id):
            raise RuntimeError("get failed")

    _patch_semantic_route_user_and_manager(monkeypatch, RaisingManager())

    list_error = _response_payload(asyncio.run(semantic_config.list_semantic_configs("ds_a", object())))
    create_error = _response_payload(
        asyncio.run(
            semantic_config.create_admin_semantic_config(
                "ds_a",
                SemanticConfigCreateRequest(name="x", metrics=[], dimensions=[], relationships=[]),
                object(),
            )
        )
    )
    update_error = _response_payload(
        asyncio.run(
            semantic_config.update_admin_semantic_config(
                "ds_a", "cfg_public", SemanticConfigUpdateRequest(name="x"), object()
            )
        )
    )
    assert list_error["code"] == ErrorCode.CHATDATA_SERVICE_ERROR
    assert create_error["code"] == ErrorCode.CHATDATA_SERVICE_ERROR
    assert update_error["code"] == ErrorCode.CHATDATA_SERVICE_ERROR

    class RaisingMutationManager(_FakeSemanticManager):
        async def delete_async(self, datasource_id, config_id, update_by="", update_by_name=""):
            raise RuntimeError("delete failed")

        async def update_async(self, **kwargs):
            raise RuntimeError("toggle failed")

    _patch_semantic_route_user_and_manager(monkeypatch, RaisingMutationManager())
    delete_error = _response_payload(
        asyncio.run(semantic_config.delete_admin_semantic_config("ds_a", "cfg_public", object()))
    )
    toggle_error = _response_payload(
        asyncio.run(semantic_config.toggle_admin_semantic_config("ds_a", "cfg_public", True, object()))
    )
    assert delete_error["code"] == ErrorCode.CHATDATA_SERVICE_ERROR
    assert toggle_error["code"] == ErrorCode.CHATDATA_SERVICE_ERROR


def test_semantic_config_route_optional_update_and_missing_current_branches(monkeypatch):
    manager = _patch_semantic_route_user_and_manager(monkeypatch)
    payload = SemanticConfigUpdateRequest(
        description="新描述",
        business_notes="规则",
        enabled=False,
        metrics=[{"name": "销售额", "table": "orders", "expression": "SUM(amount)"}],
        dimensions=[{"name": "城市", "table": "orders", "column": "city", "logical_type": "text"}],
        relationships=[
            {
                "left_table": "orders",
                "left_alias": "orders",
                "right_table": "orders",
                "right_alias": "orders_2",
                "left_column": "order_id",
                "right_column": "order_id",
                "relationship_type": "one_to_one",
                "join_type": "inner",
            }
        ],
    )
    updated = _response_payload(
        asyncio.run(semantic_config.update_admin_semantic_config("ds_a", "cfg_public", payload, object()))
    )

    assert updated["status"] == "success"
    assert manager.updated_kwargs["description"] == "新描述"
    assert manager.updated_kwargs["business_notes"] == "规则"
    assert manager.updated_kwargs["enabled"] is False
    assert manager.updated_kwargs["relationships"][0]["join_type"] == "inner"

    class MissingConfigManager(_FakeSemanticManager):
        async def get_config_async(self, datasource_id, config_id):
            return None

    _patch_semantic_route_user_and_manager(monkeypatch, MissingConfigManager())
    delete_missing = _response_payload(
        asyncio.run(semantic_config.delete_admin_semantic_config("ds_a", "missing", object()))
    )
    toggle_missing = _response_payload(
        asyncio.run(semantic_config.toggle_admin_semantic_config("ds_a", "missing", True, object()))
    )
    assert delete_missing["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert toggle_missing["code"] == ErrorCode.CHATDATA_NOT_FOUND


def test_semantic_config_batch_toggle_message_helper():
    result = {"updated_ids": ["a", "b"], "skipped_ids": ["c"], "not_found_ids": ["d"], "updated_count": 2}

    assert semantic_config._build_batch_toggle_message(result, True) == "已启用 2 个指标集，1 个无权限，1 个不存在"
    assert semantic_config._build_batch_toggle_message(result, False) == "已禁用 2 个指标集，1 个无权限，1 个不存在"
    assert (
        semantic_config._build_batch_toggle_message(
            {"updated_ids": ["a"], "skipped_ids": [], "not_found_ids": []},
            True,
        )
        == "已启用 1 个指标集"
    )


def test_semantic_config_batch_toggle_routes(monkeypatch):
    manager = _patch_semantic_route_user_and_manager(monkeypatch)

    ok_payload = _response_payload(
        asyncio.run(
            semantic_config.batch_toggle_admin_semantic_configs(
                "ds_a",
                SemanticConfigBatchToggleRequest(config_ids=["cfg_a", "cfg_public", "missing"], enabled=False),
                object(),
            )
        )
    )
    admin_payload = _response_payload(
        asyncio.run(
            semantic_config.batch_toggle_admin_semantic_configs(
                "ds_a",
                SemanticConfigBatchToggleRequest(config_ids=["cfg_public"], enabled=True),
                object(),
            )
        )
    )
    admin_kwargs = dict(manager.batch_toggle_kwargs)
    empty_payload = _response_payload(
        asyncio.run(
            semantic_config.batch_toggle_admin_semantic_configs(
                "ds_a",
                SemanticConfigBatchToggleRequest(config_ids=[], enabled=True),
                object(),
            )
        )
    )
    blank_payload = _response_payload(
        asyncio.run(
            semantic_config.batch_toggle_admin_semantic_configs(
                "ds_a",
                SemanticConfigBatchToggleRequest(config_ids=["  ", "cfg_a", "cfg_a"], enabled=True),
                object(),
            )
        )
    )
    overflow_payload = _response_payload(
        asyncio.run(
            semantic_config.batch_toggle_admin_semantic_configs(
                "ds_a",
                SemanticConfigBatchToggleRequest(
                    config_ids=[f"cfg_{index}" for index in range(semantic_config.SEMANTIC_BATCH_TOGGLE_MAX_IDS + 1)],
                    enabled=True,
                ),
                object(),
            )
        )
    )

    assert ok_payload["data"]["updated_ids"] == ["cfg_a", "cfg_public"]
    assert ok_payload["data"]["not_found_ids"] == ["missing"]
    assert ok_payload["msg"] == "已禁用 2 个指标集，1 个不存在"
    assert admin_payload["data"]["updated_ids"] == ["cfg_public"]
    assert admin_kwargs["admin_manage"] is True
    assert admin_kwargs["enabled"] is True
    assert admin_kwargs["user_id"] == "user_a"
    assert empty_payload["code"] == ErrorCode.CHATDATA_VALIDATION_FAILED
    assert blank_payload["data"]["updated_ids"] == ["cfg_a"]
    assert overflow_payload["code"] == ErrorCode.CHATDATA_VALIDATION_FAILED

    manager.batch_toggle_result = {
        "updated_ids": [],
        "skipped_ids": ["cfg_public"],
        "not_found_ids": [],
        "updated_count": 0,
    }
    none_payload = _response_payload(
        asyncio.run(
            semantic_config.batch_toggle_admin_semantic_configs(
                "ds_a",
                SemanticConfigBatchToggleRequest(config_ids=["cfg_public"], enabled=True),
                object(),
            )
        )
    )
    assert none_payload["msg"] == "已启用 0 个指标集，1 个无权限"

    manager.batch_toggle_error = RuntimeError("batch failed")
    error_payload = _response_payload(
        asyncio.run(
            semantic_config.batch_toggle_admin_semantic_configs(
                "ds_a",
                SemanticConfigBatchToggleRequest(config_ids=["cfg_a"], enabled=True),
                object(),
            )
        )
    )
    assert error_payload["code"] == ErrorCode.CHATDATA_SERVICE_ERROR


def test_semantic_config_validate_route(monkeypatch):
    """保存前校验端点：结构错误拦截、跨模型口径提示、数据源缺失映射。"""
    _patch_semantic_route_user_and_manager(monkeypatch)

    payload = SemanticConfigCreateRequest(
        name="订单分析",
        enabled=True,
        metrics=[{"name": "销售额", "table": "orders", "expression": "SUM(amount)"}],
        dimensions=[{"name": "城市", "table": "orders", "column": "city", "logical_type": "text"}],
        relationships=[],
    )
    ok = _response_payload(
        asyncio.run(
            semantic_config.validate_admin_semantic_config("ds_a", payload, object(), exclude_config_id="cfg_a")
        )
    )
    admin_ok = _response_payload(
        asyncio.run(
            semantic_config.validate_admin_semantic_config("ds_a", payload, object(), exclude_config_id="cfg_a")
        )
    )
    missing_ds = _response_payload(
        asyncio.run(semantic_config.validate_admin_semantic_config("missing", payload, object()))
    )
    bad = SemanticConfigCreateRequest(
        name="坏模型",
        enabled=True,
        metrics=[{"name": "坏指标", "table": "orders", "expression": "SUM(missing_col)"}],
        dimensions=[],
        relationships=[],
    )
    structure_failed = _response_payload(
        asyncio.run(semantic_config.validate_admin_semantic_config("ds_a", bad, object()))
    )

    assert ok["data"]["structure_error"] == ""
    assert "CON_CROSS_MODEL_METRIC_DUPLICATE" in {item["code"] for item in ok["data"]["quality_findings"]}
    assert admin_ok["data"]["structure_error"] == ""
    assert missing_ds["code"] == ErrorCode.CHATDATA_NOT_FOUND
    assert structure_failed["data"]["structure_error"]
    assert structure_failed["data"]["quality_findings"] == []
