"""ChatData API 路由聚合入口。"""

from fastapi import APIRouter, Depends

from apps.agent_app.routers.admin.agent_schedule_admin import router as agent_schedule_admin_router
from apps.agent_app.routers.admin.evaluation import router as evaluation_router
from apps.agent_app.routers.admin.model_admin import router as model_admin_router
from apps.agent_app.routers.admin.plugins import router as plugins_router
from apps.agent_app.routers.admin.projects import admin_router as projects_admin_router
from apps.agent_app.routers.admin.projects import public_router as projects_public_router
from apps.agent_app.routers.admin.skills import router as skills_router
from apps.agent_app.routers.runtime.agent_schedules import router as agent_schedules_router
from apps.agent_app.routers.runtime.conversation_workspace import router as conversation_workspace_router
from apps.agent_app.routers.runtime.conversations import router as conversations_router
from apps.agent_app.routers.runtime.uploaded_files import router as uploaded_files_router
from apps.chat_data_app.routers.config import router as config_router
from apps.chat_data_app.routers.dashboard import router as dashboard_router
from apps.chat_data_app.routers.datasource_admin import router as datasource_admin_router
from apps.chat_data_app.routers.datasource_public import router as datasource_public_router
from apps.chat_data_app.routers.dependencies import require_service_token
from apps.chat_data_app.routers.meta_admin import router as meta_admin_router
from apps.chat_data_app.routers.query_execution import router as query_execution_router
from apps.chat_data_app.routers.query_favorites import router as query_favorites_router
from apps.chat_data_app.routers.query_history import router as query_history_router
from apps.chat_data_app.routers.semantic_config import router as semantic_config_router
from apps.chat_data_app.routers.setting_admin import router as setting_admin_router
from apps.knowledge_app.routers.knowledge import router as knowledge_router
from apps.ontology_app.routers.ontology_admin import router as ontology_admin_router
from apps.ontology_app.routers.ontology_modeling_admin import router as ontology_modeling_admin_router
from utils.logger import get_logger

logger = get_logger(__name__)


router = APIRouter(
    prefix="/api/chatdata",
    dependencies=[Depends(require_service_token)],
)
router.include_router(conversations_router)
router.include_router(config_router)
router.include_router(evaluation_router)
router.include_router(conversation_workspace_router)
router.include_router(skills_router)
router.include_router(dashboard_router)
router.include_router(semantic_config_router)
router.include_router(datasource_public_router)
router.include_router(datasource_admin_router)
router.include_router(uploaded_files_router)
router.include_router(query_history_router)
router.include_router(query_favorites_router)
router.include_router(query_execution_router)
router.include_router(agent_schedules_router)
router.include_router(agent_schedule_admin_router)
router.include_router(plugins_router)
router.include_router(projects_public_router)
router.include_router(projects_admin_router)
router.include_router(setting_admin_router)
router.include_router(meta_admin_router)
router.include_router(model_admin_router)
router.include_router(ontology_admin_router)
router.include_router(ontology_modeling_admin_router)
router.include_router(knowledge_router)
