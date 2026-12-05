"""无人值守标记的 completion options 解析与构造护栏。

定时轮派发在 runtime_context 直打标记（不走本解析）；批量等内部调用方经
options 显式携带 ``disable_user_interaction``，由
``parse_completion_run_options`` 解析后写入 runtime_context，工具装配据此
剔除 ask_user_question。任何一环丢失标记 = 无人值守提问悬挂回归。
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")

from apps.agent_app.run.completion_options import parse_completion_run_options  # noqa: E402


def test_parse_defaults_to_attended_without_flag():
    """chat 入口不传标记：恒 False，工具面保持完整。"""
    assert parse_completion_run_options({}).disable_user_interaction is False
    assert parse_completion_run_options(None).disable_user_interaction is False


def test_parse_unattended_flag_passthrough():
    options = parse_completion_run_options({"datasource_id": "ds_a", "disable_user_interaction": True})
    assert options.disable_user_interaction is True
