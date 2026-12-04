"""Chat Data 应用装配入口。"""

from fastapi import APIRouter

from apps.agent_app import get_data_agent_graph
from apps.agent_app.contracts.subagent_task import register_subagent_task_service
from apps.agent_app.run.subagent_task_service import subagent_task_service

from . import AGENT_ID
from .agent_stream import sql_completion_handler
from .routers.conversations import register_agent, register_completion_handler
from .routes import router


def initialize_chat_data_app() -> APIRouter:
    """注册 Chat Data Agent、完成处理器并返回聚合路由。"""
    register_subagent_task_service(subagent_task_service)
    register_agent(
        agent_id=AGENT_ID,
        get_graph=lambda checkpointer=None: get_data_agent_graph(checkpointer=checkpointer),
    )
    register_completion_handler(AGENT_ID, sql_completion_handler)
    return router
