"""知识管理独立服务入口。

只挂载 knowledge_app 的 API；不导入 agent_app / chat_data_app 的业务路由，
也不初始化 Agent Run Runtime、MCP 或对话调度。模型注册表和运行期配置通过
公共 utils 端口读取，所需适配器仅在此组合根注册。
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

from utils.common_util import load_runtime_env, merge_no_proxy  # noqa: E402
from utils.sqlite_compat import apply_sqlite_compat  # noqa: E402

_RUNTIME_ENV = load_runtime_env(_SERVER_DIR)
merge_no_proxy()
apply_sqlite_compat()

from apps.knowledge_app.routes import api_router  # noqa: E402
from middleware.api_logging import APIAccessLogMiddleware  # noqa: E402
from shutdown_config import REQUEST_DRAIN_TIMEOUT_SECONDS  # noqa: E402
from utils.database import get_engine  # noqa: E402
from utils.logger import get_logger  # noqa: E402
from utils.model_runtime import register_model_runtime  # noqa: E402
from utils.response import (  # noqa: E402
    chatdata_http_exception_handler,
    chatdata_validation_exception_handler,
)
from utils.runtime_settings import register_runtime_settings  # noqa: E402

logger = get_logger(__name__)


class _AccessConsoleHandler(logging.StreamHandler):
    """独立服务访问日志的控制台镜像 handler 标记类型。"""


def _enable_access_console_logging() -> None:
    """把结构化访问日志镜像到独立服务进程输出（与 ontology 独立入口一致）。"""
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


def _register_shared_ports() -> None:
    """组合根注册公共模型/配置端口；业务代码只依赖 utils，不导入其他 app。"""
    from apps.agent_app.agent_admin.adapters.model_runtime_adapter import ChatDataModelRuntime
    from apps.chat_data_app.services.runtime_settings_adapter import ChatDataRuntimeSettings

    register_model_runtime(ChatDataModelRuntime())
    register_runtime_settings(ChatDataRuntimeSettings())


@asynccontextmanager
async def lifespan(app: FastAPI):
    """知识服务启动/关闭生命周期：无 Agent runtime，仅模型注册表预热与 DB 收口。"""
    from apps.agent_app.agent_admin.services.llm_config import refresh_registry_cache
    from utils.database import close_database
    from utils.logger import LoggerManager, configure_third_party_loggers

    LoggerManager.ensure_async_listeners()
    configure_third_party_loggers()
    _enable_access_console_logging()
    logger.info(
        "知识服务运行环境加载完成: env=%s loaded=%s ips=%s",
        _RUNTIME_ENV.active_env,
        ",".join(_RUNTIME_ENV.loaded_files) or "-",
        ",".join(_RUNTIME_ENV.local_ips) or "-",
    )
    try:
        await refresh_registry_cache()
        yield
    finally:
        LoggerManager.stop_async_listeners()
        try:
            await close_database()
        except Exception:
            logger.warning("数据库关闭失败", exc_info=True)


_register_shared_ports()

app = FastAPI(title="data-agent-knowledge", lifespan=lifespan)
app.add_exception_handler(StarletteHTTPException, chatdata_http_exception_handler)  # type: ignore[arg-type]
app.add_exception_handler(RequestValidationError, chatdata_validation_exception_handler)  # type: ignore[arg-type]
# add_middleware 后加的在外层：CORS 必须最外层，保证异常/错误响应也带 CORS 头。
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(APIAccessLogMiddleware)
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
    ],
)
app.include_router(api_router)


@app.get("/health", include_in_schema=False)
async def health() -> dict[str, str]:
    """存活探针：只看进程是否可响应，不检查外部依赖。"""
    return {"status": "ok"}


@app.get("/ready", include_in_schema=False)
async def ready() -> JSONResponse:
    """就绪探针：检查模型注册表/设置所需业务数据库。"""
    database_healthy = True
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        database_healthy = False
        logger.error("知识服务就绪探针失败：业务数据库不可用", exc_info=True)
    if not database_healthy:
        return JSONResponse({"status": "unavailable", "database": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5003"))
    reload_enabled = os.getenv("FASTAPI_RELOAD", "").strip().lower() in {"1", "true", "yes", "y", "on"}
    target_app = "apps.knowledge_app.main:app" if reload_enabled else app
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
