"""通用智能体项目及成员后台管理路由。"""

from __future__ import annotations

import io
from urllib.parse import quote

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse

from apps.agent_app.workspace.skill_office_preview import render_skill_office_preview
from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response

from ..schema import (
    ProjectCreateRequest,
    ProjectDirectoryCreateRequest,
    ProjectFileWriteRequest,
    ProjectMembersReplaceRequest,
    ProjectNodeMoveRequest,
    ProjectUpdateRequest,
)
from ..services import project_service
from . import BINARY_RESPONSES, JSON_API_RESPONSES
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
    if isinstance(exc, project_service.ProjectFileConflictError):
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_PROJECT_FILE_CONFLICT,
            status="error",
            http_status_code=status.HTTP_409_CONFLICT,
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


@router.get("/{project_id}/files")
async def list_project_files(project_id: str, request: Request) -> JSONResponse:
    """项目文件与目录清单：文件只给元信息，正文按文件单独拉取。"""
    try:
        user_id, _ = _operator(request)
        files = await project_service.list_project_files(project_id, user_id=user_id)
        directories = await project_service.list_project_directories(project_id, user_id=user_id)
        return business_response(data={"files": files, "directories": directories}, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("获取项目文件清单失败: project_id=%s error=%s", project_id, exc, exc_info=True)
        return business_response(
            msg="获取项目文件清单失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
            status="error",
        )


@router.get("/{project_id}/files/content")
async def read_project_file(project_id: str, file_path: str, request: Request) -> JSONResponse:
    """读取单个项目文件正文；文本返回原文，二进制返回 base64 数据封装。"""
    try:
        user_id, _ = _operator(request)
        data = await project_service.read_project_file_content(
            project_id,
            file_path=file_path,
            user_id=user_id,
        )
        return business_response(data=data, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error(
            "读取项目文件失败: project_id=%s file_path=%s error=%s",
            project_id,
            file_path,
            exc,
            exc_info=True,
        )
        return business_response(
            msg="读取项目文件失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
            status="error",
        )


@router.put("/{project_id}/files/content")
async def write_project_file(
    project_id: str,
    payload: ProjectFileWriteRequest,
    request: Request,
) -> JSONResponse:
    """写入单个项目文件，只影响该文件。"""
    try:
        user_id, _ = _operator(request)
        data = await project_service.write_project_file(
            project_id,
            file_path=payload.path,
            content=payload.content,
            original_path=payload.original_path or "",
            user_id=user_id,
        )
        return business_response(data=data, msg="文件已保存")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error(
            "写入项目文件失败: project_id=%s file_path=%s error=%s",
            project_id,
            payload.path,
            exc,
            exc_info=True,
        )
        return business_response(
            msg="写入项目文件失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
            status="error",
        )


@router.delete("/{project_id}/files/content")
async def delete_project_file(project_id: str, file_path: str, request: Request) -> JSONResponse:
    """删除单个项目文件。"""
    try:
        user_id, _ = _operator(request)
        await project_service.delete_project_file(project_id, file_path=file_path, user_id=user_id)
        return business_response(msg="文件已删除")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error(
            "删除项目文件失败: project_id=%s file_path=%s error=%s",
            project_id,
            file_path,
            exc,
            exc_info=True,
        )
        return business_response(
            msg="删除项目文件失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
            status="error",
        )


@router.post("/{project_id}/files/directories")
async def create_project_directory(
    project_id: str,
    payload: ProjectDirectoryCreateRequest,
    request: Request,
) -> JSONResponse:
    """创建项目目录。"""
    try:
        user_id, _ = _operator(request)
        data = await project_service.create_project_directory(
            project_id,
            directory_path=payload.path,
            user_id=user_id,
        )
        return business_response(data=data, msg="目录已创建")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error(
            "创建项目目录失败: project_id=%s directory_path=%s error=%s",
            project_id,
            payload.path,
            exc,
            exc_info=True,
        )
        return business_response(
            msg="创建项目目录失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
            status="error",
        )


@router.put("/{project_id}/files/node")
async def move_project_node(
    project_id: str,
    payload: ProjectNodeMoveRequest,
    request: Request,
) -> JSONResponse:
    """移动或重命名项目文件、目录。"""
    try:
        user_id, _ = _operator(request)
        data = await project_service.move_project_node(
            project_id,
            source_path=payload.source_path,
            target_path=payload.target_path,
            user_id=user_id,
        )
        return business_response(data=data, msg="项目文件或目录已移动")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error(
            "移动项目文件或目录失败: project_id=%s source_path=%s target_path=%s error=%s",
            project_id,
            payload.source_path,
            payload.target_path,
            exc,
            exc_info=True,
        )
        return business_response(
            msg="移动项目文件或目录失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
            status="error",
        )


@router.delete("/{project_id}/files/directories")
async def delete_project_directory(
    project_id: str,
    directory_path: str,
    request: Request,
) -> JSONResponse:
    """递归删除项目目录。"""
    try:
        user_id, _ = _operator(request)
        await project_service.delete_project_directory(
            project_id,
            directory_path=directory_path,
            user_id=user_id,
        )
        return business_response(msg="目录已删除")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error(
            "删除项目目录失败: project_id=%s directory_path=%s error=%s",
            project_id,
            directory_path,
            exc,
            exc_info=True,
        )
        return business_response(
            msg="删除项目目录失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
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
        user_id, _ = _operator(request)
        target = await project_service.resolve_project_office_preview_file(
            project_id,
            file_path=file_path,
            user_id=user_id,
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


@router.get("/{project_id}/export", responses=BINARY_RESPONSES)
async def export_project(project_id: str, request: Request) -> Response:
    """导出项目文件为 zip，保留完整目录结构与空目录。"""
    try:
        user_id, _ = _operator(request)
        data, filename = await project_service.export_project_zip(project_id, user_id=user_id)
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        logger.error("导出项目失败: project_id=%s error=%s", project_id, exc, exc_info=True)
        return business_response(
            msg="导出项目失败，请稍后重试",
            code=ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
            status="error",
        )
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Content-Length": str(len(data)),
        },
    )


__all__ = ["router"]
