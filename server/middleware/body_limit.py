"""建模导入请求体大小上限。

bundle 请求把主文件与全部对象文件放在同一个 JSON 里。单文件大小与文件数量在请求模型里已有上限，
但如果总大小只在解析阶段检查，整个请求体已经完整读入内存。这里在读取 body 之前按 Content-Length
直接拒绝，避免超大请求先把 worker 内存打满。
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from utils.error_codes import ErrorCode
from utils.response import business_response

# 与解析阶段的字符上限（10,000,000 字符）配套：中文 UTF-8 最多 3 字节，预留 JSON 转义余量
MAX_ONTOLOGY_MODELING_BODY_BYTES = 40 * 1024 * 1024
_ONTOLOGY_MODELING_PATH_SUFFIXES = ("/ontology/modeling/preview", "/ontology/modeling/apply")


class OntologyModelingBodyLimitMiddleware(BaseHTTPMiddleware):
    """只拦截建模导入的两个入口，不改变其它接口的请求体行为。"""

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.method == "POST" and request.url.path.endswith(_ONTOLOGY_MODELING_PATH_SUFFIXES):
            content_length = request.headers.get("content-length", "")
            if content_length.isdigit() and int(content_length) > MAX_ONTOLOGY_MODELING_BODY_BYTES:
                response = business_response(
                    msg=f"建模文件请求体超过 {MAX_ONTOLOGY_MODELING_BODY_BYTES // (1024 * 1024)}MB 上限",
                    code=ErrorCode.CHATDATA_ONTOLOGY_IMPORT_INVALID,
                    status="error",
                )
                response.status_code = 413
                return response
        return await call_next(request)


__all__ = ["MAX_ONTOLOGY_MODELING_BODY_BYTES", "OntologyModelingBodyLimitMiddleware"]
