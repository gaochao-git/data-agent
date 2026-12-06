"""智能体注册表：Agent 图工厂、completion 处理器与默认 Agent 标识。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_agent_configs: dict[str, dict[str, Any]] = {}
_completion_handlers: dict[str, Callable] = {}
_default_agent_id: str | None = None


def register_agent(
    agent_id: str,
    get_graph: Callable | None = None,
    *,
    default: bool = False,
) -> None:
    """注册 Agent 配置；默认 Agent 必须由装配层显式声明。"""
    global _default_agent_id
    from utils.checkpoint import get_checkpointer

    _agent_configs[agent_id] = {
        "get_graph": get_graph,
        "get_checkpointer": get_checkpointer,
    }
    if default:
        _default_agent_id = agent_id


def register_completion_handler(agent_id: str, handler: Callable) -> None:
    """注册 completion 处理器。"""
    _completion_handlers[agent_id] = handler


def get_agent_config(agent_id: str) -> dict[str, Any] | None:
    """获取 Agent 配置。"""
    return _agent_configs.get(agent_id)


def get_completion_handler(agent_id: str) -> Callable | None:
    """获取 completion 处理器。"""
    return _completion_handlers.get(agent_id)


def get_default_agent_id() -> str | None:
    """返回装配层显式声明的默认 Agent 标识；未声明时为 ``None``。"""
    return _default_agent_id


__all__ = [
    "_agent_configs",
    "_completion_handlers",
    "get_agent_config",
    "get_completion_handler",
    "get_default_agent_id",
    "register_agent",
    "register_completion_handler",
]
