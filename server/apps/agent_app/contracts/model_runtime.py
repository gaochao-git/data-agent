"""Agent 模型运行时端口。"""

from __future__ import annotations

from typing import Any, Protocol

from langchain_core.language_models import BaseChatModel


class ModelRuntimePort(Protocol):
    """Agent 核心需要的模型注册表与模型创建能力。"""

    def get_model_configs(self) -> list[dict[str, Any]]: ...

    def get_model_config(self, model: str | None = None) -> dict[str, Any]: ...

    def get_default_model(self) -> str: ...

    def get_model_max_output_tokens(self, model: str | None = None) -> int: ...

    def get_output_max_tokens(self) -> int: ...

    def get_context_compression_summary_output_max_tokens(self) -> int | None: ...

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


__all__ = ["ModelRuntimePort"]
