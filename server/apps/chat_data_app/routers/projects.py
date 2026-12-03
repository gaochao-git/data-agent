"""通用智能体项目及成员后台管理路由。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response

from ..agent.workspace.skill_office_preview import render_skill_office_preview
from ..schema import (
    ProjectCreateRequest,
    ProjectMembersReplaceRequest,
    ProjectUpdateRequest,
)
from ..services import project_service
from . import JSON_API_RESPONSES
from .dependencies import _get_current_user

logger = get_logger(__name__)

router = APIRouter(prefix="/projects", tags=["ChatData 通用智能体项目"], responses=JSON_API_RESPONSES)


def _operator(request: Request) -> tuple[str, str]:
    user = _get_current_user(request)
    return str(user.user_id or "").strip(), str(user.username or "").strip()


def _error_response(exc: Exception) -> JSONResponse:
    if isinstance(exc, project_service.ProjectPermissionError):
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_PERMISSION_DENIED,
            status="error",
        )
    if isinstance(exc, project_service.ProjectNotFoundError):
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_PROJECT_NOT_FOUND,
            status="error",
        )
    if isinstance(exc, project_service.ProjectValidationError):
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_PROJECT_INVALID,
            status="error",
        )
    raise exc


@router.get("")
async def list_projects(request: Request) -> JSONResponse:
    try:
        user_id, _ = _operator(request)
        return business_response(data={"projects": await project_service.list_projects(user_id)}, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("获取项目列表失败: %s", exc, exc_info=True)
        return business_response(
            msg="获取项目列表失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_LIST_FAILED,
            status="error",
        )


@router.post("")
async def create_project(payload: ProjectCreateRequest, request: Request) -> JSONResponse:
    try:
        user_id, user_name = _operator(request)
        data = await project_service.create_project(payload, user_id=user_id, user_name=user_name)
        return business_response(data=data, msg="项目创建成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("创建项目失败: %s", exc, exc_info=True)
        return business_response(
            msg="创建项目失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
            status="error",
        )


@router.get("/{project_id}")
async def get_project(project_id: str, request: Request) -> JSONResponse:
    try:
        user_id, _ = _operator(request)
        return business_response(
            data=await project_service.get_project_detail(project_id, user_id=user_id),
            msg="获取成功",
        )
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("获取项目详情失败: project_id=%s error=%s", project_id, exc, exc_info=True)
        return business_response(
            msg="获取项目详情失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
            status="error",
        )


@router.put("/{project_id}")
async def update_project(
    project_id: str,
    payload: ProjectUpdateRequest,
    request: Request,
) -> JSONResponse:
    try:
        user_id, user_name = _operator(request)
        data = await project_service.update_project(
            project_id,
            payload,
            user_id=user_id,
            user_name=user_name,
        )
        return business_response(data=data, msg="项目配置已更新")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("更新项目失败: project_id=%s error=%s", project_id, exc, exc_info=True)
        return business_response(
            msg="更新项目失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
            status="error",
        )


@router.delete("/{project_id}")
async def delete_project(project_id: str, request: Request) -> JSONResponse:
    try:
        user_id, user_name = _operator(request)
        await project_service.delete_project(
            project_id,
            user_id=user_id,
            user_name=user_name,
        )
        return business_response(msg="项目已删除")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("删除项目失败: project_id=%s error=%s", project_id, exc, exc_info=True)
        return business_response(
            msg="删除项目失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
            status="error",
        )


@router.get("/{project_id}/members")
async def list_project_members(project_id: str, request: Request) -> JSONResponse:
    try:
        _get_current_user(request)
        members = await project_service.list_project_members(project_id)
        return business_response(data={"members": members}, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("获取项目成员失败: project_id=%s error=%s", project_id, exc, exc_info=True)
        return business_response(
            msg="获取项目成员失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
            status="error",
        )


@router.put("/{project_id}/members")
async def replace_project_members(
    project_id: str,
    payload: ProjectMembersReplaceRequest,
    request: Request,
) -> JSONResponse:
    try:
        user_id, user_name = _operator(request)
        members = await project_service.replace_project_members(
            project_id,
            list(payload.members),
            user_id=user_id,
            user_name=user_name,
        )
        return business_response(data={"members": members}, msg="项目成员已更新")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("更新项目成员失败: project_id=%s error=%s", project_id, exc, exc_info=True)
        return business_response(
            msg="更新项目成员失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
            status="error",
        )


@router.get("/{project_id}/files/office-preview")
async def render_project_office_preview(
    project_id: str,
    file_path: str,
    request: Request,
) -> JSONResponse:
    """渲染项目内 Office 文件的 HTML 预览，复用工作区 OfficeCLI 引擎。"""
    try:
        _get_current_user(request)
        target = await project_service.resolve_project_office_preview_file(
            project_id,
            file_path=file_path,
        )
        preview = await render_skill_office_preview(
            target,
            "system",
            max_bytes=project_service.PROJECT_FILE_MAX_BYTES,
        )
        return business_response(data=preview, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error(
            "项目 Office 预览失败: project_id=%s file_path=%s error=%s",
            project_id,
            file_path,
            exc,
            exc_info=True,
        )
        return business_response(
            data={"available": False, "reason": "preview_failed"},
            msg="Office 预览暂不可用",
        )


__all__ = ["router"]
