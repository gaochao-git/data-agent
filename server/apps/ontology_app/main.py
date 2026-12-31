"""本体独立服务入口。

仅挂载 ontology_app 的 API 与 MCP；不导入 agent_app / chat_data_app，也不依赖
server/bootstrap 中的全局 provider 注册。数据源、枚举和查询运行时均使用
ontology_app 内自己的实现。
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

_SERVER_DIR = Path(__file__).resolve().parents[2]
if str(_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVER_DIR))

from utils.common_util import load_runtime_env, merge_no_proxy
from utils.sqlite_compat import apply_sqlite_compat

_RUNTIME_ENV = load_runtime_env(_SERVER_DIR)
merge_no_proxy()
apply_sqlite_compat()

from apps.ontology_app.mcp.mount import is_mcp_request_path, mcp_lifespan, mount_mcp_servers  # noqa: E402
from apps.ontology_app.routes import router as ontology_router  # noqa: E402
from middleware.api_logging import APIAccessLogMiddleware  # noqa: E402
from middleware.body_limit import OntologyModelingBodyLimitMiddleware  # noqa: E402
from shutdown_config import REQUEST_DRAIN_TIMEOUT_SECONDS  # noqa: E402
from utils.database import get_engine  # noqa: E402
from utils.logger import get_logger  # noqa: E402
from utils.response import (  # noqa: E402
    chatdata_http_exception_handler,
    chatdata_validation_exception_handler,
)

logger = get_logger(__name__)


class _AccessConsoleHandler(logging.StreamHandler):
    """独立服务访问日志的控制台镜像 handler 标记类型。"""


def _enable_access_console_logging() -> None:
    """将结构化访问日志同时镜像到独立服务的进程输出。

    项目统一关闭 uvicorn.access，改由 APIAccessLogMiddleware 写访问日志文件；
    独立服务需要在本进程日志中直接看到请求记录，因此额外挂一个控制台 handler。
    """
    from utils.logger import AccessLogFormatter, get_current_console_output

    access_logger = logging.getLogger("access")
    if any(isinstance(handler, _AccessConsoleHandler) for handler in access_logger.handlers):
        return
    if not get_current_console_output():
        return
    console_handler = _AccessConsoleHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(AccessLogFormatter())
    access_logger.addHandler(console_handler)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """本体服务的启动、关闭与 MCP 生命周期。"""
    from apps.ontology_app.services.sql_run.runtime import interrupt_stale_query_tasks
    from utils.database import close_database
    from utils.logger import LoggerManager, configure_third_party_loggers

    LoggerManager.ensure_async_listeners()
    configure_third_party_loggers()
    _enable_access_console_logging()
    logger.info(
        "本体服务运行环境加载完成: env=%s loaded=%s ips=%s",
        _RUNTIME_ENV.active_env,
        ",".join(_RUNTIME_ENV.loaded_files) or "-",
        ",".join(_RUNTIME_ENV.local_ips) or "-",
    )
    async with mcp_lifespan():
        try:
            try:
                await interrupt_stale_query_tasks()
            except Exception:
                logger.error(
                    "本体服务启动对账失败：查询任务状态无法收口；"
                    "请检查 chat_data_query_task/query_execution 表与数据库连接",
                    exc_info=True,
                )
                raise
            yield
        finally:
            LoggerManager.stop_async_listeners()
            try:
                await close_database()
            except Exception:
                logger.warning("数据库关闭失败", exc_info=True)


def _env_flag(key: str, default: bool = True) -> bool:
    """解析 boolean-like 环境变量。"""
    value = os.getenv(key)
    if value is None:
        return default
    trimmed = value.strip()
    if not trimmed:
        return default
    return trimmed.lower() in {"1", "true", "yes", "y", "on"}


class _MCPGZipMiddleware(GZipMiddleware):
    """MCP 可能返回流式响应，跳过压缩避免 GZip 缓冲导致响应挂起。"""

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and is_mcp_request_path(str(scope.get("path") or "")):
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


app = FastAPI(title="data-agent-ontology", lifespan=lifespan)
app.add_exception_handler(StarletteHTTPException, chatdata_http_exception_handler)  # type: ignore[arg-type]
app.add_exception_handler(RequestValidationError, chatdata_validation_exception_handler)  # type: ignore[arg-type]
# add_middleware 后加的在外层：CORS 必须最外层，保证异常/错误响应也带 CORS 头。
app.add_middleware(_MCPGZipMiddleware, minimum_size=1000)
app.add_middleware(APIAccessLogMiddleware)
app.add_middleware(OntologyModelingBodyLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    allow_headers=[
        "Content-Type",
        "Authorization",
        "X-Service-Token",
        "X-User-Id",
        "X-Username",
        "Last-Event-ID",
        "Mcp-Protocol-Version",
        "Mcp-Method",
        "Mcp-Name",
        "Mcp-Session-Id",
    ],
    expose_headers=["X-ChatData-Resume-Event-Id"],
)
app.include_router(ontology_router)
mount_mcp_servers(app)


@app.get("/health", include_in_schema=False)
async def health() -> dict[str, str]:
    """存活探针：只看进程是否可响应，不检查外部依赖。"""
    return {"status": "ok"}


@app.get("/ready", include_in_schema=False)
async def ready() -> JSONResponse:
    """就绪探针：只检查本体查询依赖的业务数据库。"""
    database_healthy = True
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        database_healthy = False
        logger.error("就绪探针失败：业务数据库不可用", exc_info=True)
    if not database_healthy:
        return JSONResponse({"status": "unavailable", "database": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5001"))
    reload_enabled = _env_flag("FASTAPI_RELOAD", False)
    target_app = "apps.ontology_app.main:app" if reload_enabled else app
    logger.info("[startup] host=0.0.0.0 port=%s reload=%s", port, reload_enabled)
    uvicorn.run(
        target_app,
        host="0.0.0.0",
        port=port,
        reload=reload_enabled,
        access_log=False,
        log_level="warning",
        timeout_graceful_shutdown=REQUEST_DRAIN_TIMEOUT_SECONDS,
    )
