"""Agent 单元测试基础环境。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import FakeListChatModel

os.environ.setdefault("FXCJG_DB_HOST", "127.0.0.1:3306")
os.environ.setdefault("FXCJG_DB", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_USER", "fxcjg_test")
os.environ.setdefault("FXCJG_DB_PASSWORD", "dummy")

_MODEL_IDS = (
    "gpt-4o-mini",
    "qwen3.5-35b-a3b",
    "qwen3.6-35b-a3b",
    "budget-model",
    "glm-5.1",
    "kimi-k2.5",
    "stealth/ox-alpha",
    "qwen-test",
    "qwen",
    "m1",
    "primary-model",
    "summary-model",
    "context_model",
    "model-id-field",
    "bad_model",
    "fake-model",
)


def _default_model_configs() -> list[dict[str, Any]]:
    return [{"id": model_id, "context_window": 128000, "temperature": 0.2} for model_id in _MODEL_IDS]


def _positive_int_env(name: str, default: int) -> int:
    raw = str(os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


class _TestModelRuntime:
    """不依赖 ChatData 注册表的 Agent 测试模型实现。"""

    def get_model_configs(self) -> list[dict[str, Any]]:
        path = str(os.getenv("CHAT_DATA_MODELS_FILE") or "").strip()
        if not path:
            return _default_model_configs()
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError("测试模型注册表必须是数组")
        return [item for item in data if isinstance(item, dict)]

    def get_model_config(self, model: str | None = None) -> dict[str, Any]:
        configs = self.get_model_configs()
        if not configs:
            raise ValueError("模型注册表为空")
        selected = str(model or "").strip()
        if not selected:
            return next((config for config in configs if config.get("is_default")), configs[0])
        for config in configs:
            if config.get("id") == selected or config.get("request_model") == selected:
                return config
        raise ValueError(f"请求的模型不在模型注册表中: {selected!r}")

    def get_default_model(self) -> str:
        return str(self.get_model_config()["id"])

    def get_model_max_output_tokens(self, model: str | None = None) -> int:
        configured = self.get_model_config(model).get("max_output_tokens")
        return int(configured) if configured else self.get_output_max_tokens()

    def get_output_max_tokens(self) -> int:
        return _positive_int_env("CHAT_DATA_OUTPUT_MAX_TOKENS", 20000)

    def get_context_compression_summary_output_max_tokens(self) -> int | None:
        raw = str(os.getenv("CHAT_DATA_CONTEXT_COMPRESSION_SUMMARY_OUTPUT_MAX_TOKENS") or "").strip()
        if not raw:
            return None
        try:
            value = int(raw)
        except ValueError:
            return None
        return value if value > 0 else None

    def create_llm(
        self,
        model: str | None = None,
        streaming: bool = False,
        stream_usage: bool | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: int | None = None,
        enable_thinking: bool | None = None,
        thinking_effort: str | None = None,
    ) -> BaseChatModel:
        del model, streaming, stream_usage, temperature, max_tokens, timeout, enable_thinking, thinking_effort
        return FakeListChatModel(responses=[""])


class _TestRuntimeSettings:
    async def get_runtime_setting(self, key: str, default: Any = None) -> Any:
        if key in os.environ:
            raw = str(os.environ[key]).strip()
            if raw.lower() in {"true", "false"}:
                return raw.lower() == "true"
            try:
                return int(raw)
            except ValueError:
                return raw
        return {
            "CHAT_DATA_MAX_IMAGE_SIZE_MB": 10,
            "CHAT_DATA_MAX_SCAN_PDF_PAGES": 10,
            "CHAT_DATA_MAX_UPLOAD_SIZE_MB": 50,
        }.get(key, default)

    async def get_upload_size_limit(self) -> tuple[int, int]:
        size_mb = int(await self.get_runtime_setting("CHAT_DATA_MAX_UPLOAD_SIZE_MB", 50))
        return size_mb, size_mb * 1024 * 1024


@pytest.fixture(autouse=True)
def _agent_runtime_providers(monkeypatch):
    """Agent 测试独立装配最小 Provider，不借用 ChatData 测试环境。"""
    from apps.agent_app import model_runtime, runtime_settings

    monkeypatch.setattr(model_runtime, "_provider", _TestModelRuntime())
    monkeypatch.setattr(runtime_settings, "_provider", _TestRuntimeSettings())
