"""
统一响应格式封装
提供标准的 API 响应格式，便于前后端统一处理
"""

from http import HTTPStatus
from typing import Any, Literal

from fastapi import Response
from fastapi import status as http_status
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

from utils.error_codes import ErrorCode, chatdata_http_exception_business_code, ensure_defined_error_code
from utils.logger import get_logger

logger = get_logger(__name__)


class ApiResponse(BaseModel):
    """JSON 接口统一响应包络（OpenAPI 声明用）。"""

    status: Literal["success", "error"]
    msg: str
    code: int
    data: Any | None = None


# 显式对齐 FastAPI responses 参数签名（dict[int | str, dict[str, Any]]），避免各 router 逐一报 arg-type。
JSON_API_RESPONSES: dict[int | str, dict[str, Any]] = {200: {"model": ApiResponse}}
SSE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Server-sent event stream",
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
    }
}
BINARY_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Binary file response",
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}


SAFE_INTERNAL_ERROR_MESSAGE = "后端服务异常，请稍后重试"

_INTERNAL_ERROR_MARKERS = (
    "traceback",
    "pymysql.",
    "sqlalchemy.",
    "httpx.",
    "openai.",
    "sandbox",
    "can't connect",
    "connection refused",
    "connection timed out",
    "access denied for user",
    "background on this error",
)


def safe_user_error_message(msg: Any) -> str:
    """隐藏内部异常细节，保留普通业务错误文案。"""
    text = str(msg or "")
    lowered = text.lower()
    if any(marker in lowered for marker in _INTERNAL_ERROR_MARKERS):
        return SAFE_INTERNAL_ERROR_MESSAGE
    return text


def business_response(
    data: Any = None,
    msg: str = "操作成功",
    code: int = ErrorCode.SUCCESS,
    status: str = "success",
    http_status_code: int = http_status.HTTP_200_OK,
) -> JSONResponse:
    """
    统一业务响应 (FastAPI 版本)

    Args:
        data: 返回的数据（可选）
        msg: 消息描述（默认 "操作成功"）
        code: 业务状态码（默认 2000）
        status: 状态（支持 "success" / "error"）
        http_status_code: HTTP 状态码（默认 200）

    响应格式：
        {
            "status": "success" | "error",
            "msg": "描述信息",
            "code": 状态码,
            "data": 数据（可选）
        }

    Example:
        # 成功响应
        >>> return business_response(data={"user_id": 123})

        # 错误响应
        >>> return business_response(msg="文件不存在", code=ErrorCode.CHATDATA_NOT_FOUND, status="error")
    """
    if status not in ("success", "error"):
        raise ValueError(f"status 仅支持 success/error，当前值: {status}")
    code = ensure_defined_error_code(code)
    if status == "error":
        msg = safe_user_error_message(msg)

    response = {"status": status, "msg": msg, "code": code}
    if data is not None:
        response["data"] = data

    return JSONResponse(response, status_code=http_status_code)


def error_response(
    exc: Exception,
    *,
    code: int,
    fallback: str,
    http_status_code: int = http_status.HTTP_200_OK,
) -> JSONResponse:
    """统一错误响应：业务错误透传安全文案，基础设施错误用兜底文案。

    业务错误（ValueError）由 service 主动抛出，文案本身就是给用户看的；
    其余异常（驱动/网络/文件系统）统一收敛为 fallback。原始异常由调用方
    logger.error(..., exc_info=True) 落日志，不返回给前端。
    """
    raw = str(exc or "").strip()
    msg = raw if isinstance(exc, ValueError) and raw else fallback
    return business_response(msg=msg, code=code, status="error", http_status_code=http_status_code)


def is_chatdata_request(request: Request) -> bool:
    """判断是否是 ChatData 业务接口。"""
    return request.url.path.startswith(("/api/chatdata", "/internal/query"))


async def chatdata_http_exception_handler(request: Request, exc: StarletteHTTPException) -> Response:
    """统一 ChatData HTTPException 响应格式，非 ChatData 路径走 FastAPI 默认处理。

    显式 raise 的 5xx 属于平台自身接口异常（未捕获异常由 APIAccessLogMiddleware
    这里只记录 error 日志；5xx 不写 alarm。
    """
    if exc.status_code >= 500:
        # 5xx 属于服务自身异常：保留 access 日志与下方响应，不写 alarm。
        # alarm 只留给外部依赖失败等需要值班介入的场景，避免内部 bug 刷爆告警。
        logger.error(
            "接口返回 5xx: method=%s path=%s status=%s detail=%s",
            request.method,
            request.url.path,
            exc.status_code,
            str(exc.detail or "")[:200],
        )
    if not is_chatdata_request(request):
        return await http_exception_handler(request, exc)
    return business_response(
        msg=str(exc.detail or "请求失败"),
        code=chatdata_http_exception_business_code(exc.status_code),
        status="error",
        http_status_code=exc.status_code,
    )


async def chatdata_validation_exception_handler(request: Request, exc: RequestValidationError) -> Response:
    """统一 ChatData 参数校验失败响应格式，非 ChatData 路径走 FastAPI 默认处理。"""
    if not is_chatdata_request(request):
        return await request_validation_exception_handler(request, exc)
    return business_response(
        msg="请求参数不合法",
        code=ErrorCode.CHATDATA_VALIDATION_FAILED,
        status="error",
        http_status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
    )
