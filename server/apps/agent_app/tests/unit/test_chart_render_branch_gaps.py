"""chart_render.py 覆盖率补充测试。

覆盖结果载荷形状探测、字段校验错误、数值/时间边界、日期轴回落分支，
以及不可达的防御性解析错误。绘图相关用例只在无覆盖率预导入时运行
（pytest-cov 预导入会触发第三方 numpy 重载，导致 matplotlib 失效）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FixedLocator

from apps.agent_app.agent_core.workspace import chart_render as cr


def test_load_series_rejects_empty_rows_json_and_csv():
    for name, text in (("a.json", "[]"), ("a.json", "{}"), ("a.csv", "日期,v\n")):
        with pytest.raises(cr.ChartRenderError, match="没有找到数据行"):
            cr.load_series_from_text(text, file_name=name, x_field="日期", y_fields=["v"])


def test_load_series_rejects_invalid_json():
    with pytest.raises(cr.ChartRenderError, match="不是合法 JSON"):
        cr.load_series_from_text("{bad", file_name="a.json", x_field="日期", y_fields=["v"])


def test_load_series_rejects_all_non_numeric_series():
    rows = '[{"日期": "2026-11-01", "v": "N/A"}, {"日期": "2026-11-02", "v": "无"}]'
    with pytest.raises(cr.ChartRenderError, match="没有可绘制的数值"):
        cr.load_series_from_text(rows, file_name="a.json", x_field="日期", y_fields=["v"])


def test_load_series_skips_non_numeric_series_and_keeps_others():
    rows = '[{"日期": "2026-11-01", "a": "N/A", "b": 1}, {"日期": "2026-11-02", "a": "x", "b": 2}]'
    series = cr.load_series_from_text(rows, file_name="a.json", x_field="日期", y_fields=["a", "b"])
    assert [item["name"] for item in series] == ["b"]
    assert series[0]["points"] == [("2026-11-01", 1.0), ("2026-11-02", 2.0)]


def test_load_series_ignores_non_dict_result_members():
    text = '{"results": [null, [1, 2], {"data": [{"日期": "2026-11-01", "v": 1}]}]}'
    series = cr.load_series_from_text(text, file_name="a.json", x_field="日期", y_fields=["v"])
    assert series[0]["points"] == [("2026-11-01", 1.0)]


def test_load_series_reads_results_envelope_with_columns():
    text = '{"results": [{"data": {"columns": ["日期", "v"], "data": [["2026-11-01", 1], ["2026-11-02", 2]]}}]}'
    series = cr.load_series_from_text(text, file_name="a.json", x_field="日期", y_fields=["v"])
    assert series[0]["points"] == [("2026-11-01", 1.0), ("2026-11-02", 2.0)]


def test_load_series_reads_bom_csv_with_uppercase_suffix():
    text = "\ufeff日期,v\n2026-11-01,3\n2026-11-02,4\n"
    series = cr.load_series_from_text(text, file_name="RESULT.CSV", x_field="日期", y_fields=["v"])
    assert series[0]["points"] == [("2026-11-01", 3.0), ("2026-11-02", 4.0)]


def test_column_names_accepts_strings_and_object_variants():
    columns = [{"name": "a"}, {"field": "b"}, {"key": "c"}, {"title": "d"}, {"unknown": "e"}, "f", None]
    assert cr._column_names(columns) == ["a", "b", "c", "d", "f"]
    assert cr._column_names(None) == []


def test_rows_from_payload_accepts_dict_rows_and_ignores_other_shapes():
    assert cr._rows_from_payload({"data": [{"a": 1}]}) == [{"a": 1}]
    assert cr._rows_from_payload({"data": [1, 2], "columns": []}) == []
    assert cr._rows_from_payload({"data": [], "columns": ["a"]}) == []
    assert cr._rows_from_payload("text") == []


def test_iter_row_payloads_stops_at_depth_or_none():
    assert cr._iter_row_payloads(None, depth=0) == []
    assert cr._iter_row_payloads({"data": []}, depth=3) == []
    assert cr._iter_row_payloads({"data": [{"a": 1}]}, depth=0) == [{"data": [{"a": 1}]}, [{"a": 1}]]


def test_to_float_handles_none_bool_numbers_and_text():
    assert cr._to_float(None) is None
    assert cr._to_float(True) is None
    assert cr._to_float("") is None
    assert cr._to_float("   ") is None
    assert cr._to_float(3) == 3.0
    assert cr._to_float(2.5) == 2.5
    assert cr._to_float("1,234.5") == 1234.5
    assert cr._to_float("abc") is None


def test_series_stats_without_points():
    assert cr._series_stats({"name": "空", "points": []}) == {"series": "空", "data_points": 0}


def test_render_line_charts_rejects_empty_series():
    with pytest.raises(cr.ChartRenderError, match="没有可渲染的曲线序列"):
        cr.render_line_charts([], title="空", out_prefix="chart")


def test_sort_time_points_keeps_single_point_and_rejects_mixed_timezone(monkeypatch):
    single = [("2026-11-01", 1.0)]
    assert cr._sort_time_points(single) == single

    values = iter([datetime(2026, 1, 1), datetime(2026, 1, 2, tzinfo=timezone(timedelta(hours=8)))])
    monkeypatch.setattr(cr, "_parse_x", lambda _raw: next(values))
    with pytest.raises(cr.ChartRenderError, match="时区"):
        cr._sort_time_points([("a", 1.0), ("b", 2.0)])


def test_parsed_dates_raises_for_unparseable_value(monkeypatch):
    monkeypatch.setattr(cr, "_parse_x", lambda _raw: None)
    with pytest.raises(cr.ChartRenderError, match="无法解析时间值"):
        cr._parsed_dates([("bad", 1.0)])


def test_point_shape_helpers_handle_empty_and_uniform_inputs():
    assert cr._is_same_year_month_points([]) is False
    assert cr._is_same_year_month_points([datetime(2026, 1, 1)]) is False
    assert cr._is_same_calendar_month_daily([]) is False
    assert cr._is_same_calendar_month_daily([datetime(2026, 1, 1), datetime(2026, 1, 2)]) is True


def test_x_datetimes_converts_numeric_and_skips_invalid():
    class _Line:
        def __init__(self, values):
            self._values = values

        def get_gid(self):
            return ""

        def get_xdata(self):
            return self._values

    class _Axis:
        lines = [_Line([datetime(2026, 1, 1), 19000.0, "bad"])]

    values = cr._x_datetimes(_Axis())
    assert values[0] == datetime(2026, 1, 1)
    assert len(values) == 2


def test_decorate_axis_uses_auto_locator_for_irregular_span():
    figure = Figure(figsize=cr.FIG_SIZE, dpi=cr.FIG_DPI)
    FigureCanvasAgg(figure)
    axis = figure.add_subplot(1, 1, 1)
    axis.plot([datetime(2024, 1, 1), datetime(2025, 6, 1)], [1, 2])

    cr._decorate_axis(axis, title="不规则跨度", font=None)

    assert not isinstance(axis.xaxis.get_major_locator(), FixedLocator)


def test_resolve_cjk_font_returns_none_when_no_candidate(monkeypatch):
    monkeypatch.setattr(cr.font_manager.fontManager, "ttflist", [])
    assert cr._resolve_cjk_font() is None
