"""ChatData 模型运行时适配器。"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel

from apps.agent_app.agent_admin.services import llm_config
from utils.model_runtime import ModelRuntimePort


class ChatDataModelRuntime(ModelRuntimePort):
    """把 ChatData 模型注册表适配为 Agent 模型运行时。"""

    def get_model_configs(self) -> list[dict[str, Any]]:
        return llm_config.get_chat_data_model_configs()

    def get_model_config(self, model: str | None = None) -> dict[str, Any]:
        return llm_config.get_chat_data_model_config(model)

    def get_default_model(self) -> str:
        return llm_config.get_default_chat_data_model()

    def get_model_max_output_tokens(self, model: str | None = None) -> int:
        return llm_config.get_chat_data_model_max_output_tokens(model)

    def get_output_max_tokens(self) -> int:
        return llm_config.get_chat_data_output_max_tokens()

    def get_context_compression_summary_output_max_tokens(self) -> int | None:
        return llm_config.get_context_compression_summary_output_max_tokens()

    def get_model_options(self) -> dict[str, Any]:
        return llm_config.get_chat_data_model_options()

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
        return llm_config.get_chat_data_llm(
            model=model,
            streaming=streaming,
            stream_usage=stream_usage,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            enable_thinking=enable_thinking,
            thinking_effort=thinking_effort,
        )


__all__ = ["ChatDataModelRuntime"]
