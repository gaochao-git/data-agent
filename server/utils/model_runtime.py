"""模型运行时端口与访问入口（跨应用共享）。

模型注册表属于智能体域，但业务侧也需要按当前配置创建模型实例（如字段字典、
SQL 元数据生成）。为避免 ``chat_data_app`` 直接 import ``agent_app``，端口与
访问入口下沉到公共层：实现由装配层注册，两侧只依赖本模块。
"""

from __future__ import annotations

from typing import Any, Protocol

from langchain_core.language_models import BaseChatModel

DEFAULT_CONTEXT_WINDOW = 128000


class ModelRuntimePort(Protocol):
    """模型注册表读取与模型创建能力。"""

    def get_model_configs(self) -> list[dict[str, Any]]: ...

    def get_model_config(self, model: str | None = None) -> dict[str, Any]: ...

    def get_default_model(self) -> str: ...

    def get_model_max_output_tokens(self, model: str | None = None) -> int: ...

    def get_output_max_tokens(self) -> int: ...

    def get_context_compression_summary_output_max_tokens(self) -> int | None: ...

    def get_model_options(self) -> dict[str, Any]:
        """返回前端可选模型列表（含思考能力声明）。"""
        ...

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
    ) -> BaseChatModel: ...


_provider: ModelRuntimePort | None = None


def register_model_runtime(provider: ModelRuntimePort) -> None:
    """由装配层注册模型运行时实现。"""
    global _provider
    _provider = provider


def _require_provider() -> ModelRuntimePort:
    if _provider is None:
        raise RuntimeError("模型运行时尚未装配")
    return _provider


def get_model_configs() -> list[dict[str, Any]]:
    return _require_provider().get_model_configs()


def get_model_config(model: str | None = None) -> dict[str, Any]:
    return _require_provider().get_model_config(model)


def get_default_model() -> str:
    return _require_provider().get_default_model()


def get_model_max_output_tokens(model: str | None = None) -> int:
    return _require_provider().get_model_max_output_tokens(model)


def get_output_max_tokens() -> int:
    return _require_provider().get_output_max_tokens()


def get_context_compression_summary_output_max_tokens() -> int | None:
    return _require_provider().get_context_compression_summary_output_max_tokens()


def get_model_options() -> dict[str, Any]:
    """返回前端可选模型列表；注册表为空时由实现返回空列表。"""
    return _require_provider().get_model_options()


def get_context_window(model_id: str | None) -> int:
    """按模型名返回上下文窗口；未配置模型时返回默认窗口。"""
    configs = get_model_configs()
    if not configs:
        return DEFAULT_CONTEXT_WINDOW
    return int(get_model_config(model_id).get("context_window") or DEFAULT_CONTEXT_WINDOW)


def create_llm(
    model: str | None = None,
    streaming: bool = False,
    stream_usage: bool | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: int | None = None,
    enable_thinking: bool | None = None,
    thinking_effort: str | None = None,
) -> BaseChatModel:
    return _require_provider().create_llm(
        model=model,
        streaming=streaming,
        stream_usage=stream_usage,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        enable_thinking=enable_thinking,
        thinking_effort=thinking_effort,
    )


__all__ = [
    "DEFAULT_CONTEXT_WINDOW",
    "ModelRuntimePort",
    "create_llm",
    "get_context_compression_summary_output_max_tokens",
    "get_context_window",
    "get_default_model",
    "get_model_config",
    "get_model_configs",
    "get_model_max_output_tokens",
    "get_model_options",
    "get_output_max_tokens",
    "register_model_runtime",
]
