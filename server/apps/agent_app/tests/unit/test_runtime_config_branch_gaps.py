"""runtime_config.py 覆盖率补充测试。

覆盖环境变量读取的默认值回退、非法值告警、边界收敛，以及模块导入期
非法 workspace backend 的回退分支。
"""

from __future__ import annotations

import importlib

import pytest

from apps.agent_app.agent_core import runtime_config as rc


def test_read_positive_int_env_falls_back_and_accepts_valid(monkeypatch):
    monkeypatch.delenv("TEST_POSITIVE_INT", raising=False)
    assert rc.read_positive_int_env("TEST_POSITIVE_INT", 11) == 11

    monkeypatch.setenv("TEST_POSITIVE_INT", "   ")
    assert rc.read_positive_int_env("TEST_POSITIVE_INT", 11) == 11

    for raw in ("abc", "0", "-3"):
        monkeypatch.setenv("TEST_POSITIVE_INT", raw)
        assert rc.read_positive_int_env("TEST_POSITIVE_INT", 11) == 11

    monkeypatch.setenv("TEST_POSITIVE_INT", " 7 ")
    assert rc.read_positive_int_env("TEST_POSITIVE_INT", 11) == 7


def test_read_optional_positive_int_env_returns_none_for_invalid(monkeypatch):
    monkeypatch.delenv("TEST_OPTIONAL_INT", raising=False)
    assert rc.read_optional_positive_int_env("TEST_OPTIONAL_INT") is None

    monkeypatch.setenv("TEST_OPTIONAL_INT", "  ")
    assert rc.read_optional_positive_int_env("TEST_OPTIONAL_INT") is None

    for raw in ("abc", "0", "-1"):
        monkeypatch.setenv("TEST_OPTIONAL_INT", raw)
        assert rc.read_optional_positive_int_env("TEST_OPTIONAL_INT") is None

    monkeypatch.setenv("TEST_OPTIONAL_INT", " 9 ")
    assert rc.read_optional_positive_int_env("TEST_OPTIONAL_INT") == 9


def test_read_bool_env_parses_true_false_and_default(monkeypatch):
    monkeypatch.delenv("TEST_BOOL", raising=False)
    assert rc.read_bool_env("TEST_BOOL", True) is True
    assert rc.read_bool_env("TEST_BOOL", False) is False

    monkeypatch.setenv("TEST_BOOL", "TRUE")
    assert rc.read_bool_env("TEST_BOOL") is True

    monkeypatch.setenv("TEST_BOOL", " False ")
    assert rc.read_bool_env("TEST_BOOL", True) is False

    monkeypatch.setenv("TEST_BOOL", "yes")
    with pytest.raises(ValueError, match="不是合法布尔值"):
        rc.read_bool_env("TEST_BOOL")


def test_read_bounded_float_env_clamps_and_falls_back(monkeypatch):
    monkeypatch.delenv("TEST_FLOAT", raising=False)
    assert rc.read_bounded_float_env("TEST_FLOAT", 0.5, minimum=0.0, maximum=1.0) == 0.5

    monkeypatch.setenv("TEST_FLOAT", "abc")
    assert rc.read_bounded_float_env("TEST_FLOAT", 0.5, minimum=0.0, maximum=1.0) == 0.5

    monkeypatch.setenv("TEST_FLOAT", "9")
    assert rc.read_bounded_float_env("TEST_FLOAT", 0.5, minimum=0.0, maximum=1.0) == 1.0

    monkeypatch.setenv("TEST_FLOAT", "-9")
    assert rc.read_bounded_float_env("TEST_FLOAT", 0.5, minimum=0.0, maximum=1.0) == 0.0

    monkeypatch.setenv("TEST_FLOAT", " 0.25 ")
    assert rc.read_bounded_float_env("TEST_FLOAT", 0.5, minimum=0.0, maximum=1.0) == 0.25


def test_read_compression_trigger_ratio_env_rejects_invalid_values(monkeypatch):
    monkeypatch.delenv("CHAT_DATA_CONTEXT_COMPRESSION_TRIGGER_RATIO", raising=False)
    assert rc.read_compression_trigger_ratio_env() == rc.CONTEXT_COMPRESSION_DEFAULT_TRIGGER_RATIO

    monkeypatch.setenv("CHAT_DATA_CONTEXT_COMPRESSION_TRIGGER_RATIO", " 0.8 ")
    assert rc.read_compression_trigger_ratio_env() == 0.8

    for raw in ("abc", "nan", "0", "-0.1", "0.96"):
        monkeypatch.setenv("CHAT_DATA_CONTEXT_COMPRESSION_TRIGGER_RATIO", raw)
        with pytest.raises(RuntimeError):
            rc.read_compression_trigger_ratio_env()


def test_context_compression_config_and_system_prompt_flag(monkeypatch):
    monkeypatch.setattr(rc, "CONTEXT_COMPRESSION_ENABLED", True)
    monkeypatch.setattr(rc, "CONTEXT_USAGE_SHOW_SYSTEM_PROMPT", True)
    monkeypatch.setenv("CHAT_DATA_CONTEXT_COMPRESSION_TRIGGER_RATIO", "0.6")

    assert rc.get_context_compression_config() == {"enabled": True, "trigger_ratio": 0.6}
    assert rc.is_context_usage_system_prompt_visible() is True


def test_normalize_row_limit_branches(monkeypatch):
    monkeypatch.setattr(rc, "DEFAULT_ROW_LIMIT", 100)

    assert rc.normalize_row_limit(None) == 100
    assert rc.normalize_row_limit(None, 10) == 10
    assert rc.normalize_row_limit(5) == 5
    assert rc.normalize_row_limit(5, 10) == 5

    for invalid in (0, -1, "5", 1.5):
        with pytest.raises(ValueError, match="正整数"):
            rc.normalize_row_limit(invalid)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="最多返回"):
        rc.normalize_row_limit(101)


def test_invalid_workspace_backend_falls_back_to_local(monkeypatch):
    monkeypatch.setenv("CHAT_DATA_DEFAULT_WORKSPACE_BACKEND", "sandbox")
    importlib.reload(rc)
    assert rc.CHAT_DATA_DEFAULT_WORKSPACE_BACKEND == "sandbox"

    monkeypatch.setenv("CHAT_DATA_DEFAULT_WORKSPACE_BACKEND", "not-a-backend")
    importlib.reload(rc)
    assert rc.CHAT_DATA_DEFAULT_WORKSPACE_BACKEND == "local"

    monkeypatch.delenv("CHAT_DATA_DEFAULT_WORKSPACE_BACKEND", raising=False)
    importlib.reload(rc)
    assert rc.CHAT_DATA_DEFAULT_WORKSPACE_BACKEND == "local"
