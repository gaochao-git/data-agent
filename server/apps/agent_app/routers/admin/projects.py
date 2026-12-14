"""通用智能体项目：公共只读路由与后台管理路由。

公共路由 `/api/chatdata/projects` 只读，要求当前用户是项目成员；
管理路由 `/api/chatdata/admin/projects` 由可信代理的 /admin 入口控制，
后端不再做角色/管理员校验，允许跨成员访问。
"""

from __future__ import annotations

import io
from urllib.parse import quote

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse

from apps.agent_app.agent_core.workspace.skill_office_preview import render_skill_office_preview
from auth import get_current_user as _get_current_user
from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response

from ...agent_admin.schema import (
    ProjectAssetRefreshRequest,
    ProjectCreateRequest,
    ProjectDirectoryCreateRequest,
    ProjectFileWriteRequest,
    ProjectNodeMoveRequest,
    ProjectPermissionsReplaceRequest,
    ProjectUpdateRequest,
)
from ...agent_admin.services import project_service
from .. import BINARY_RESPONSES, JSON_API_RESPONSES

logger = get_logger(__name__)

public_router = APIRouter(prefix="/projects", tags=["ChatData 通用智能体项目"], responses=JSON_API_RESPONSES)
admin_router = APIRouter(
    prefix="/admin/projects",
    tags=["ChatData 通用智能体项目（Admin）"],
    responses=JSON_API_RESPONSES,
)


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


def _unexpected_error(exc: Exception, log_message: str, user_message: str, code: ErrorCode) -> JSONResponse:
    logger.error("%s: %s", log_message, exc, exc_info=True)
    return business_response(msg=user_message, code=code, status="error")


async def _project_list_response(request: Request, *, allow_non_member: bool) -> JSONResponse:
    try:
        _, user_name = _operator(request)
        projects = (
            await project_service.list_projects(user_name)
            if allow_non_member
            else await project_service.list_authorized_projects(user_name)
        )
        return business_response(data={"projects": projects}, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            "获取项目列表失败",
            "获取项目列表失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_LIST_FAILED,
        )


async def _project_detail_response(project_id: str, request: Request, *, allow_non_member: bool) -> JSONResponse:
    try:
        _, user_name = _operator(request)
        data = await project_service.get_project_detail(
            project_id,
            user_name=user_name,
            allow_non_member=allow_non_member,
        )
        return business_response(data=data, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"获取项目详情失败: project_id={project_id}",
            "获取项目详情失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
        )


async def _project_files_response(project_id: str, request: Request, *, allow_non_member: bool) -> JSONResponse:
    """项目文件与目录清单：文件只给元信息，正文按文件单独拉取。"""
    try:
        _, user_name = _operator(request)
        files = await project_service.list_project_files(
            project_id,
            user_name=user_name,
            allow_non_member=allow_non_member,
        )
        directories = await project_service.list_project_directories(
            project_id,
            user_name=user_name,
            allow_non_member=allow_non_member,
        )
        return business_response(data={"files": files, "directories": directories}, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"获取项目文件清单失败: project_id={project_id}",
            "获取项目文件清单失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
        )


async def _project_file_content_response(
    project_id: str,
    file_path: str,
    request: Request,
    *,
    allow_non_member: bool,
) -> JSONResponse:
    """读取单个项目文件正文；文本返回原文，二进制返回 base64 数据封装。"""
    try:
        _, user_name = _operator(request)
        data = await project_service.read_project_file_content(
            project_id,
            file_path=file_path,
            user_name=user_name,
            allow_non_member=allow_non_member,
        )
        return business_response(data=data, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"读取项目文件失败: project_id={project_id} file_path={file_path}",
            "读取项目文件失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
        )


async def _project_office_preview_response(
    project_id: str,
    file_path: str,
    request: Request,
    *,
    allow_non_member: bool,
) -> JSONResponse:
    """渲染项目内 Office 文件的 HTML 预览，复用工作区 OfficeCLI 引擎。"""
    try:
        _, user_name = _operator(request)
        target = await project_service.resolve_project_office_preview_file(
            project_id,
            file_path=file_path,
            user_name=user_name,
            allow_non_member=allow_non_member,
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


async def _project_export_response(project_id: str, request: Request, *, allow_non_member: bool) -> Response:
    """导出项目文件为 zip，保留完整目录结构与空目录。"""
    try:
        _, user_name = _operator(request)
        data, filename = await project_service.export_project_zip(
            project_id,
            user_name=user_name,
            allow_non_member=allow_non_member,
        )
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"导出项目失败: project_id={project_id}",
            "导出项目失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
        )
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Content-Length": str(len(data)),
        },
    )


@public_router.get("")
async def list_authorized_projects(request: Request) -> JSONResponse:
    return await _project_list_response(request, allow_non_member=False)


@admin_router.get("")
async def list_projects(request: Request) -> JSONResponse:
    return await _project_list_response(request, allow_non_member=True)


# 必须注册在 `/{project_id}` 之前，否则会被路径参数路由吞掉
@admin_router.get("/source-specs")
async def list_project_source_specs() -> JSONResponse:
    """项目来源声明与候选列表，供后台创建项目时选择来源。"""
    try:
        data = await project_service.list_project_source_options()
        return business_response(data=data, msg="获取成功")
    except Exception as exc:
        return _unexpected_error(
            exc,
            "获取项目来源声明失败",
            "获取项目来源声明失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
        )


@public_router.get("/{project_id}")
async def get_project(project_id: str, request: Request) -> JSONResponse:
    return await _project_detail_response(project_id, request, allow_non_member=False)


@admin_router.get("/{project_id}")
async def admin_get_project(project_id: str, request: Request) -> JSONResponse:
    return await _project_detail_response(project_id, request, allow_non_member=True)


@public_router.get("/{project_id}/files")
async def list_project_files(project_id: str, request: Request) -> JSONResponse:
    return await _project_files_response(project_id, request, allow_non_member=False)


@admin_router.get("/{project_id}/files")
async def admin_list_project_files(project_id: str, request: Request) -> JSONResponse:
    return await _project_files_response(project_id, request, allow_non_member=True)


@public_router.get("/{project_id}/files/content")
async def read_project_file(project_id: str, file_path: str, request: Request) -> JSONResponse:
    return await _project_file_content_response(project_id, file_path, request, allow_non_member=False)


@admin_router.get("/{project_id}/files/content")
async def admin_read_project_file(project_id: str, file_path: str, request: Request) -> JSONResponse:
    return await _project_file_content_response(project_id, file_path, request, allow_non_member=True)


@public_router.get("/{project_id}/files/office-preview")
async def render_project_office_preview(project_id: str, file_path: str, request: Request) -> JSONResponse:
    return await _project_office_preview_response(project_id, file_path, request, allow_non_member=False)


@admin_router.get("/{project_id}/files/office-preview")
async def admin_render_project_office_preview(project_id: str, file_path: str, request: Request) -> JSONResponse:
    return await _project_office_preview_response(project_id, file_path, request, allow_non_member=True)


@public_router.get("/{project_id}/export", responses=BINARY_RESPONSES)
async def export_project(project_id: str, request: Request) -> Response:
    return await _project_export_response(project_id, request, allow_non_member=False)


@admin_router.get("/{project_id}/export", responses=BINARY_RESPONSES)
async def admin_export_project(project_id: str, request: Request) -> Response:
    return await _project_export_response(project_id, request, allow_non_member=True)


@admin_router.post("")
async def create_project(payload: ProjectCreateRequest, request: Request) -> JSONResponse:
    try:
        user_id, user_name = _operator(request)
        data = await project_service.create_project(payload, user_id=user_id, user_name=user_name)
        return business_response(data=data, msg="项目创建成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc, "创建项目失败", "创建项目失败，请稍后重试", ErrorCode.CHATDATA_PROJECT_SAVE_FAILED
        )


@admin_router.put("/{project_id}/files/content")
async def write_project_file(
    project_id: str,
    payload: ProjectFileWriteRequest,
    request: Request,
) -> JSONResponse:
    """写入单个项目文件，只影响该文件。"""
    try:
        user_id, user_name = _operator(request)
        data = await project_service.write_project_file(
            project_id,
            file_path=payload.path,
            content=payload.content,
            original_path=payload.original_path or "",
            user_id=user_id,
            user_name=user_name,
            allow_non_member=True,
        )
        return business_response(data=data, msg="文件已保存")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"写入项目文件失败: project_id={project_id} file_path={payload.path}",
            "写入项目文件失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
        )


@admin_router.delete("/{project_id}/files/content")
async def delete_project_file(project_id: str, file_path: str, request: Request) -> JSONResponse:
    """删除单个项目文件。"""
    try:
        _, user_name = _operator(request)
        await project_service.delete_project_file(
            project_id,
            file_path=file_path,
            user_name=user_name,
            allow_non_member=True,
        )
        return business_response(msg="文件已删除")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"删除项目文件失败: project_id={project_id} file_path={file_path}",
            "删除项目文件失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
        )


@admin_router.post("/{project_id}/files/directories")
async def create_project_directory(
    project_id: str,
    payload: ProjectDirectoryCreateRequest,
    request: Request,
) -> JSONResponse:
    """创建项目目录。"""
    try:
        _, user_name = _operator(request)
        data = await project_service.create_project_directory(
            project_id,
            directory_path=payload.path,
            user_name=user_name,
            allow_non_member=True,
        )
        return business_response(data=data, msg="目录已创建")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"创建项目目录失败: project_id={project_id} directory_path={payload.path}",
            "创建项目目录失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
        )


@admin_router.put("/{project_id}/files/node")
async def move_project_node(
    project_id: str,
    payload: ProjectNodeMoveRequest,
    request: Request,
) -> JSONResponse:
    """移动或重命名项目文件、目录。"""
    try:
        _, user_name = _operator(request)
        data = await project_service.move_project_node(
            project_id,
            source_path=payload.source_path,
            target_path=payload.target_path,
            user_name=user_name,
            allow_non_member=True,
        )
        return business_response(data=data, msg="项目文件或目录已移动")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"移动项目文件或目录失败: project_id={project_id} source_path={payload.source_path} target_path={payload.target_path}",
            "移动项目文件或目录失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
        )


@admin_router.delete("/{project_id}/files/directories")
async def delete_project_directory(
    project_id: str,
    directory_path: str,
    request: Request,
) -> JSONResponse:
    """递归删除项目目录。"""
    try:
        _, user_name = _operator(request)
        await project_service.delete_project_directory(
            project_id,
            directory_path=directory_path,
            user_name=user_name,
            allow_non_member=True,
        )
        return business_response(msg="目录已删除")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"删除项目目录失败: project_id={project_id} directory_path={directory_path}",
            "删除项目目录失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
        )


@admin_router.get("/{project_id}/assets/refresh")
async def preview_project_asset_refresh(project_id: str, request: Request) -> JSONResponse:
    """预览项目来源资产刷新差异（不写文件）。"""
    try:
        user_id, user_name = _operator(request)
        data = await project_service.preview_project_asset_refresh(
            project_id,
            user_id=user_id,
            user_name=user_name,
            allow_non_member=True,
        )
        return business_response(data=data, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"预览项目资产刷新失败: project_id={project_id}",
            "预览项目资产刷新失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
        )


@admin_router.post("/{project_id}/assets/refresh")
async def refresh_project_assets(
    project_id: str,
    payload: ProjectAssetRefreshRequest,
    request: Request,
) -> JSONResponse:
    """增量刷新项目来源资产；删除与人工修改覆盖必须显式确认。"""
    try:
        user_id, user_name = _operator(request)
        data = await project_service.refresh_project_assets(
            project_id,
            confirm_delete=payload.confirm_delete,
            overwrite_conflicts=payload.overwrite_conflicts,
            user_id=user_id,
            user_name=user_name,
            allow_non_member=True,
        )
        return business_response(data=data, msg="项目资产已刷新")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"刷新项目资产失败: project_id={project_id}",
            "刷新项目资产失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
        )


@admin_router.put("/{project_id}")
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
            allow_non_member=True,
        )
        return business_response(data=data, msg="项目配置已更新")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"更新项目失败: project_id={project_id}",
            "更新项目失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
        )


@admin_router.delete("/{project_id}")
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
        return _unexpected_error(
            exc,
            f"删除项目失败: project_id={project_id}",
            "删除项目失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
        )


@admin_router.get("/{project_id}/permissions")
async def list_project_permissions(project_id: str, request: Request) -> JSONResponse:
    try:
        _get_current_user(request)
        permissions = await project_service.list_project_permissions(project_id)
        return business_response(data={"permissions": permissions}, msg="获取成功")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"获取项目成员失败: project_id={project_id}",
            "获取项目成员失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_OPERATION_FAILED,
        )


@admin_router.put("/{project_id}/permissions")
async def replace_project_permissions(
    project_id: str,
    payload: ProjectPermissionsReplaceRequest,
    request: Request,
) -> JSONResponse:
    try:
        user_id, user_name = _operator(request)
        permissions = await project_service.replace_project_permissions(
            project_id,
            list(payload.permissions),
            user_id=user_id,
            user_name=user_name,
        )
        return business_response(data={"permissions": permissions}, msg="项目成员已更新")
    except project_service.ProjectError as exc:
        return _error_response(exc)
    except Exception as exc:
        return _unexpected_error(
            exc,
            f"更新项目成员失败: project_id={project_id}",
            "更新项目成员失败，请稍后重试",
            ErrorCode.CHATDATA_PROJECT_SAVE_FAILED,
        )


__all__ = ["admin_router", "public_router"]
