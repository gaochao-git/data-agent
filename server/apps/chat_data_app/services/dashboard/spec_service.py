"""AI 看板规格校验与 SQL 写入服务。"""

from __future__ import annotations

import asyncio
import inspect
from datetime import datetime
from typing import Any

from utils.chart_types import get_chart_type_label, is_supported_chart_type_input, normalize_chart_type
from utils.logger import get_logger
from utils.query_result import query_result_succeeded

from ..datasource.manager import get_datasource_manager
from ..sql_run.executor import get_executor, resolve_query_timeout, validate_sql
from .service import PanelWritePayload, get_dashboard_service

logger = get_logger(__name__)

DASHBOARD_MAX_CARDS = 12
DASHBOARD_PREFLIGHT_CONCURRENCY = 4
DASHBOARD_ALLOWED_KPI_ICONS = {
    "fa-users",
    "fa-user",
    "fa-yen-sign",
    "fa-dollar-sign",
    "fa-coins",
    "fa-chart-line",
    "fa-percent",
    "fa-file-invoice",
    "fa-shopping-cart",
    "fa-heart",
    "fa-eye",
    "fa-clock",
    "fa-database",
    "fa-server",
    "fa-bolt",
}
DASHBOARD_ALLOWED_STYLE_COLORS = {
    "#00e5ff",
    "#7c4dff",
    "#00dc75",
    "#ffdc3d",
    "#ff3d00",
    "#1677ff",
    "#36cfc9",
    "#52c41a",
    "#faad14",
    "#f5222d",
    "#722ed1",
    "#eb2f96",
    "#8c8c8c",
}
DASHBOARD_ALLOWED_LINE_STYLES = {"smooth", "straight", "smooth-no-fill", "straight-no-fill"}
DASHBOARD_FORBIDDEN_FIELDS = {
    "semantic_config_id",
    "semantic_config_ids",
    "dsl",
    "datasource_id",
    "member_datasource_ids",
}


def _truncate_text(value: str, max_length: int) -> str:
    """裁剪文本长度并去除首尾空白。"""
    text = (value or "").strip()
    if not text:
        return ""
    return text[:max_length].strip()


def normalize_dashboard_spec_chart_type(chart_type: Any) -> str:
    """规整 AI 看板卡片图表类型。"""
    return normalize_chart_type(chart_type)


def _forbidden_field_errors(payload: dict[str, Any], label: str) -> list[str]:
    """拒绝看板规格中的语义模型和查询执行字段。"""
    return [
        f"{label}不允许字段 {field}；看板卡片必须直接提供 sql"
        for field in sorted(DASHBOARD_FORBIDDEN_FIELDS)
        if field in payload
    ]


def validate_dashboard_card_structure(card: dict[str, Any], index: int) -> list[str]:
    """严格校验 SQL 看板卡片结构，避免模型漏掉布局、图表类型或 SQL。"""
    errors: list[str] = []
    title = card.get("title") or f"卡片{index + 1}"
    errors.extend(_forbidden_field_errors(card, f"卡片「{title}」"))
    if not is_supported_chart_type_input(card.get("chart_type")):
        errors.append(f"卡片「{title}」chart_type 缺失或不支持")
    if not str(card.get("sql") or "").strip():
        errors.append(f"卡片「{title}」缺少 sql")
    layout = card.get("layout")
    if not isinstance(layout, dict):
        errors.append(f"卡片「{title}」缺少 layout 对象")
        return errors
    errors.extend(_validate_card_layout(title, layout))
    return errors


def _validate_card_layout(title: str, layout: dict[str, Any]) -> list[str]:
    """校验卡片 layout 数值合法性；字段缺失或不合法时不做范围检查。"""
    errors: list[str] = []
    values: dict[str, int] = {}
    for key in ("x", "y", "w", "h"):
        value = layout.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(f"卡片「{title}」layout.{key} 必须是数字")
            continue
        if int(value) != value:
            errors.append(f"卡片「{title}」layout.{key} 必须是整数")
            continue
        values[key] = int(value)
    if len(values) != 4:
        return errors
    if values["x"] < 0 or values["x"] > 11:
        errors.append(f"卡片「{title}」layout.x 必须在 0-11 之间")
    if values["y"] < 0:
        errors.append(f"卡片「{title}」layout.y 必须大于等于 0")
    if values["w"] < 1 or values["w"] > 12:
        errors.append(f"卡片「{title}」layout.w 必须在 1-12 之间")
    if values["h"] < 1:
        errors.append(f"卡片「{title}」layout.h 必须大于等于 1")
    if values["x"] + values["w"] > 12:
        errors.append(f"卡片「{title}」layout.x + layout.w 不能超过 12")
    return errors


def _validate_spec_cards(cards: list[Any]) -> list[str]:
    """逐卡校验 SQL 看板结构。"""
    errors: list[str] = []
    for index, card in enumerate(cards[:DASHBOARD_MAX_CARDS]):
        if not isinstance(card, dict):
            errors.append(f"卡片{index + 1} 必须是对象")
            continue
        errors.extend(validate_dashboard_card_structure(card, index))
    return errors


def validate_dashboard_spec_structure(dashboard_spec: dict[str, Any]) -> list[str]:
    """严格校验 SQL 看板规格结构。"""
    errors: list[str] = []
    spec = dashboard_spec or {}
    errors.extend(_forbidden_field_errors(spec, "看板规格"))
    if not str(spec.get("dashboard_name") or "").strip():
        errors.append("dashboard_name 必填")
    raw_cards = spec.get("cards")
    cards = raw_cards if isinstance(raw_cards, list) else []
    if not cards:
        errors.append("cards 必须是非空数组")
        return errors
    if len(cards) > DASHBOARD_MAX_CARDS:
        errors.append(f"cards 最多 {DASHBOARD_MAX_CARDS} 张，当前 {len(cards)} 张")
    errors.extend(_validate_spec_cards(cards))
    return errors


def _failed_panel_plan(card: dict[str, Any], index: int, error: str) -> dict[str, Any]:
    return {
        "index": index,
        "card": card,
        "sql": str(card.get("sql") or "").strip(),
        "chart_type": normalize_dashboard_spec_chart_type(card.get("chart_type")),
        "error": error,
    }


def build_dashboard_panel_plans(cards: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """提取并校验每张看板卡片直接提供的 SQL。"""
    panel_plans: list[dict[str, Any]] = []
    warnings: list[str] = []
    for index, card in enumerate(cards[:DASHBOARD_MAX_CARDS]):
        if not isinstance(card, dict):
            continue
        try:
            sql = str(card.get("sql") or "").strip()
            if not sql:
                raise ValueError("SQL 为空")
            valid, error = validate_sql(sql)
            if not valid:
                raise ValueError(error or "SQL 校验失败")
            panel_plans.append(
                {
                    "index": index,
                    "card": card,
                    "sql": sql,
                    "chart_type": normalize_dashboard_spec_chart_type(card.get("chart_type")),
                    "error": "",
                }
            )
        except Exception as err:
            error = str(err) or "SQL 生成失败"
            warnings.append(f"卡片「{card.get('title') or index + 1}」创建失败：{error}")
            panel_plans.append(_failed_panel_plan(card, index, error))
    return panel_plans, warnings


async def execute_dashboard_panel_sql_preflight(
    datasource_id: str, sql: str, user_id: str = "system", username: str | None = None
) -> tuple[bool, str]:
    """写入看板前实际执行 SQL，避免不可执行面板进入看板。"""
    ds_manager = get_datasource_manager()
    execution_targets = await ds_manager.get_authorized_execution_datasources_async(
        datasource_id,
        None,
        user_id=user_id,
        username=username,
    )
    if not execution_targets:
        return False, "当前数据源组下没有可执行的数据源"
    execution_target = execution_targets[0]
    executor = get_executor(execution_target)
    try:
        valid, validation_error = validate_sql(sql, source_type=str(execution_target.get("source_type") or ""))
        if not valid:
            return False, validation_error or "SQL 校验失败"
        timeout = min(await resolve_query_timeout(execution_target.get("source_type")), 30)
        if "username" in inspect.signature(executor.execute).parameters:
            result = await executor.execute(
                sql=sql,
                limit=1,
                timeout=timeout,
                user_id=user_id,
                datasource_id=datasource_id,
                username=username,
            )
        else:
            result = await executor.execute(
                sql=sql,
                limit=1,
                timeout=timeout,
                user_id=user_id,
                datasource_id=datasource_id,
            )
        if query_result_succeeded(result):
            return True, ""
        return False, str(result.get("error") or "SQL 预执行失败")
    except Exception as err:
        logger.error(
            "看板面板 SQL 预执行异常: datasource_id=%s sql=%s error=%s", datasource_id, sql, err, exc_info=True
        )
        return False, str(err) or "SQL 预执行异常"
    finally:
        await executor.close()


async def filter_executable_dashboard_panel_plans(
    panel_plans: list[dict[str, Any]],
    *,
    datasource_id: str,
    user_id: str = "system",
    username: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """标记写入前无法执行的面板 SQL，保留原卡片用于看板占位展示。"""
    semaphore = asyncio.Semaphore(DASHBOARD_PREFLIGHT_CONCURRENCY)
    results = await asyncio.gather(
        *(
            _mark_dashboard_panel_plan(
                plan,
                datasource_id=datasource_id,
                user_id=user_id,
                username=username,
                semaphore=semaphore,
            )
            for plan in panel_plans
        )
    )
    return [plan for plan, _warning in results], [warning for _plan, warning in results if warning]


async def _mark_dashboard_panel_plan(
    plan: dict[str, Any],
    *,
    datasource_id: str,
    user_id: str,
    username: str | None,
    semaphore: asyncio.Semaphore,
) -> tuple[dict[str, Any], str]:
    """并发预执行单张卡片，并保持原计划顺序返回。"""
    raw_card = plan.get("card")
    card = raw_card if isinstance(raw_card, dict) else {}
    if plan.get("error"):
        return plan, ""
    try:
        async with semaphore:
            ok, error = await execute_dashboard_panel_sql_preflight(
                datasource_id, str(plan.get("sql") or ""), user_id=user_id, username=username
            )
    except Exception as err:
        logger.error("看板面板预执行标记异常: datasource_id=%s error=%s", datasource_id, err, exc_info=True)
        ok, error = False, str(err) or "SQL 预执行异常"
    if ok:
        return plan, ""
    label = card.get("title") or int(plan.get("index") or 0) + 1
    marked = dict(plan)
    marked["error"] = error or "SQL 预执行失败"
    return marked, f"卡片「{label}」预执行失败：{marked['error']}"


def _summarize_dashboard_validation(
    panel_plans: list[dict[str, Any]], warnings: list[str], datasource_id: str
) -> dict[str, Any]:
    return {
        "datasource_id": datasource_id,
        "valid": any(not plan.get("error") for plan in panel_plans),
        "valid_count": len([plan for plan in panel_plans if not plan.get("error")]),
        "warnings": warnings,
        "panels": [
            {
                "index": int(plan["index"]),
                "title": str(plan["card"].get("title") or f"分析卡片{int(plan['index']) + 1}"),
                "chart_type": plan["chart_type"],
                "sql": plan["sql"],
                "error": plan.get("error") or "",
            }
            for plan in panel_plans
        ],
    }


async def validate_dashboard_spec_payload(
    *,
    dashboard_spec: dict[str, Any],
    datasource_id: str,
    user_id: str = "system",
    username: str | None = None,
) -> dict[str, Any]:
    """校验看板规格并返回每张有效卡片的 SQL。"""
    datasource_id = str(datasource_id or "").strip()
    if not datasource_id:
        raise ValueError("缺少数据源ID，无法校验看板")
    spec = dashboard_spec or {}
    if spec.get("need_clarify"):
        raise ValueError("当前方案仍需补充确认，暂不能写入看板")
    raw_cards = spec.get("cards")
    cards = raw_cards if isinstance(raw_cards, list) else []
    if not cards:
        raise ValueError("看板规格缺少卡片，无法创建看板")
    structure_errors = validate_dashboard_spec_structure(spec)
    if structure_errors:
        return {
            "datasource_id": datasource_id,
            "valid": False,
            "valid_count": 0,
            "warnings": structure_errors,
            "panels": [],
        }
    panel_plans, warnings = build_dashboard_panel_plans(cards)
    if panel_plans:
        panel_plans, execution_warnings = await filter_executable_dashboard_panel_plans(
            panel_plans,
            datasource_id=datasource_id,
            user_id=user_id,
            username=username,
        )
        warnings.extend(execution_warnings)
    return _summarize_dashboard_validation(panel_plans, warnings, datasource_id)


def _chart_type_label(chart_type: str) -> str:
    """将图表类型转换为中文标签。"""
    return get_chart_type_label(chart_type)


def _build_panel_name_fallback(chart_type: str, max_length: int = 24) -> str:
    """构建兜底面板标题。"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fallback = f"{_chart_type_label(chart_type)}_{timestamp}"
    return _truncate_text(fallback, max_length)


def _coerce_int(value: Any, default: int) -> int:
    """把模型输出的布局数字规整为整数。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clamp_int(value: int, min_value: int, max_value: int) -> int:
    """限制整数范围，避免非法布局写入看板。"""
    return max(min_value, min(max_value, value))


def normalize_dashboard_card_layout(card: dict[str, Any], index: int, chart_type: str) -> dict[str, int]:
    """规整 AI 看板规格中的卡片布局，未指定时保持原有两列默认布局。"""
    layout_raw = card.get("layout")
    layout: dict[str, Any] = layout_raw if isinstance(layout_raw, dict) else {}
    default_h = 3 if chart_type == "kpi" else 4
    x = _coerce_int(layout.get("x", card.get("layout_x", (index % 2) * 6)), (index % 2) * 6)
    y = _coerce_int(layout.get("y", card.get("layout_y", (index // 2) * 4)), (index // 2) * 4)
    w = _coerce_int(layout.get("w", card.get("layout_w", 6)), 6)
    h = _coerce_int(layout.get("h", card.get("layout_h", default_h)), default_h)
    w = _clamp_int(w, 1, 12)
    x = _clamp_int(x, 0, 11)
    if x + w > 12:
        w = 12 - x
    return {
        "x": x,
        "y": max(0, y),
        "w": w,
        "h": _clamp_int(h, 1, 12),
    }


def _normalize_dashboard_style_color(value: Any) -> str | None:
    """校验模型输出的看板样式颜色。"""
    color = str(value or "").strip()
    return color if color.lower() in DASHBOARD_ALLOWED_STYLE_COLORS else None


def normalize_dashboard_card_chart_config(card: dict[str, Any]) -> dict[str, Any]:
    """提取模型可选择的前端图表样式配置。"""
    chart_config_raw = card.get("chart_config")
    chart_config: dict[str, Any] = chart_config_raw if isinstance(chart_config_raw, dict) else {}
    result: dict[str, Any] = {
        "purpose": card.get("purpose") or "",
        "diagnosis": card.get("diagnosis") or "",
    }
    kpi_icon = str(chart_config.get("kpiIcon") or "").strip()
    if kpi_icon in DASHBOARD_ALLOWED_KPI_ICONS:
        result["kpiIcon"] = kpi_icon
    kpi_color = _normalize_dashboard_style_color(chart_config.get("kpiColor"))
    if kpi_color:
        result["kpiColor"] = kpi_color
    chart_color = _normalize_dashboard_style_color(chart_config.get("chartColor"))
    if chart_color:
        result["chartColor"] = chart_color
    line_style = str(chart_config.get("lineStyle") or "").strip()
    if line_style in DASHBOARD_ALLOWED_LINE_STYLES:
        result["lineStyle"] = line_style
    for key in ("xField", "yField", "yField2", "seriesField"):
        value = chart_config.get(key)
        if isinstance(value, str) and value.strip():
            result[key] = value.strip()
    return result


def _shorten_dashboard_panel_error(error: Any, max_length: int = 180) -> str:
    """压缩看板面板错误，避免大段堆栈进入卡片展示。"""
    text = " ".join(str(error or "").replace("\\n", " ").split())
    if not text:
        return ""
    return text[:max_length].rstrip() + ("..." if len(text) > max_length else "")


def _build_dashboard_panel_chart_config(card: dict[str, Any], error: str = "") -> dict[str, Any]:
    """构造面板图表配置，并记录无效卡片的短错误。"""
    config = normalize_dashboard_card_chart_config(card)
    short_error = _shorten_dashboard_panel_error(error)
    if short_error:
        config["creation_error"] = short_error
        config["creation_status"] = "invalid_sql"
    return config


async def _add_panel_from_card(
    service: Any,
    dashboard: dict[str, Any],
    card: dict[str, Any],
    plan: dict[str, Any] | None,
    *,
    chart_type: str,
    layout: dict[str, Any],
    panel_error: str,
    conversation_id: str | None,
    datasource_id: str,
    user_id: str,
    username: str | None,
) -> dict[str, Any] | None:
    return await service.add_panel(
        dashboard_id=dashboard["id"],
        payload=PanelWritePayload(
            name=_truncate_text(str(card.get("title") or "分析卡片"), 24) or _build_panel_name_fallback(chart_type, 24),
            sql=str((plan or {}).get("sql") or ""),
            chart_type=chart_type,
            chart_config=_build_dashboard_panel_chart_config(card, panel_error),
            layout_x=layout["x"],
            layout_y=layout["y"],
            layout_w=layout["w"],
            layout_h=layout["h"],
            source_thread_id=conversation_id,
            datasource_id=datasource_id,
        ),
        user_id=str(user_id or "system"),
        operator_name=str(username or ""),
    )


async def _create_dashboard_panels(
    service: Any,
    dashboard: dict[str, Any],
    spec: dict[str, Any],
    validation: dict[str, Any],
    *,
    conversation_id: str | None,
    datasource_id: str,
    user_id: str,
    username: str | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """按校验结果逐卡片创建面板；单卡失败记入 warnings 不中断。"""
    warnings = list(validation["warnings"])
    panels: list[dict[str, Any]] = []
    valid_sql_by_index = {int(item["index"]): item for item in validation["panels"]}
    raw_cards = spec.get("cards")
    cards = raw_cards if isinstance(raw_cards, list) else []
    for index, card in enumerate(cards[:DASHBOARD_MAX_CARDS]):
        plan = valid_sql_by_index.get(index)
        if not isinstance(card, dict):
            continue
        chart_type = str((plan or {}).get("chart_type") or normalize_dashboard_spec_chart_type(card.get("chart_type")))
        layout = normalize_dashboard_card_layout(card, index, chart_type)
        panel_error = str((plan or {}).get("error") or "")
        try:
            panel = await _add_panel_from_card(
                service,
                dashboard,
                card,
                plan,
                chart_type=chart_type,
                layout=layout,
                panel_error=panel_error,
                conversation_id=conversation_id,
                datasource_id=datasource_id,
                user_id=user_id,
                username=username,
            )
            if panel:
                panels.append(panel)
        except Exception as err:
            warnings.append(f"卡片「{card.get('title') or index + 1}」创建失败：{err}")
    return panels, warnings


async def _verify_dashboard_persisted(
    service: Any,
    dashboard: dict[str, Any],
    warnings: list[str],
) -> dict[str, Any] | None:
    """回读看板确认持久化；失败时删除并返回 None。"""
    persisted_dashboard = await service.get_dashboard(dashboard["id"])
    persisted_panels = (persisted_dashboard or {}).get("panels") or []
    if not persisted_dashboard or not persisted_panels:
        warnings.append("看板写入后回读失败，未确认数据已持久化")
        await service.delete_dashboard(dashboard["id"])
        return None
    persisted_dashboard["panels"] = persisted_panels
    return persisted_dashboard


async def create_dashboard_from_spec_payload(
    *,
    dashboard_spec: dict[str, Any],
    datasource_id: str,
    conversation_id: str | None = None,
    user_id: str = "system",
    username: str | None = None,
) -> dict[str, Any]:
    """根据 AI 看板规格创建大屏和面板。"""
    spec = dict(dashboard_spec or {})
    validation = await validate_dashboard_spec_payload(
        dashboard_spec=spec,
        datasource_id=datasource_id,
        user_id=user_id,
        username=username,
    )
    if not validation["valid"]:
        return {"dashboard": None, "panels": [], "warnings": validation["warnings"]}

    service = get_dashboard_service()
    dashboard_name = _truncate_text(str(spec.get("dashboard_name") or "分析看板"), 64) or "分析看板"
    dashboard_desc = _truncate_text(str(spec.get("analysis_target") or spec.get("topic") or "AI 生成分析看板"), 255)
    dashboard = await service.create_dashboard(
        name=dashboard_name,
        user_id=str(user_id or "system"),
        description=dashboard_desc,
        datasource_id=datasource_id,
        theme="light",
        operator_name=str(username or ""),
    )

    panels, warnings = await _create_dashboard_panels(
        service,
        dashboard,
        spec,
        validation,
        conversation_id=conversation_id,
        datasource_id=datasource_id,
        user_id=user_id,
        username=username,
    )

    if not panels:
        await service.delete_dashboard(dashboard["id"])
        return {"dashboard": None, "panels": [], "warnings": warnings}

    persisted_dashboard = await _verify_dashboard_persisted(service, dashboard, warnings)
    if persisted_dashboard is None:
        return {"dashboard": None, "panels": [], "warnings": warnings}

    return {
        "dashboard": persisted_dashboard,
        "panels": persisted_dashboard["panels"],
        "warnings": warnings,
    }
