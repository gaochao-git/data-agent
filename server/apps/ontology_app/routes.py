"""本体独立服务的 API 路由聚合。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from apps.ontology_app.routers.dependencies import require_service_token
from apps.ontology_app.routers.ontology_admin import router as ontology_admin_router
from apps.ontology_app.routers.ontology_modeling_admin import router as ontology_modeling_admin_router

router = APIRouter(prefix="/api/chatdata", dependencies=[Depends(require_service_token)])
router.include_router(ontology_admin_router)
router.include_router(ontology_modeling_admin_router)

__all__ = ["router"]
