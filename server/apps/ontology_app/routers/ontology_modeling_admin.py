"""本体建模文件导入 Admin API（只接受 zip bundle、只做业务建模）。"""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from apps.chat_data_app.routers import JSON_API_RESPONSES
from apps.chat_data_app.routers.dependencies import _get_current_user
from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response

from ..services.ontology.modeling_bundle_zip import extract_modeling_bundle
from ..services.ontology.modeling_import_service import modeling_import_service

logger = get_logger(__name__)

router = APIRouter(tags=["ChatData 本体建模导入（Admin）"], responses=JSON_API_RESPONSES)


def _invalid_response(exc: ValueError) -> JSONResponse:
    return business_response(msg=str(exc), code=ErrorCode.CHATDATA_ONTOLOGY_IMPORT_INVALID, status="error")


def _failed_response(message: str) -> JSONResponse:
    return business_response(msg=message, code=ErrorCode.CHATDATA_ONTOLOGY_IMPORT_FAILED, status="error")


def _ensure_zip_upload(file: UploadFile) -> None:
    """只接受 .zip 上传，避免把任意压缩包或二进制文件当建模包解析。"""
    name = str(file.filename or "").strip().lower()
    if not name.endswith(".zip"):
        raise ValueError("只支持 .zip 压缩包")


@router.post("/admin/meta/ontology/modeling/preview-zip")
async def preview_ontology_modeling_archive(
    request: Request,
    file: UploadFile = File(..., description="含主文件与对象文件的建模 zip"),
) -> JSONResponse:
    """解析建模 zip 并返回本体/对象/关系与语义校验预览；不校验数据源组与物理表。"""
    _get_current_user(request)
    try:
        _ensure_zip_upload(file)
        content, files = extract_modeling_bundle(await file.read())
        data = await modeling_import_service.preview_async(content, files)
        return business_response(data=data, msg="建模文件预览完成")
    except HTTPException:
        raise
    except ValueError as exc:
        return _invalid_response(exc)
    except Exception as exc:
        logger.error("预览本体建模压缩包失败: %s", exc, exc_info=True)
        return _failed_response("预览本体建模文件失败，请稍后重试")


@router.post("/admin/meta/ontology/modeling/apply-zip")
async def apply_ontology_modeling_archive(
    request: Request,
    expected_digest: str = Form(..., description="预览返回的摘要"),
    file: UploadFile = File(..., description="含主文件与对象文件的建模 zip"),
) -> JSONResponse:
    """摘要锁定后事务化导入；任一对象或关系失败则整体回滚。"""
    current_user = _get_current_user(request)
    try:
        _ensure_zip_upload(file)
        content, files = extract_modeling_bundle(await file.read())
        data = await modeling_import_service.apply_async(
            content,
            expected_digest=expected_digest,
            operator=str(current_user.user_id or ""),
            operator_name=str(current_user.username or ""),
            files=files,
        )
        return business_response(data=data, msg="本体建模文件导入成功")
    except HTTPException:
        raise
    except ValueError as exc:
        return _invalid_response(exc)
    except Exception as exc:
        logger.error("应用本体建模压缩包失败: %s", exc, exc_info=True)
        return _failed_response("应用本体建模文件失败，请查看预览问题后重试")


__all__ = ["router"]
