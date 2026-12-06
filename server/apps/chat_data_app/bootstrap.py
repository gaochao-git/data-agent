"""Chat Data 应用装配入口。"""

from fastapi import APIRouter

from apps.agent_app import create_default_agent
from apps.agent_app.contracts.conversation_runtime import register_conversation_runtime
from apps.agent_app.contracts.mcp_server_source import register_mcp_server_source
from apps.agent_app.contracts.skill_source import register_skill_snapshot_source, register_skill_source
from apps.agent_app.contracts.subagent_task import register_subagent_task_service
from apps.agent_app.mcp_identity import register_mcp_identity
from apps.agent_app.memory_runtime import register_memory_runtime
from apps.agent_app.model_runtime import register_model_runtime
from apps.agent_app.project_access import register_project_access
from apps.agent_app.runtime_settings import register_runtime_settings
from apps.chat_data_app.services.agent_run.conversation_runtime_adapter import ChatDataConversationRuntime
from apps.chat_data_app.services.agent_run.subagent_task_service import subagent_task_service

from . import AGENT_ID
from .agent_stream import sql_completion_handler
from .routers.conversations import register_agent, register_completion_handler
from .routes import router
from .services.mcp_identity_adapter import ChatDataMcpIdentity
from .services.memory_runtime_adapter import ChatDataMemoryRuntime
from .services.model_runtime_adapter import ChatDataModelRuntime
from .services.plugin_loader import PluginMcpServerSource, PluginSkillSource
from .services.project_access_adapter import ChatDataProjectAccess
from .services.runtime_settings_adapter import ChatDataRuntimeSettings
from .services.skill_service import SkillSnapshotSource


def initialize_chat_data_app() -> APIRouter:
    """注册 Chat Data Agent、完成处理器并返回聚合路由。"""
    register_memory_runtime(ChatDataMemoryRuntime())
    register_mcp_identity(ChatDataMcpIdentity())
    register_model_runtime(ChatDataModelRuntime())
    register_project_access(ChatDataProjectAccess())
    register_runtime_settings(ChatDataRuntimeSettings())
    register_skill_source(PluginSkillSource())
    register_mcp_server_source(PluginMcpServerSource())
    register_skill_snapshot_source(SkillSnapshotSource())
    register_subagent_task_service(subagent_task_service)
    register_conversation_runtime(ChatDataConversationRuntime())
    register_agent(
        agent_id=AGENT_ID,
        get_graph=lambda checkpointer=None: create_default_agent(agent_id=AGENT_ID, checkpointer=checkpointer),
    )
    register_completion_handler(AGENT_ID, sql_completion_handler)
    return router
