import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

import asyncio


def _flat_panel_kwargs(payload, **extra):
    """把 PanelWritePayload 摊平成测试断言用的扁平字段（只保留显式提供的）。"""
    flat = {key: value for key, value in vars(payload).items() if value is not None} if payload else {}
    flat.update(extra)
    return flat


from apps.chat_data_app.services.dashboard.spec_service import (
    _build_dashboard_panel_chart_config,
    _build_panel_name_fallback,
    _chart_type_label,
    _coerce_int,
    _shorten_dashboard_panel_error,
    _truncate_text,
    build_dashboard_panel_plans,
    create_dashboard_from_spec_payload,
    execute_dashboard_panel_sql_preflight,
    filter_executable_dashboard_panel_plans,
    normalize_dashboard_card_chart_config,
    normalize_dashboard_card_layout,
    validate_dashboard_card_structure,
    validate_dashboard_spec_payload,
    validate_dashboard_spec_structure,
)
from apps.chat_data_app.services.semantic.run.semantic_query_service import (
    _normalize_filter_node,
    normalize_semantic_dsl_dimensions,
    normalize_semantic_dsl_filters,
    normalize_semantic_dsl_having,
    normalize_semantic_dsl_metrics,
    normalize_semantic_dsl_order_by,
    normalize_semantic_dsl_payload,
    remove_mixed_raw_metrics_for_aggregate_dsl,
)


def test_normalize_semantic_dsl_payload_accepts_field_op_filters():
    payload = normalize_semantic_dsl_payload(
        {
            "metrics": ["订单金额"],
            "dimensions": [{"dimension": "下单月份", "grain": "month"}],
            "filters": [{"field": "订单状态", "op": "=", "value": "已支付"}],
            "order_by": [{"dimension": "下单月份", "order": "asc"}],
        }
    )

    assert payload["dimensions"] == [{"name": "下单月份", "time_grain": "month"}]
    assert payload["filters"] == [{"dimension": "订单状态", "operator": "=", "value": "已支付"}]
    assert payload["order_by"] == [{"field": "下单月份", "direction": "ASC"}]


def test_normalize_semantic_dsl_payload_accepts_metric_objects():
    payload = normalize_semantic_dsl_payload(
        {
            "metrics": [
                {"name": "订单金额", "aggregate": "SUM"},
                {"metric": "订单数量"},
                {"field": "用户数量"},
            ],
            "dimensions": [],
        }
    )

    assert payload["metrics"] == ["订单金额", "订单数量", "用户数量"]


def test_remove_mixed_raw_metrics_for_aggregate_dsl_keeps_aggregate_metrics():
    semantic_config = {
        "metrics": [
            {"name": "订单金额", "expression": "SUM(orders.amount)"},
            {"name": "订单数量", "expression": "COUNT(orders.order_id)"},
            {"name": "用户数量", "expression": "users.user_id"},
        ]
    }

    payload, warnings = remove_mixed_raw_metrics_for_aggregate_dsl(
        {
            "metrics": ["订单金额", "订单数量", "用户数量"],
            "dimensions": ["下单月份"],
        },
        semantic_config,
    )

    assert payload["metrics"] == ["订单金额", "订单数量"]
    assert warnings


def test_validate_dashboard_spec_structure_requires_direct_sql():
    errors = validate_dashboard_spec_structure(
        {
            "dashboard_name": "SQL 看板",
            "cards": [
                {
                    "title": "缺 SQL 卡片",
                    "chart_type": "line",
                    "layout": {"x": 0, "y": 0, "w": 6, "h": 4},
                }
            ],
        }
    )

    assert errors == ["卡片「缺 SQL 卡片」缺少 sql"]


def test_validate_dashboard_spec_structure_rejects_semantic_fields():
    errors = validate_dashboard_spec_structure(
        {
            "dashboard_name": "SQL 看板",
            "semantic_config_id": "cfg_1",
            "dsl": {},
            "cards": [
                {
                    "title": "旧卡片",
                    "chart_type": "kpi",
                    "layout": {"x": 0, "y": 0, "w": 3, "h": 2},
                    "sql": "select 1",
                    "semantic_config_id": "cfg_1",
                    "dsl": {},
                }
            ],
        }
    )

    assert "看板规格不允许字段 dsl；看板卡片必须直接提供 sql" in errors
    assert "看板规格不允许字段 semantic_config_id；看板卡片必须直接提供 sql" in errors
    assert "卡片「旧卡片」不允许字段 dsl；看板卡片必须直接提供 sql" in errors
    assert "卡片「旧卡片」不允许字段 semantic_config_id；看板卡片必须直接提供 sql" in errors


def test_validate_dashboard_spec_structure_rejects_more_than_12_cards():
    cards = [
        {
            "title": f"卡片 {index + 1}",
            "chart_type": "kpi",
            "layout": {"x": index % 12, "y": index // 12, "w": 1, "h": 1},
            "sql": "select 1",
        }
        for index in range(13)
    ]

    errors = validate_dashboard_spec_structure({"dashboard_name": "超限看板", "cards": cards})

    assert "cards 最多 12 张，当前 13 张" in errors


def test_filter_executable_dashboard_panel_plans_filters_failed_sql(monkeypatch):
    async def fake_preflight(_datasource_id: str, sql: str, user_id: str = "system", username: str | None = None):
        assert username == "测试用户"
        if "bad_column" in sql:
            return False, "字段不存在"
        return True, ""

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.execute_dashboard_panel_sql_preflight",
        fake_preflight,
    )

    plans = [
        {"index": 0, "card": {"title": "可执行卡片"}, "sql": "select 1", "chart_type": "kpi"},
        {"index": 1, "card": {"title": "失败卡片"}, "sql": "select bad_column from t", "chart_type": "table"},
    ]

    executable, warnings = asyncio.run(
        filter_executable_dashboard_panel_plans(plans, datasource_id="ds_a", username="测试用户")
    )

    assert len(executable) == 2
    assert executable[0]["card"]["title"] == "可执行卡片"
    assert executable[1]["card"]["title"] == "失败卡片"
    assert executable[1]["error"] == "字段不存在"
    assert warnings == ["卡片「失败卡片」预执行失败：字段不存在"]


def test_filter_executable_dashboard_panel_plans_runs_with_bounded_concurrency(monkeypatch):
    in_flight = 0
    peak_in_flight = 0

    async def fake_preflight(*_args, **_kwargs):
        nonlocal in_flight, peak_in_flight
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        return True, ""

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.execute_dashboard_panel_sql_preflight",
        fake_preflight,
    )
    plans = [
        {"index": index, "card": {"title": f"卡片 {index + 1}"}, "sql": "select 1", "chart_type": "kpi"}
        for index in range(4)
    ]

    marked, warnings = asyncio.run(filter_executable_dashboard_panel_plans(plans, datasource_id="ds_a"))

    assert marked == plans
    assert warnings == []
    assert peak_in_flight > 1


def test_filter_executable_dashboard_panel_plans_isolates_preflight_exceptions(monkeypatch):
    async def fake_preflight(*_args, **_kwargs):
        raise RuntimeError("权限接口不可用")

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.execute_dashboard_panel_sql_preflight",
        fake_preflight,
    )
    plans = [{"index": 0, "card": {"title": "异常卡片"}, "sql": "select 1", "chart_type": "kpi"}]

    marked, warnings = asyncio.run(filter_executable_dashboard_panel_plans(plans, datasource_id="ds_a"))

    assert marked[0]["error"] == "权限接口不可用"
    assert warnings == ["卡片「异常卡片」预执行失败：权限接口不可用"]


def test_create_dashboard_from_spec_payload_skips_sql_precheck(monkeypatch):
    class FakeService:
        async def create_dashboard(self, **_kwargs):
            return {"id": "dash_1"}

        async def add_panel(self, dashboard_id, payload=None, **kwargs):
            kwargs = _flat_panel_kwargs(payload, **kwargs)
            return {
                "id": f"panel_{kwargs['name']}",
                "layout": {
                    "x": kwargs["layout_x"],
                    "y": kwargs["layout_y"],
                    "w": kwargs["layout_w"],
                    "h": kwargs["layout_h"],
                },
            }

        async def get_dashboard(self, _dashboard_id):
            return {
                "id": "dash_1",
                "panels": [{"id": "panel_订单状态分布", "layout": {"x": 9, "y": 0, "w": 3, "h": 2}}],
            }

        async def delete_dashboard(self, _dashboard_id):
            return None

    captured_validate_kwargs = {}

    async def fake_validate_dashboard_spec_payload(**kwargs):
        captured_validate_kwargs.update(kwargs)
        return {
            "valid": True,
            "valid_count": 1,
            "warnings": [],
            "panels": [
                {
                    "index": 0,
                    "title": "订单状态分布",
                    "chart_type": "pie",
                    "sql": "select status, count(*) as cnt from orders group by status",
                }
            ],
        }

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.validate_dashboard_spec_payload",
        fake_validate_dashboard_spec_payload,
    )
    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.get_dashboard_service", lambda: FakeService()
    )

    result = asyncio.run(
        create_dashboard_from_spec_payload(
            dashboard_spec={
                "dashboard_name": "订单经营分析看板",
                "cards": [
                    {
                        "title": "订单状态分布",
                        "chart_type": "pie",
                        "layout": {"x": 9, "y": 0, "w": 3, "h": 2},
                        "sql": "select status, count(*) as cnt from orders group by status",
                    }
                ],
            },
            datasource_id="ds_a",
            conversation_id="conv_1",
            user_id="u_1",
        )
    )

    assert result["dashboard"]["id"] == "dash_1"
    assert len(result["panels"]) == 1
    assert result["warnings"] == []
    assert "semantic_config_id" not in captured_validate_kwargs
    assert "execute_sql" not in captured_validate_kwargs


def test_create_dashboard_from_spec_payload_keeps_invalid_sql_cards(monkeypatch):
    class FakeService:
        def __init__(self):
            self.panels = []

        async def create_dashboard(self, **_kwargs):
            return {"id": "dash_1"}

        async def add_panel(self, dashboard_id, payload=None, **kwargs):
            kwargs = _flat_panel_kwargs(payload, **kwargs)
            panel = {
                "id": f"panel_{len(self.panels) + 1}",
                "name": kwargs["name"],
                "sql": kwargs["sql"],
                "chart_type": kwargs["chart_type"],
                "chart_config": kwargs["chart_config"],
                "layout": {
                    "x": kwargs["layout_x"],
                    "y": kwargs["layout_y"],
                    "w": kwargs["layout_w"],
                    "h": kwargs["layout_h"],
                },
            }
            self.panels.append(panel)
            return panel

        async def get_dashboard(self, _dashboard_id):
            return {"id": "dash_1", "panels": list(self.panels)}

        async def delete_dashboard(self, _dashboard_id):
            return None

    service = FakeService()

    async def fake_validate_dashboard_spec_payload(**_kwargs):
        return {
            "valid": True,
            "valid_count": 1,
            "warnings": ["卡片「失败排行」创建失败：字段不存在"],
            "panels": [
                {"index": 0, "title": "有效趋势", "chart_type": "line", "sql": "select 1", "error": ""},
                {"index": 1, "title": "失败排行", "chart_type": "horizontal_bar", "sql": "", "error": "字段不存在"},
            ],
        }

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.validate_dashboard_spec_payload",
        fake_validate_dashboard_spec_payload,
    )
    monkeypatch.setattr("apps.chat_data_app.services.dashboard.spec_service.get_dashboard_service", lambda: service)

    result = asyncio.run(
        create_dashboard_from_spec_payload(
            dashboard_spec={
                "dashboard_name": "订单经营分析看板",
                "cards": [
                    {
                        "title": "有效趋势",
                        "chart_type": "line",
                        "layout": {"x": 0, "y": 0, "w": 6, "h": 4},
                        "sql": "select month, sum(amount) from orders group by month",
                    },
                    {
                        "title": "失败排行",
                        "chart_type": "horizontal_bar",
                        "layout": {"x": 6, "y": 0, "w": 6, "h": 4},
                        "sql": "select bad_column from orders",
                    },
                ],
            },
            datasource_id="ds_a",
            conversation_id="conv_1",
            user_id="u_1",
        )
    )

    assert len(result["panels"]) == 2
    assert result["panels"][1]["name"] == "失败排行"
    assert result["panels"][1]["sql"] == ""
    assert result["panels"][1]["layout"] == {"x": 6, "y": 0, "w": 6, "h": 4}
    assert result["panels"][1]["chart_config"]["creation_status"] == "invalid_sql"
    assert result["panels"][1]["chart_config"]["creation_error"] == "字段不存在"


def test_normalize_dashboard_card_chart_config_keeps_allowed_style_options():
    config = normalize_dashboard_card_chart_config(
        {
            "purpose": "展示风险规模",
            "diagnosis": "关注风险变化",
            "chart_config": {
                "kpiIcon": "fa-bolt",
                "kpiColor": "#ffdc3d",
                "chartColor": "#00e5ff",
                "lineStyle": "smooth",
                "unsafe": "ignored",
            },
        }
    )

    assert config["kpiIcon"] == "fa-bolt"
    assert config["kpiColor"] == "#ffdc3d"
    assert config["chartColor"] == "#00e5ff"
    assert config["lineStyle"] == "smooth"
    assert "unsafe" not in config
    assert "metrics" not in config
    assert "dimensions" not in config


def test_normalize_dashboard_card_chart_config_drops_invalid_style_values():
    config = normalize_dashboard_card_chart_config(
        {
            "chart_config": {
                "kpiIcon": "fa-not-exists",
                "kpiColor": "red",
                "chartColor": "javascript:alert(1)",
                "lineStyle": "curved",
                "xField": "月份",
            },
        }
    )

    assert "kpiIcon" not in config
    assert "kpiColor" not in config
    assert "chartColor" not in config
    assert "lineStyle" not in config
    assert config["xField"] == "月份"


def test_validate_dashboard_spec_structure_requires_layout():
    errors = validate_dashboard_spec_structure(
        {
            "dashboard_name": "订单经营看板",
            "cards": [
                {
                    "title": "总订单金额",
                    "chart_type": "kpi",
                    "sql": "select sum(amount) from orders",
                }
            ],
        }
    )

    assert "卡片「总订单金额」缺少 layout 对象" in errors


def test_validate_dashboard_spec_structure_rejects_invalid_layout_range():
    errors = validate_dashboard_spec_structure(
        {
            "dashboard_name": "订单经营看板",
            "cards": [
                {
                    "title": "趋势",
                    "chart_type": "line",
                    "layout": {"x": 8, "y": 0, "w": 6, "h": 4},
                    "sql": "select month, sum(amount) from orders group by month",
                }
            ],
        }
    )

    assert "卡片「趋势」layout.x + layout.w 不能超过 12" in errors


def test_semantic_dsl_normalizers_drop_invalid_values():
    assert normalize_semantic_dsl_dimensions(
        [
            {"dimension": "", "grain": "month"},
            {"dimension": "下单时间", "grain": "day"},
            "",
            "商品分类",
        ]
    ) == [{"name": "下单时间", "time_grain": "day"}, "商品分类"]
    assert normalize_semantic_dsl_filters({"dimension": "状态"}) == []
    assert normalize_semantic_dsl_filters(
        [
            {"and": [{"field": "状态", "op": "=", "value": "paid"}, "bad"]},
            "bad",
        ]
    ) == [{"and": [{"dimension": "状态", "operator": "=", "value": "paid"}]}]
    assert normalize_semantic_dsl_having({"metric": "销售额"}) == []
    assert normalize_semantic_dsl_having(
        [
            {"field": "销售额", "op": ">", "value": 100},
            "bad",
        ]
    ) == [{"metric": "销售额", "operator": ">", "value": 100}]
    assert normalize_semantic_dsl_order_by(
        [
            {"metric": "", "order": "asc"},
            {"dimension": "月份", "order": "asc"},
            "bad",
        ]
    ) == [{"field": "月份", "direction": "ASC"}]


def test_validate_dashboard_card_structure_reports_invalid_shape():
    errors = validate_dashboard_card_structure(
        {
            "title": "坏卡片",
            "chart_type": "unknown",
            "layout": {"x": True, "y": 1.5, "w": 0, "h": 0},
        },
        0,
    )

    assert "卡片「坏卡片」chart_type 缺失或不支持" in errors
    assert "卡片「坏卡片」缺少 sql" in errors
    assert "卡片「坏卡片」layout.x 必须是数字" in errors
    assert "卡片「坏卡片」layout.y 必须是整数" in errors


def test_validate_dashboard_spec_structure_rejects_missing_name_and_non_object_card():
    errors = validate_dashboard_spec_structure({"dashboard_name": "", "cards": ["bad"]})
    assert "dashboard_name 必填" in errors
    assert "卡片1 必须是对象" in errors
    assert validate_dashboard_spec_structure({"dashboard_name": "空看板", "cards": []}) == ["cards 必须是非空数组"]


def test_validate_dashboard_spec_payload_accepts_direct_sql(monkeypatch):
    async def fake_filter(plans, **_kwargs):
        return plans, []

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.filter_executable_dashboard_panel_plans", fake_filter
    )
    result = asyncio.run(
        validate_dashboard_spec_payload(
            dashboard_spec={
                "dashboard_name": "SQL 看板",
                "cards": [
                    {
                        "title": "订单趋势",
                        "chart_type": "kpi",
                        "layout": {"x": 0, "y": 0, "w": 6, "h": 2},
                        "sql": "select count(*) as total from orders",
                    },
                    {
                        "title": "支付趋势",
                        "chart_type": "line",
                        "layout": {"x": 6, "y": 0, "w": 6, "h": 2},
                        "sql": "select month, sum(amount) from payments group by month",
                    },
                ],
            },
            datasource_id="ds_a",
            user_id="user_a",
        )
    )

    assert result["valid"] is True
    assert [panel["sql"] for panel in result["panels"]] == [
        "select count(*) as total from orders",
        "select month, sum(amount) from payments group by month",
    ]


def test_build_dashboard_panel_plans_records_success_warnings_and_errors():
    plans, warnings = build_dashboard_panel_plans(
        [
            "bad",
            {
                "title": "有效 SQL",
                "chart_type": "line",
                "sql": "select month, sum(amount) from orders group by month",
            },
            {"title": "空SQL", "chart_type": "table", "sql": "  "},
        ],
    )

    assert len(plans) == 2
    assert plans[0]["sql"].startswith("select month")
    assert plans[1]["error"] == "SQL 为空"
    assert warnings == ["卡片「空SQL」创建失败：SQL 为空"]


def test_build_dashboard_panel_plans_rejects_non_select_sql():
    plans, warnings = build_dashboard_panel_plans(
        [{"title": "写操作", "chart_type": "table", "sql": "delete from orders"}]
    )

    assert plans[0]["error"]
    assert warnings


def test_execute_dashboard_panel_sql_preflight_success_failure_and_exception(monkeypatch):
    class FakeManager:
        async def get_execution_datasources_async(self, datasource_id, member_ids):
            if datasource_id == "empty":
                return []
            return [{"source_type": "mysql", "mode": datasource_id}]

        async def get_authorized_execution_datasources_async(
            self, datasource_id, member_ids=None, user_id=None, username=None
        ):
            return await self.get_execution_datasources_async(datasource_id, member_ids)

    class FakeExecutor:
        def __init__(self, target):
            self.target = target
            self.closed = False

        async def execute(self, sql, limit, timeout, user_id, username=None, datasource_id=None):
            assert username == "测试用户"
            if self.target["mode"] == "fail":
                return {"status": "failed", "error": "表不存在"}
            if self.target["mode"] == "raise":
                raise RuntimeError("连接失败")
            return {"status": "succeeded"}

        async def close(self):
            self.closed = True

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.get_datasource_manager", lambda: FakeManager()
    )
    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.get_executor", lambda target: FakeExecutor(target)
    )

    async def _fake_timeout_600(source_type):
        return 600

    monkeypatch.setattr("apps.chat_data_app.services.dashboard.spec_service.resolve_query_timeout", _fake_timeout_600)

    assert asyncio.run(execute_dashboard_panel_sql_preflight("empty", "select 1")) == (
        False,
        "当前数据源组下没有可执行的数据源",
    )
    assert asyncio.run(execute_dashboard_panel_sql_preflight("ok", "select 1", user_id="u1", username="测试用户")) == (
        True,
        "",
    )
    assert asyncio.run(
        execute_dashboard_panel_sql_preflight("fail", "select 1", user_id="u1", username="测试用户")
    ) == (False, "表不存在")
    assert asyncio.run(
        execute_dashboard_panel_sql_preflight("raise", "select 1", user_id="u1", username="测试用户")
    ) == (False, "连接失败")


def test_validate_dashboard_spec_payload_validation_and_execute_sql(monkeypatch):
    try:
        asyncio.run(validate_dashboard_spec_payload(dashboard_spec={}, datasource_id=""))
    except ValueError as err:
        assert "缺少数据源ID" in str(err)
    else:
        raise AssertionError("missing datasource should be rejected")

    try:
        asyncio.run(
            validate_dashboard_spec_payload(dashboard_spec={"need_clarify": True, "cards": []}, datasource_id="ds_a")
        )
    except ValueError as err:
        assert "需补充确认" in str(err)
    else:
        raise AssertionError("need clarify should be rejected")

    try:
        asyncio.run(validate_dashboard_spec_payload(dashboard_spec={"cards": []}, datasource_id="ds_a"))
    except ValueError as err:
        assert "缺少卡片" in str(err)
    else:
        raise AssertionError("missing cards should be rejected")

    invalid = asyncio.run(
        validate_dashboard_spec_payload(
            dashboard_spec={"dashboard_name": "", "cards": ["bad"]},
            datasource_id="ds_a",
        )
    )
    assert invalid["valid"] is False
    assert invalid["datasource_id"] == "ds_a"
    assert invalid["panels"] == []

    async def fake_filter(plans, **_kwargs):
        return plans, ["预执行警告"]

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.filter_executable_dashboard_panel_plans", fake_filter
    )

    valid = asyncio.run(
        validate_dashboard_spec_payload(
            dashboard_spec={
                "dashboard_name": "看板",
                "cards": [
                    {
                        "title": "卡片",
                        "chart_type": "kpi",
                        "layout": {"x": 0, "y": 0, "w": 3, "h": 2},
                        "sql": "select 1",
                    }
                ],
            },
            datasource_id="ds_a",
            username="测试用户",
        )
    )
    assert valid["valid"] is True
    assert valid["datasource_id"] == "ds_a"
    assert valid["valid_count"] == 1
    assert valid["warnings"] == ["预执行警告"]
    assert valid["panels"][0]["sql"] == "select 1"


def test_dashboard_layout_and_chart_config_error_helpers():
    layout = normalize_dashboard_card_layout(
        {"layout": {"x": 11, "y": -2, "w": 6, "h": "bad"}},
        index=0,
        chart_type="kpi",
    )
    assert layout == {"x": 11, "y": 0, "w": 1, "h": 3}

    config = normalize_dashboard_card_chart_config(
        {
            "chart_config": {"seriesField": "机构", "xField": "月份", "yField": "销售额", "yField2": "订单数"},
            "metrics": ["销售额"],
            "dimensions": ["月份"],
        }
    )
    assert config["seriesField"] == "机构"
    assert config["xField"] == "月份"
    assert config["yField"] == "销售额"
    assert config["yField2"] == "订单数"


def test_create_dashboard_from_spec_payload_invalid_and_cleanup_branches(monkeypatch):
    class FakeService:
        def __init__(self, mode):
            self.mode = mode
            self.deleted = []

        async def create_dashboard(self, **_kwargs):
            return {"id": "dash_1"}

        async def add_panel(self, dashboard_id, payload=None, **kwargs):
            kwargs = _flat_panel_kwargs(payload, **kwargs)
            if self.mode == "add_fail":
                raise RuntimeError("写入失败")
            return {"id": "panel_1", "name": kwargs["name"]}

        async def get_dashboard(self, _dashboard_id):
            if self.mode == "read_empty":
                return {"id": "dash_1", "panels": []}
            return {"id": "dash_1", "panels": [{"id": "panel_1"}]}

        async def delete_dashboard(self, dashboard_id):
            self.deleted.append(dashboard_id)

    async def invalid_validation(**_kwargs):
        return {"valid": False, "warnings": ["结构错误"], "panels": []}

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.validate_dashboard_spec_payload", invalid_validation
    )
    result = asyncio.run(create_dashboard_from_spec_payload(dashboard_spec={"cards": []}, datasource_id="ds_a"))
    assert result == {"dashboard": None, "panels": [], "warnings": ["结构错误"]}

    async def valid_validation(**_kwargs):
        return {
            "valid": True,
            "warnings": [],
            "panels": [{"index": 0, "title": "卡片", "chart_type": "kpi", "sql": "select 1", "error": ""}],
        }

    service = FakeService("add_fail")
    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.validate_dashboard_spec_payload", valid_validation
    )
    monkeypatch.setattr("apps.chat_data_app.services.dashboard.spec_service.get_dashboard_service", lambda: service)
    failed = asyncio.run(
        create_dashboard_from_spec_payload(
            dashboard_spec={
                "dashboard_name": "看板",
                "cards": [
                    {
                        "title": "卡片",
                        "chart_type": "kpi",
                        "layout": {"x": 0, "y": 0, "w": 3, "h": 2},
                        "sql": "select 1",
                    }
                ],
            },
            datasource_id="ds_a",
        )
    )
    assert failed["dashboard"] is None
    assert service.deleted == ["dash_1"]
    assert any("写入失败" in item for item in failed["warnings"])

    service = FakeService("read_empty")
    monkeypatch.setattr("apps.chat_data_app.services.dashboard.spec_service.get_dashboard_service", lambda: service)
    unreadable = asyncio.run(
        create_dashboard_from_spec_payload(
            dashboard_spec={
                "dashboard_name": "看板",
                "cards": [
                    {
                        "title": "卡片",
                        "chart_type": "kpi",
                        "layout": {"x": 0, "y": 0, "w": 3, "h": 2},
                        "sql": "select 1",
                    }
                ],
            },
            datasource_id="ds_a",
        )
    )
    assert unreadable["dashboard"] is None
    assert service.deleted == ["dash_1"]
    assert "看板写入后回读失败，未确认数据已持久化" in unreadable["warnings"]


def test_dashboard_spec_small_helper_edges():
    assert _truncate_text("   ", 10) == ""
    assert _truncate_text(" abcdef ", 3) == "abc"
    assert _chart_type_label("kpi")
    assert _build_panel_name_fallback("kpi", max_length=8)
    assert _coerce_int("bad", 7) == 7
    assert _coerce_int("3", 7) == 3
    assert _normalize_filter_node("raw") == "raw"
    assert _normalize_filter_node({"and": [{"field": "城市", "op": "=", "value": "上海"}, "skip"]}) == {
        "and": [{"dimension": "城市", "operator": "=", "value": "上海"}]
    }
    assert _normalize_filter_node({"or": [{"field": "城市", "op": "=", "value": "北京"}]}) == {
        "or": [{"dimension": "城市", "operator": "=", "value": "北京"}]
    }
    assert _shorten_dashboard_panel_error("") == ""
    long_error = _shorten_dashboard_panel_error(" line1\n" + "x" * 300, max_length=20)
    assert "\n" not in long_error
    assert long_error.endswith("...")
    assert _build_dashboard_panel_chart_config({"chart_config": {}}, "")["purpose"] == ""
    invalid_config = _build_dashboard_panel_chart_config({"chart_config": {}}, "字段不存在\n请检查")
    assert invalid_config["creation_status"] == "invalid_sql"
    assert invalid_config["creation_error"] == "字段不存在 请检查"


def test_semantic_dsl_normalizers_cover_empty_and_tree_branches():
    assert normalize_semantic_dsl_dimensions([{}, {"name": "下单时间", "grain": "month"}, " 城市 ", ""]) == [
        {"name": "下单时间", "time_grain": "month"},
        "城市",
    ]
    assert normalize_semantic_dsl_metrics([{}, {"field": "销售额"}, " 订单数 ", ""]) == ["销售额", "订单数"]
    assert normalize_semantic_dsl_filters({"bad": True}) == []
    assert normalize_semantic_dsl_filters(
        [
            {"and": [{"field": "城市", "op": "=", "value": "上海"}, "skip"]},
            "skip",
        ]
    ) == [{"and": [{"dimension": "城市", "operator": "=", "value": "上海"}]}]
    assert normalize_semantic_dsl_having({"bad": True}) == []
    assert normalize_semantic_dsl_having(
        [
            "skip",
            {"field": "销售额", "op": ">", "value": 10},
            {"metric": "订单数", "operator": ">", "value": 1},
        ]
    ) == [
        {"metric": "销售额", "operator": ">", "value": 10},
        {"metric": "订单数", "operator": ">", "value": 1},
    ]
    assert normalize_semantic_dsl_order_by({"bad": True}) == []
    assert normalize_semantic_dsl_order_by(
        [
            "skip",
            {"field": "", "direction": "asc"},
            {"metric": "销售额", "order": "asc"},
            {"dimension": "城市"},
        ]
    ) == [
        {"field": "销售额", "direction": "ASC"},
        {"field": "城市", "direction": "DESC"},
    ]


def test_dashboard_spec_structure_invalid_layout_branches():
    errors = validate_dashboard_card_structure(
        {
            "title": "坏布局",
            "chart_type": "not-supported",
            "sql": "select 1",
            "layout": {"x": True, "y": 1.2, "w": 13, "h": 0},
        },
        0,
    )

    assert any("chart_type" in item for item in errors)
    assert any("layout.x 必须是数字" in item for item in errors)
    assert any("layout.y 必须是整数" in item for item in errors)
    range_errors = validate_dashboard_card_structure(
        {
            "title": "范围越界",
            "chart_type": "kpi",
            "sql": "select 1",
            "layout": {"x": 0, "y": 0, "w": 13, "h": 0},
        },
        1,
    )
    assert any("layout.w 必须在 1-12" in item for item in range_errors)
    assert any("layout.h 必须大于等于 1" in item for item in range_errors)

    missing_layout = validate_dashboard_card_structure({"title": "无布局", "chart_type": "kpi", "sql": "select 1"}, 1)
    assert missing_layout == ["卡片「无布局」缺少 layout 对象"]

    overflow = validate_dashboard_card_structure(
        {"title": "越界", "chart_type": "kpi", "sql": "select 1", "layout": {"x": 10, "y": -1, "w": 3, "h": 1}},
        2,
    )
    assert any("layout.y 必须大于等于 0" in item for item in overflow)
    assert any("layout.x + layout.w 不能超过 12" in item for item in overflow)

    spec_errors = validate_dashboard_spec_structure(
        {
            "dashboard_name": "",
            "cards": [{"title": "无 DSL", "chart_type": "kpi", "layout": {"x": 0, "y": 0, "w": 3, "h": 2}}],
        }
    )
    assert "dashboard_name 必填" in spec_errors
    assert any("缺少 sql" in item for item in spec_errors)

    x_range_errors = validate_dashboard_card_structure(
        {"title": "X越界", "chart_type": "kpi", "sql": "select 1", "layout": {"x": 12, "y": 0, "w": 1, "h": 1}},
        3,
    )
    assert any("layout.x 必须在 0-11" in item for item in x_range_errors)


def test_build_dashboard_panel_plans_skips_non_dict_and_records_empty_sql():
    plans, warnings = build_dashboard_panel_plans(
        [
            "skip",
            {"title": "空 SQL", "chart_type": "kpi", "sql": "   "},
        ],
    )

    assert len(plans) == 1
    assert plans[0]["error"] == "SQL 为空"
    assert warnings == ["卡片「空 SQL」创建失败：SQL 为空"]


def test_filter_executable_dashboard_panel_plans_keeps_existing_errors(monkeypatch):
    calls = []

    async def fake_preflight(*_args, **_kwargs):
        calls.append(True)
        return True, ""

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.execute_dashboard_panel_sql_preflight",
        fake_preflight,
    )

    plans = [{"index": 0, "card": {"title": "已失败"}, "sql": "", "chart_type": "kpi", "error": "SQL 为空"}]
    marked, warnings = asyncio.run(filter_executable_dashboard_panel_plans(plans, datasource_id="ds_a"))

    assert marked == plans
    assert warnings == []
    assert calls == []


def test_create_dashboard_from_spec_payload_skips_non_dict_cards(monkeypatch):
    class FakeService:
        def __init__(self):
            self.added = []

        async def create_dashboard(self, **_kwargs):
            return {"id": "dash_1"}

        async def add_panel(self, dashboard_id, payload=None, **kwargs):
            kwargs = _flat_panel_kwargs(payload, **kwargs)
            self.added.append(kwargs)
            return {"id": "panel_1", "name": kwargs["name"]}

        async def get_dashboard(self, _dashboard_id):
            return {"id": "dash_1", "panels": [{"id": "panel_1"}]}

        async def delete_dashboard(self, _dashboard_id):
            return None

    async def fake_validate(**_kwargs):
        return {
            "valid": True,
            "warnings": [],
            "panels": [{"index": 1, "title": "有效卡片", "chart_type": "kpi", "sql": "select 1", "error": ""}],
        }

    service = FakeService()
    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.validate_dashboard_spec_payload", fake_validate
    )
    monkeypatch.setattr("apps.chat_data_app.services.dashboard.spec_service.get_dashboard_service", lambda: service)

    result = asyncio.run(
        create_dashboard_from_spec_payload(
            dashboard_spec={
                "dashboard_name": "",
                "analysis_target": "  " + "x" * 300,
                "cards": ["skip", {"title": "", "chart_type": "kpi", "layout": {}, "sql": "select 1"}],
            },
            datasource_id="ds_a",
            username="测试用户",
        )
    )

    assert result["dashboard"]["id"] == "dash_1"
    assert len(service.added) == 1
    assert service.added[0]["name"]
    assert service.added[0]["operator_name"] == "测试用户"


def test_dashboard_spec_normalize_remaining_edges():
    assert normalize_semantic_dsl_dimensions([{"name": "城市"}, {"dimension": ""}, "  省份  "]) == [
        {"name": "城市"},
        "省份",
    ]
    assert _normalize_filter_node({"dimension": "城市", "operator": "=", "value": "杭州"}) == {
        "dimension": "城市",
        "operator": "=",
        "value": "杭州",
    }
    assert _normalize_filter_node({"field": "", "op": "", "value": 1}) == {"value": 1}


def test_execute_dashboard_panel_sql_preflight_without_username(monkeypatch):
    calls = {}

    class FakeExecutor:
        async def execute(self, **kwargs):
            calls["execute"] = kwargs
            return {"success": True}

        async def close(self):
            calls["closed"] = True

    class FakeManager:
        async def get_execution_datasources_async(self, datasource_id, member_ids):
            return [{"source_type": "mysql", "source_config": {"host": "h"}}]

        async def get_authorized_execution_datasources_async(
            self, datasource_id, member_ids=None, user_id=None, username=None
        ):
            return await self.get_execution_datasources_async(datasource_id, member_ids)

    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.get_datasource_manager", lambda: FakeManager()
    )
    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.get_executor", lambda _target: FakeExecutor()
    )

    async def _fake_timeout_60(_source_type):
        return 60

    monkeypatch.setattr("apps.chat_data_app.services.dashboard.spec_service.resolve_query_timeout", _fake_timeout_60)

    ok, error = asyncio.run(execute_dashboard_panel_sql_preflight("ds_a", "select 1", user_id="u1", username="用户1"))

    assert (ok, error) == (True, "")
    assert "username" not in calls["execute"]
    assert calls["closed"] is True


def test_create_dashboard_from_spec_payload_skips_empty_panel_and_deletes(monkeypatch):
    class FakeService:
        def __init__(self):
            self.deleted = []

        async def create_dashboard(self, **_kwargs):
            return {"id": "dash_empty"}

        async def add_panel(self, **_kwargs):
            return None

        async def get_dashboard(self, _dashboard_id):
            raise AssertionError("should delete before readback when no panels")

        async def delete_dashboard(self, dashboard_id):
            self.deleted.append(dashboard_id)

    async def fake_validate(**_kwargs):
        return {
            "valid": True,
            "warnings": [],
            "panels": [{"index": 0, "title": "空面板", "chart_type": "kpi", "sql": "select 1", "error": ""}],
        }

    service = FakeService()
    monkeypatch.setattr(
        "apps.chat_data_app.services.dashboard.spec_service.validate_dashboard_spec_payload", fake_validate
    )
    monkeypatch.setattr("apps.chat_data_app.services.dashboard.spec_service.get_dashboard_service", lambda: service)

    result = asyncio.run(
        create_dashboard_from_spec_payload(
            dashboard_spec={
                "dashboard_name": "空面板看板",
                "cards": [{"title": "空面板", "chart_type": "kpi", "layout": {}}],
            },
            datasource_id="ds_a",
        )
    )

    assert result == {"dashboard": None, "panels": [], "warnings": []}
    assert service.deleted == ["dash_empty"]
