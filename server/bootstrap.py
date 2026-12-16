"""Chat Data 应用装配入口。"""

from fastapi import APIRouter

from apps.agent_app.agent_admin.adapters.mcp_identity_adapter import ChatDataMcpIdentity
from apps.agent_app.agent_admin.adapters.model_runtime_adapter import ChatDataModelRuntime
from apps.agent_app.agent_admin.adapters.project_access_adapter import ChatDataProjectAccess
from apps.agent_app.agent_admin.services.plugin_loader import PluginMcpServerSource, PluginSkillSource
from apps.agent_app.agent_admin.services.skill_service import SkillSnapshotSource
from apps.agent_app.agent_core import create_default_agent
from apps.agent_app.agent_core.contracts.mcp_server_source import register_mcp_server_source
from apps.agent_app.agent_core.contracts.project_capability import register_project_skills, register_project_tools
from apps.agent_app.agent_core.contracts.skill_source import register_skill_snapshot_source, register_skill_source
from apps.agent_app.agent_core.contracts.subagent_task import register_subagent_task_service
from apps.agent_app.agent_core.mcp_identity import register_mcp_identity
from apps.agent_app.agent_core.memory_runtime import register_memory_runtime
from apps.agent_app.agent_core.project_access import register_project_access
from apps.agent_app.agent_service.conversation.agent_stream import _generate_chat_data_stream, start_chat_data_run
from apps.agent_app.agent_service.memory.runtime_impl import AgentMemoryRuntime
from apps.agent_app.agent_service.registry import register_agent, register_completion_handler
from apps.agent_app.agent_service.run.agent_run_runtime import agent_run_runtime
from apps.agent_app.agent_service.run.subagent_task_service import subagent_task_service
from apps.agent_app.agent_service.schedule.runtime import init_agent_schedule_runtime
from apps.chat_data_app import AGENT_ID
from apps.chat_data_app.services.datasource.manager import get_datasource_manager as get_chat_data_datasource_manager
from apps.chat_data_app.services.meta.global_enum_service import global_enum_service
from apps.chat_data_app.services.project_assets import ChatDataProjectAssets
from apps.chat_data_app.services.project_capabilities import ChatDataProjectSkills, ChatDataProjectTools
from apps.chat_data_app.services.query.execution_adapter import ChatDataQueryExecutionAdapter
from apps.chat_data_app.services.runtime_settings_adapter import ChatDataRuntimeSettings
from routes import router
from utils.data_source_platform import register_data_source_platform
from utils.global_enum_platform import register_global_enum_provider
from utils.model_runtime import register_model_runtime
from utils.project_asset import register_project_assets
from utils.query_execution_platform import register_query_execution_provider
from utils.runtime_settings import register_runtime_settings


def initialize_chat_data_app() -> APIRouter:
    """注册 Chat Data Agent、完成处理器并返回聚合路由。"""
    register_memory_runtime(AgentMemoryRuntime())
    register_mcp_identity(ChatDataMcpIdentity())
    register_model_runtime(ChatDataModelRuntime())
    register_project_access(ChatDataProjectAccess())
    register_project_assets(ChatDataProjectAssets())
    register_project_tools(ChatDataProjectTools())
    register_project_skills(ChatDataProjectSkills())
    register_runtime_settings(ChatDataRuntimeSettings())
    register_data_source_platform(get_chat_data_datasource_manager())
    register_global_enum_provider(global_enum_service)
    register_query_execution_provider(ChatDataQueryExecutionAdapter())
    register_skill_source(PluginSkillSource())
    register_mcp_server_source(PluginMcpServerSource())
    register_skill_snapshot_source(SkillSnapshotSource())
    register_subagent_task_service(subagent_task_service)
    # Run Runtime 通过注入获得流生成器，服务层不反向 import 对话应用层模块。
    agent_run_runtime.set_stream_generator(_generate_chat_data_stream)
    register_agent(
        agent_id=AGENT_ID,
        get_graph=lambda checkpointer=None: create_default_agent(agent_id=AGENT_ID, checkpointer=checkpointer),
        default=True,
    )
    register_completion_handler(AGENT_ID, start_chat_data_run)
    init_agent_schedule_runtime(AGENT_ID)
    return router
