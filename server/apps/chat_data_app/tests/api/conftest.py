import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SERVER_ROOT = Path(__file__).resolve().parents[4]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

os.environ.setdefault("CHAT_DATA_HOME", "/tmp/fxcjg_test_data/chat_data")
os.environ["ENCRYPT_KEY"] = "00112233445566778899aabbccddeeff"
os.environ["SERVICE_AUTH_TOKEN"] = "qP+o6uU+z1wAYeHWi7ODmQ==:CIvqkqQXRoZf69isR8yD2PKhVNUQwM9ahic5sA1UGW0="
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_PASSWORD", "test")

from fastapi.exceptions import RequestValidationError  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

import auth  # noqa: E402
from apps.chat_data_app.bootstrap import initialize_chat_data_app  # noqa: E402
from apps.chat_data_app.routers import datasource_admin as datasource_admin_routes  # noqa: E402
from apps.chat_data_app.routers import datasource_public as datasource_public_routes  # noqa: E402
from apps.chat_data_app.routers import evaluation as evaluation_routes  # noqa: E402
from apps.chat_data_app.routers import semantic_config as semantic_config_routes  # noqa: E402
from apps.chat_data_app.routers.dashboard_internal import router as dashboard_internal_router  # noqa: E402
from apps.chat_data_app.routers.query_internal import router as query_internal_router  # noqa: E402
from apps.chat_data_app.services.dashboard import spec_service as dashboard_spec_service  # noqa: E402
from apps.chat_data_app.services.semantic.run import (  # noqa: E402
    semantic_model_repository,
    semantic_query_service,
)
from apps.chat_data_app.services.sql_run import providers as query_providers  # noqa: E402
from utils.crypto import decrypt_env_value  # noqa: E402
from utils.response import chatdata_http_exception_handler, chatdata_validation_exception_handler  # noqa: E402

SERVICE_AUTH_TOKEN_PLAIN = decrypt_env_value("SERVICE_AUTH_TOKEN")
auth.SERVICE_AUTH_TOKEN = SERVICE_AUTH_TOKEN_PLAIN
chat_data_router = initialize_chat_data_app()


app = FastAPI(title="ChatData API Contract Test")
# Starlette 的 handler 类型标注要求 exc 为 Exception；注册时按异常类型精确分发，
# 收窄签名（HTTPException / RequestValidationError）是运行时安全的。
app.add_exception_handler(StarletteHTTPException, chatdata_http_exception_handler)  # type: ignore[arg-type]
app.add_exception_handler(RequestValidationError, chatdata_validation_exception_handler)  # type: ignore[arg-type]
app.include_router(chat_data_router)
app.include_router(dashboard_internal_router)
app.include_router(query_internal_router)


@pytest.fixture(autouse=True)
def _no_project_binding_db(monkeypatch):
    """API 合约测试默认不查业务库；会话项目绑定由专项测试单独覆盖。"""
    from apps.chat_data_app.services import conversation_service

    async def _no_binding(_conversation_id, _user_id):
        return None

    monkeypatch.setattr(conversation_service, "get_project_binding", _no_binding)


@pytest.fixture()
def auth_headers():
    return {
        "X-Service-Token": SERVICE_AUTH_TOKEN_PLAIN,
        "X-User-Id": "user_a",
        "X-Username": "测试用户".encode(),
    }


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def _patch_test_services(monkeypatch, manager):
    semantic_service = FakeSemanticConfigService(manager)
    monkeypatch.setattr(datasource_admin_routes, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(datasource_admin_routes, "get_semantic_config_service", lambda: semantic_service)
    monkeypatch.setattr(datasource_public_routes, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(evaluation_routes, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(evaluation_routes, "get_semantic_config_service", lambda: semantic_service)
    monkeypatch.setattr(semantic_config_routes, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(semantic_config_routes, "get_semantic_config_service", lambda: semantic_service)
    monkeypatch.setattr(query_providers, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(semantic_query_service, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(semantic_query_service, "get_semantic_config_service", lambda: semantic_service)
    monkeypatch.setattr(semantic_model_repository, "get_datasource_manager", lambda: manager)
    monkeypatch.setattr(semantic_model_repository, "get_semantic_config_service", lambda: semantic_service)
    monkeypatch.setattr(dashboard_spec_service, "get_datasource_manager", lambda: manager)
    return semantic_service


@pytest.fixture()
def patch_datasource_manager(monkeypatch):
    return lambda manager: _patch_test_services(monkeypatch, manager)


class FakeDatasourceManager:
    def __init__(self):
        self.replaced_table_groups = None
        self.replaced_table_groups_operator = None
        self.replaced_column_dict = None
        self.replaced_column_dict_operator = None
        self.default_datasource_id = None
        self.default_update_by = None
        self.deleted_datasource_id = None
        self.delete_update_by = None
        self.datasources = {
            "ds_a": {
                "id": "ds_a",
                "group_id": "ds_a",
                "group_name": "数据源A",
                "description": "测试数据源",
                "source_type": "mysql",
                "source_config": {"database": "demo"},
                "mapped_modules": [],
                "is_default": False,
                "table_groups": [
                    {"table_group_name": "交易域", "table_names": ["orders"]},
                ],
                "ds_tables": [
                    {
                        "table_name": "orders",
                        "description": "订单表",
                        "columns": [
                            {"name": "id", "type": "int"},
                            {"name": "amount", "type": "decimal"},
                            {"name": "city", "type": "varchar"},
                            {"name": "status", "type": "tinyint", "description": "订单状态"},
                        ],
                    }
                ],
                "semantic_configs": [
                    {
                        "id": "cfg_a",
                        "name": "订单分析",
                        "description": "订单指标",
                        "enabled": True,
                        "scope_type": "private",
                        "create_by": "user_a",
                        "metrics": [{"name": "销售额", "expression": "SUM(amount)", "table": "orders"}],
                        "dimensions": [{"name": "城市", "column": "city", "table": "orders", "logical_type": "text"}],
                        "relationships": [],
                    },
                    {
                        "id": "cfg_public",
                        "name": "公共指标",
                        "enabled": True,
                        "scope_type": "public",
                        "create_by": "admin",
                        "metrics": [],
                        "dimensions": [],
                        "relationships": [],
                    },
                ],
            }
        }

    async def get_all_datasources_async(self, include_tables: bool = True):
        result = []
        for datasource in self.datasources.values():
            item = dict(datasource)
            item["ds_tables"] = list(datasource.get("ds_tables") or []) if include_tables else []
            result.append(item)
        return result

    async def get_authorized_datasources_async(
        self, include_tables: bool = True, user_id: str = "", username: str = ""
    ):
        return await self.get_all_datasources_async(include_tables=include_tables)

    async def can_access_datasource_async(self, datasource_id: str, user_id: str = "", username: str = ""):
        return datasource_id in self.datasources

    async def has_datasource_async(self, datasource_id: str):
        return datasource_id in self.datasources

    async def get_datasource_async(self, datasource_id: str):
        datasource = self.datasources.get(datasource_id)
        return dict(datasource) if datasource else None

    async def get_datasource_meta_async(self, datasource_id: str):
        datasource = self.datasources.get(datasource_id)
        return dict(datasource) if datasource else None

    async def get_datasource_by_group_name_async(self, name: str):
        for datasource in self.datasources.values():
            if datasource.get("group_name") == name:
                return dict(datasource)
        return None

    async def get_datasource_meta_by_group_name_async(self, name: str):
        return await self.get_datasource_by_group_name_async(name)

    async def get_cached_schema_async(self, datasource_id: str, table_names=None):
        datasource = self.datasources[datasource_id]
        tables = datasource.get("ds_tables") or []
        if table_names:
            table_set = set(table_names)
            return [item for item in tables if item.get("table_name") in table_set]
        return list(tables)

    async def get_live_schema_async(self, datasource_id: str, table_names=None, **_kwargs):
        return await self.get_cached_schema_async(datasource_id, table_names=table_names)

    async def update_datasource_async(self, datasource_id: str, **kwargs):
        datasource = self.datasources.get(datasource_id)
        if not datasource:
            return None
        if kwargs.get("name") is not None:
            datasource["group_name"] = kwargs["name"]
        if "description" in kwargs:
            datasource["description"] = kwargs["description"]
        if "mapped_modules" in kwargs:
            datasource["mapped_modules"] = kwargs["mapped_modules"]
        if "tables" in kwargs:
            datasource["ds_tables"] = kwargs["tables"]
        if "source_config" in kwargs:
            datasource["source_config"] = kwargs["source_config"]
        return dict(datasource)

    async def get_table_groups_async(self, datasource_id: str):
        datasource = self.datasources.get(datasource_id) or {}
        return list(datasource.get("table_groups") or [])

    async def get_table_groups_by_group_id_async(self, group_id: str):
        for datasource in self.datasources.values():
            if datasource.get("group_id") == group_id:
                return list(datasource.get("table_groups") or [])
        return []

    async def replace_table_groups_async(self, datasource_id: str, groups, operator: str = "", operator_name: str = ""):
        datasource = self.datasources.get(datasource_id)
        if not datasource:
            return False
        self.replaced_table_groups = list(groups)
        self.replaced_table_groups_operator = operator
        datasource["table_groups"] = list(groups)
        return True

    async def get_column_dict_async(self, datasource_id: str, table_name: str, column_name: str):
        datasource = self.datasources.get(datasource_id)
        if not datasource:
            return None
        for table in datasource.get("ds_tables") or []:
            if table.get("table_name") != table_name:
                continue
            if any(column.get("name") == column_name for column in table.get("columns") or []):
                return {
                    "enum_values": [{"value": "1", "label": "有效"}],
                    "storage_format": "",
                    "unit": "",
                }
        return None

    async def get_table_column_dicts_async(self, datasource_id: str, table_name: str):
        datasource = self.datasources.get(datasource_id)
        if not datasource:
            return None
        table = next((item for item in datasource.get("ds_tables") or [] if item.get("table_name") == table_name), None)
        if table is None:
            return None
        result = {}
        for column in table.get("columns") or []:
            column_dict = await self.get_column_dict_async(datasource_id, table_name, column.get("name") or "")
            if column_dict and any(column_dict.get(key) for key in ("enum_values", "storage_format", "unit")):
                result[column.get("name") or ""] = column_dict
        return result

    async def replace_column_dict_async(
        self,
        datasource_id: str,
        table_name: str,
        column_name: str,
        column_dict,
        operator: str = "",
        operator_name: str = "",
    ):
        current_dict = await self.get_column_dict_async(datasource_id, table_name, column_name)
        if current_dict is None:
            return None
        self.replaced_column_dict = dict(column_dict)
        self.replaced_column_dict_operator = operator
        return dict(column_dict)

    async def set_default_datasource_async(self, datasource_id: str, update_by: str = "", update_by_name: str = ""):
        if datasource_id not in self.datasources:
            return False
        for datasource in self.datasources.values():
            datasource["is_default"] = False
        self.datasources[datasource_id]["is_default"] = True
        self.default_datasource_id = datasource_id
        self.default_update_by = update_by
        return True

    async def clear_default_datasource_async(self, datasource_id: str, update_by: str = "", update_by_name: str = ""):
        datasource = self.datasources.get(datasource_id)
        if not datasource or not datasource.get("is_default"):
            return False
        datasource["is_default"] = False
        self.default_datasource_id = None
        self.default_update_by = update_by
        return True

    async def delete_datasource_async(self, datasource_id: str, update_by: str = "", update_by_name: str = ""):
        if datasource_id not in self.datasources:
            return False
        self.deleted_datasource_id = datasource_id
        self.delete_update_by = update_by
        return True


class FakeSemanticConfigService:
    """API 测试使用的独立语义配置服务，底层复用同一份内存数据。"""

    def __init__(self, datasource_manager: FakeDatasourceManager):
        self.datasource_manager = datasource_manager
        self.created_kwargs: dict[str, Any] | None = None
        self.updated_kwargs: dict[str, Any] | None = None
        self.deleted_config_id: str | None = None

    def _all_configs(self, datasource_id: str):
        return (self.datasource_manager.datasources.get(datasource_id) or {}).get("semantic_configs") or []

    async def get_configs_async(self, datasource_id: str, user_id: str = "", include_tables: bool = True):
        configs = self._all_configs(datasource_id)
        normalized_user_id = str(user_id or "").strip()
        if not normalized_user_id:
            return [dict(config) for config in configs]
        return [
            dict(config)
            for config in configs
            if config.get("scope_type", "public") == "public"
            or (
                config.get("scope_type") == "private"
                and str(config.get("create_by") or "").strip() == normalized_user_id
            )
        ]

    async def get_directory_async(self, datasource_id: str, user_id: str = ""):
        return [
            {
                "id": config.get("id"),
                "name": config.get("name") or "",
                "description": config.get("description") or "",
                "enabled": config.get("enabled", True),
                "metrics_total": len(config.get("metrics") or []),
                "dimensions_total": len(config.get("dimensions") or []),
            }
            for config in await self.get_configs_async(datasource_id, user_id)
        ]

    async def get_config_async(self, datasource_id: str, config_id: str, user_id: str = ""):
        for config in await self.get_configs_async(datasource_id, user_id):
            if config.get("id") == config_id:
                return config
        return None

    async def get_runtime_config_async(self, datasource_id: str, config_id: str, user_id: str = ""):
        return await self.get_config_async(datasource_id, config_id, user_id)

    async def get_runtime_configs_async(self, datasource_id: str, user_id: str = ""):
        return await self.get_configs_async(datasource_id, user_id)

    async def create_async(self, datasource_id: str, **kwargs):
        self.created_kwargs = {"datasource_id": datasource_id, **kwargs}
        config = {"id": "cfg_new", **kwargs}
        self._all_configs(datasource_id).append(config)
        return dict(config)

    async def generate_basic_public_single_table_configs_async(self, datasource_id: str, **kwargs):
        self.created_kwargs = {"datasource_id": datasource_id, **kwargs}
        return {
            "created": 1,
            "skipped": 0,
            "failed": 0,
            "items": [
                {
                    "table": "orders",
                    "status": "created",
                    "semantic_config_id": "cfg_basic_orders",
                }
            ],
        }

    async def update_async(self, datasource_id: str, config_id: str, **kwargs):
        self.updated_kwargs = {"datasource_id": datasource_id, "config_id": config_id, **kwargs}
        for config in self._all_configs(datasource_id):
            if config.get("id") == config_id:
                config.update(kwargs)
                return dict(config)
        return None

    async def delete_async(self, datasource_id: str, config_id: str, update_by: str = "", update_by_name: str = ""):
        self.deleted_config_id = config_id
        return any(config.get("id") == config_id for config in self._all_configs(datasource_id))


class FakeDashboardService:
    def __init__(self):
        self.created_dashboard = None
        self.added_panel = None
        self.updated_dashboard = None
        self.updated_panel = None
        self.updated_layouts = None
        self.deleted_dashboard_id = None
        self.deleted_panel_id = None
        self.public_state = None
        self.dashboard = {
            "dashboard_id": "dash_a",
            "name": "经营看板",
            "description": "核心指标",
            "user_id": "user_a",
            "scope": "mine",
            "is_public": False,
            "theme": "light",
            "panels": [
                {
                    "panel_id": "panel_a",
                    "dashboard_id": "dash_a",
                    "name": "城市销售额",
                    "sql": "select city, sum(amount) amount from orders group by city",
                    "chart_type": "bar",
                    "datasource_id": "ds_a",
                    "layout_x": 0,
                    "layout_y": 0,
                    "layout_w": 6,
                    "layout_h": 4,
                }
            ],
        }

    async def list_dashboards(self, user_id: str, scope: str = "mine"):
        return [
            {
                "dashboard_id": "dash_a",
                "name": "经营看板",
                "user_id": user_id,
                "scope": scope,
                "is_public": scope == "public",
            }
        ]

    async def create_dashboard(self, **kwargs):
        self.created_dashboard = dict(kwargs)
        return {"dashboard_id": "dash_new", **kwargs}

    async def get_dashboard(self, dashboard_id: str, user_id: str, include_public: bool = False):
        if dashboard_id != self.dashboard["dashboard_id"]:
            return None
        return dict(self.dashboard)

    async def update_dashboard(self, **kwargs):
        self.updated_dashboard = dict(kwargs)
        if kwargs.get("dashboard_id") != self.dashboard["dashboard_id"]:
            return None
        if kwargs.get("user_id") and kwargs.get("user_id") != self.dashboard.get("user_id"):
            return None
        self.dashboard.update({key: value for key, value in kwargs.items() if value is not None})
        return dict(self.dashboard)

    async def delete_dashboard(self, dashboard_id: str, user_id: str, operator_name: str = ""):
        if dashboard_id != self.dashboard["dashboard_id"] or user_id != self.dashboard.get("user_id"):
            return False
        self.deleted_dashboard_id = dashboard_id
        return True

    async def set_dashboard_public(self, dashboard_id: str, user_id: str, is_public: bool, operator_name: str = ""):
        if dashboard_id != self.dashboard["dashboard_id"] or user_id != self.dashboard.get("user_id"):
            return None
        self.public_state = is_public
        self.dashboard["is_public"] = is_public
        self.dashboard["scope"] = "public" if is_public else "mine"
        return dict(self.dashboard)

    @staticmethod
    def _panel_fields(payload) -> dict:
        """把 PanelWritePayload 摊平成测试断言用的扁平字段（只保留显式提供的）。"""
        if payload is None:
            return {}
        return {key: value for key, value in vars(payload).items() if value is not None}

    async def add_panel(self, dashboard_id, payload=None, **kwargs):
        flat = {**self._panel_fields(payload), **kwargs, "dashboard_id": dashboard_id}
        self.added_panel = flat
        return {"panel_id": "panel_new", **flat}

    async def update_panel(self, panel_id, payload=None, **kwargs):
        flat = {**self._panel_fields(payload), **kwargs, "panel_id": panel_id}
        self.updated_panel = flat
        if panel_id != "panel_a":
            return None
        panel = dict(self.dashboard["panels"][0])
        panel.update({key: value for key, value in flat.items() if value is not None})
        return panel

    async def delete_panel(self, dashboard_id: str, panel_id: str, user_id: str, operator_name: str = ""):
        if dashboard_id != self.dashboard["dashboard_id"] or panel_id != "panel_a":
            return False
        self.deleted_panel_id = panel_id
        return True

    async def update_panels_layout(self, dashboard_id: str, layouts, user_id: str, operator_name: str = ""):
        if dashboard_id != self.dashboard["dashboard_id"]:
            return None
        self.updated_layouts = list(layouts)
        return len(layouts)


@pytest.fixture()
def fake_datasource_manager(monkeypatch):
    manager = FakeDatasourceManager()
    _patch_test_services(monkeypatch, manager)
    return manager


@pytest.fixture()
def fake_dashboard_service():
    return FakeDashboardService()


@pytest.fixture()
def sample_query_task():
    return {
        "task_id": "task_a",
        "task_type": "sql",
        "datasource_id": "ds_a",
        "query_type": "sql",
        "status": "pending",
        "progress_text": "任务已创建，等待执行",
        "request_payload": {
            "sql": "select * from orders limit 10",
            "datasource_id": "ds_a",
            "query_type": "sql",
            "user_id": "user_a",
        },
        "result_payload": None,
        "remote_tasks": [],
        "error_message": None,
        "started_time": None,
        "finished_time": None,
        "create_time": "2026-06-01 00:00:00",
        "update_time": "2026-06-01 00:00:00",
    }


@pytest.fixture()
def fake_user():
    return SimpleNamespace(user_id="user_a", username="测试用户")


# 模型注册表 fail-fast 后，API 测试未显式配置时提供默认清单
import json as _json  # noqa: E402


@pytest.fixture(autouse=True)
def _default_models_registry(monkeypatch, tmp_path):
    monkeypatch.delenv("CHAT_DATA_MODEL", raising=False)
    if str(os.getenv("CHAT_DATA_MODELS_FILE") or "").strip():
        yield
        return
    from apps.chat_data_app.services import llm_config

    path = tmp_path / "default_models.json"
    path.write_text(
        _json.dumps(
            [
                {
                    "id": "gpt-4o-mini",
                    "temperature": 0.2,
                    "context_window": 128000,
                    "vlm": False,
                    "thinking": {"mode": "optional", "dialect": "chat_template", "default_on": False},
                },
                {
                    "id": "stealth/ox-alpha",
                    "temperature": 0.2,
                    "context_window": 256000,
                    "vlm": True,
                    "thinking": {
                        "mode": "forced",
                        "dialect": "openrouter",
                        "efforts": ["low", "medium", "high"],
                        "default_effort": "high",
                    },
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CHAT_DATA_MODELS_FILE", str(path))
    # 服务路径冷缓存拒绝回落文件：模拟启动预热成功后的缓存落位（lifespan 预热在
    # API 测试环境会因无 DB 失败，需夹具兜底；来源锚定保证显式注册表用例不受污染）
    monkeypatch.setattr(llm_config, "_registry_cache", llm_config.load_chat_data_model_configs())
    import time as _time

    monkeypatch.setattr(llm_config, "_registry_cache_loaded_at", _time.monotonic())
    monkeypatch.setattr(llm_config, "_registry_cache_origin", str(path))
    monkeypatch.setattr(llm_config, "_registry_refresh_task", None)
    yield


@pytest.fixture(autouse=True)
def _no_db_workspace_date(monkeypatch):
    """API 契约测试不连真实业务库：工作区日期解析打桩为回退当前日期。

    与单元测试 conftest 同口径：仅覆盖 agent_run_support / 路由 / 上传服务三个导入方，
    会话归属等已有各自的 fake/monkeypatch 通道。
    """
    import apps.chat_data_app.agent_run_support as agent_run_support_module
    from apps.chat_data_app.routers import conversation_workspace as cw_routes
    from apps.chat_data_app.services.agent_run import uploaded_file_service

    async def _stub_date(conversation_id, *, user_id):
        return None

    monkeypatch.setattr(agent_run_support_module, "get_conversation_created_date", _stub_date)
    monkeypatch.setattr(cw_routes, "get_conversation_created_date", _stub_date)
    monkeypatch.setattr(uploaded_file_service, "get_conversation_created_date", _stub_date)
