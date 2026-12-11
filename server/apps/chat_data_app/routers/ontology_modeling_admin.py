"""物理源本体建模文件导入 Admin API。"""

from __future__ import annotations

from collections.abc import Mapping

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response

from ..schema import OntologyModelingApplyRequest, OntologyModelingPreviewRequest
from ..services.ontology.modeling_import_service import modeling_import_service
from . import JSON_API_RESPONSES
from .dependencies import _get_current_user

logger = get_logger(__name__)

router = APIRouter(tags=["ChatData 本体建模导入（Admin）"], responses=JSON_API_RESPONSES)


def _bundle_files(payload: OntologyModelingPreviewRequest) -> Mapping[str, str]:
    """把请求里的对象文件列表转成 path → 正文映射，供解析器按 ref 查找。"""
    return {item.path.strip(): item.content for item in payload.files}


@router.post("/admin/meta/ontology/modeling/preview")
async def preview_ontology_modeling_file(
    payload: OntologyModelingPreviewRequest,
    request: Request,
) -> JSONResponse:
    """解析建模文件并返回文件所声明数据源组内的物理表/占用/类型/关系校验预览。"""
    _get_current_user(request)
    try:
        data = await modeling_import_service.preview_async(payload.content, _bundle_files(payload))
        return business_response(data=data, msg="建模文件预览完成")
    except HTTPException:
        raise
    except ValueError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_ONTOLOGY_IMPORT_INVALID,
            status="error",
        )
    except Exception as exc:
        logger.error("预览本体建模文件失败: %s", exc, exc_info=True)
        return business_response(
            msg="预览本体建模文件失败，请稍后重试",
            code=ErrorCode.CHATDATA_ONTOLOGY_IMPORT_FAILED,
            status="error",
        )


@router.post("/admin/meta/ontology/modeling/apply")
async def apply_ontology_modeling_file(
    payload: OntologyModelingApplyRequest,
    request: Request,
) -> JSONResponse:
    """摘要锁定后事务化导入；任一对象、绑定或关系失败则整体回滚。"""
    current_user = _get_current_user(request)
    try:
        data = await modeling_import_service.apply_async(
            payload.content,
            expected_digest=payload.expected_digest,
            operator=str(current_user.user_id or ""),
            operator_name=str(current_user.username or ""),
            files=_bundle_files(payload),
        )
        return business_response(data=data, msg="本体建模文件导入成功")
    except HTTPException:
        raise
    except ValueError as exc:
        return business_response(
            msg=str(exc),
            code=ErrorCode.CHATDATA_ONTOLOGY_IMPORT_INVALID,
            status="error",
        )
    except Exception as exc:
        logger.error("应用本体建模文件失败: %s", exc, exc_info=True)
        return business_response(
            msg="应用本体建模文件失败，请查看预览问题后重试",
            code=ErrorCode.CHATDATA_ONTOLOGY_IMPORT_FAILED,
            status="error",
        )


__all__ = ["router"]
