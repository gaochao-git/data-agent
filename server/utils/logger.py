"""
日志管理模块，提供统一的日志配置和管理功能，支持控制台输出和文件记录，自动日志轮转
日志规范：
  请求日志文件名：{app_name}_acc.log
  <log_time>|<trace_id>|[parentId]|<request_type>|<app_name>|[idc]|<ip>|<start_time>|<cost_time>|<error_code>|[ext1]|[ext2]
  报警日志文件名：{app_name}_alarm.log
  <log_time>|<trace_id>|<alarm_id>|<request_type>|<app_name>|idc|<ip>|<error_code>|<error_msg>|[ext1]|[ext2]
  应用日志文件名：{app_name}_app.log
  <log_time>|<log_level>|<thread_id>|<trace_id>|[idc]|<ip>|<filename>|<module>|<lineno>|<msg，能够打印错误堆栈>|[ext1]|[ext2]
"""

import atexit
import contextlib
import logging
import os
import queue
import sys
import time
from contextvars import ContextVar
from datetime import datetime
from logging.handlers import QueueHandler, QueueListener, TimedRotatingFileHandler, WatchedFileHandler
from typing import Any

from utils.common_util import get_active_idc, get_local_ip
from utils.log_redaction import mask_sensitive_text

DEFAULT_BACKUP_COUNT = 180  # 保留180天
request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
user_ctx: ContextVar[str | None] = ContextVar("user", default=None)
_STANDARD_LOG_RECORD_FIELDS = {
    "name",
    "msg",
    "args",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "module",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "taskName",
    "processName",
    "process",
    "message",
    "getMessage",
    "exc_info",
    "exc_text",
    "stack_info",
    "request_id",
    "user_id",
    "username",
    "user",
    "idc",
    "ip",
    "extra_fields",
}


LOCAL_IP = get_local_ip()


def _env_text(key: str, default: str) -> str:
    value = os.getenv(key)
    if value is None:
        return default
    text = value.strip()
    return text or default


def _env_bool(key: str, default: bool) -> bool:
    value = os.getenv(key)
    if value is None:
        return default
    text = value.strip().lower()
    if not text:
        return default
    return text in ("true", "1", "yes", "y", "on")


def get_current_log_level() -> str:
    """读取当前日志级别。"""
    return _env_text("LOG_LEVEL", "INFO")


def _default_log_dir() -> str:
    """默认日志目录：锚定 server/logs，不随进程 cwd 漂移。

    防止从仓库根等任意 cwd import 本模块时把日志散落到 <cwd>/logs。
    显式设置 LOG_DIR 时行为不受影响（绝对路径原样、相对路径按 cwd 解析）。
    """
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")


def get_log_async_mode() -> bool:
    """是否使用 QueueHandler/QueueListener 异步写日志（默认关闭，避免改变现有语义）。"""
    return _env_bool("LOG_ASYNC", False)


def get_log_async_queue_size() -> int:
    """异步日志队列上限，防止日志突发无界占用内存。"""
    raw = _env_text("LOG_ASYNC_QUEUE_SIZE", "10000")
    try:
        size = int(raw)
    except ValueError:
        return 10000
    return max(100, size)


def get_log_rotation_mode() -> str:
    """读取日志轮转方式。

    builtin：应用内 TimedRotatingFileHandler（单进程/开发默认，向后兼容）。
    external：应用不轮转，使用 WatchedFileHandler 跟随外部 logrotate；多 worker
    生产环境必须用此模式，避免多个进程同时 rename 造成日志丢失/错位。
    """
    mode = _env_text("LOG_ROTATION_MODE", "builtin").strip().lower()
    return mode if mode in ("builtin", "external") else "builtin"


def get_current_log_dir() -> str:
    """读取当前日志目录；未设置 LOG_DIR 时锚定 server/logs。"""
    return _env_text("LOG_DIR", "") or _default_log_dir()


def get_current_log_file() -> str:
    """读取当前日志文件名。"""
    return _build_log_file_name("app")


def _get_log_file_prefix() -> str:
    return get_current_log_app_name().strip() or "data-agent"


def _build_log_file_name(suffix: str) -> str:
    return f"{_get_log_file_prefix()}_{suffix}.log"


def get_current_access_log_file() -> str:
    """读取访问日志文件名。"""
    return _build_log_file_name("acc")


def get_current_alarm_log_file() -> str:
    """读取告警日志文件名。"""
    return _build_log_file_name("alarm")


def get_current_console_output() -> bool:
    """读取是否输出控制台日志。"""
    return _env_bool("LOG_CONSOLE", True)


def get_current_log_app_name() -> str:
    """读取日志中的应用名。"""
    return _env_text("LOG_APP_NAME", "data-agent")


def get_current_log_idc() -> str:
    """读取日志 IDC 标识。"""
    return get_active_idc()


def resolve_log_path(path: str) -> str:
    """将日志路径规范为绝对路径；空值锚定 server/logs（不随 cwd 漂移）。"""
    raw = str(path or "").strip()
    if not raw:
        return _default_log_dir()
    if os.path.isabs(raw):
        return raw
    return os.path.abspath(raw)


def build_log_user(user_id: str | None = None, username: str | None = None) -> str:
    """构造日志中的统一用户标识。"""
    normalized_user_id = str(user_id or "").strip()
    normalized_username = str(username or "").strip()
    if normalized_user_id and normalized_username and normalized_user_id != normalized_username:
        return f"{normalized_user_id}-{normalized_username}"
    return normalized_user_id or normalized_username


def set_log_context(
    request_id: str | None = None, user_id: str | None = None, username: str | None = None, user: str | None = None
) -> None:
    """设置当前请求日志上下文。"""
    if request_id:
        request_id_ctx.set(str(request_id))
    log_user = str(user or "").strip() or build_log_user(user_id, username)
    if log_user:
        user_ctx.set(log_user)


def clear_log_context() -> None:
    """清理当前请求日志上下文。"""
    request_id_ctx.set(None)
    user_ctx.set(None)


def _format_log_time(created: float) -> str:
    return datetime.fromtimestamp(created).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _clean_log_part(value: object, default: str = "-") -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        return default
    return text.replace("|", "/").replace("\r", "\\r").replace("\n", "\\n")


def _collect_record_extra_fields(record: logging.LogRecord) -> dict[str, object]:
    extra_fields = {
        str(key): value
        for key, value in record.__dict__.items()
        if key not in _STANDARD_LOG_RECORD_FIELDS and not str(key).startswith("_")
    }
    configured_extra = getattr(record, "extra_fields", None)
    if isinstance(configured_extra, dict):
        extra_fields.update({str(key): value for key, value in configured_extra.items() if str(key).strip()})
    return extra_fields


def _append_message_parts(message: str, user: object, extra_fields: dict[str, object]) -> str:
    parts = [message]
    if user:
        parts.append(f"user={user}")
    if extra_fields:
        parts.append(", ".join(f"{key}={value}" for key, value in extra_fields.items()))
    return " | ".join(parts)


class _BoundedQueueHandler(QueueHandler):
    """有界队列 handler：队列满时丢弃并限频告警，避免阻塞业务线程。"""

    def __init__(self, log_queue: queue.Queue) -> None:
        super().__init__(log_queue)
        self._dropped = 0
        self._last_warn = 0.0

    def enqueue(self, record: logging.LogRecord) -> None:
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            self._dropped += 1
            now = time.monotonic()
            if now - self._last_warn >= 60:
                self._last_warn = now
                sys.stderr.write(
                    f"[logging] LOG_ASYNC 队列已满，最近丢弃 {self._dropped} 条日志；"
                    "请调大 LOG_ASYNC_QUEUE_SIZE 或降低日志量\n"
                )
                self._dropped = 0


class LogContextFilter(logging.Filter):
    """在调用线程把 trace/user 固化到 record 上。

    异步模式下 formatter 在 QueueListener 线程执行，ContextVar 不跨线程；不固化
    会丢失 trace_id/user。同步模式同样受益：record 字段与 formatter 取值一致。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = request_id_ctx.get() or "-"
        if not getattr(record, "user", None):
            record.user = user_ctx.get() or ""
        return True


class PipeLogFormatter(logging.Formatter):
    """应用日志管道分隔格式。"""

    def format(self, record: logging.LogRecord) -> str:
        log_time = _format_log_time(record.created)
        trace_id = getattr(record, "request_id", None) or request_id_ctx.get() or "-"
        user = (
            getattr(record, "user", None)
            or build_log_user(getattr(record, "user_id", None), getattr(record, "username", None))
            or user_ctx.get()
            or ""
        )
        idc = getattr(record, "idc", None) or get_current_log_idc()
        ip = getattr(record, "ip", None) or LOCAL_IP
        message = record.getMessage()
        if record.exc_info:
            message = f"{message}\n{self.formatException(record.exc_info)}"
        message = _append_message_parts(message, user, _collect_record_extra_fields(record))
        # app 日志统一脱敏：业务日志可能带用户输入/异常字符串中的手机号、证件号等
        message = mask_sensitive_text(message)

        return "|".join(
            [
                log_time,
                record.levelname,
                str(record.thread),
                str(trace_id),
                str(idc),
                str(ip),
                record.filename,
                record.module,
                str(record.lineno),
                message,
            ]
        )


class AccessLogFormatter(logging.Formatter):
    """访问日志管道分隔格式。"""

    def format(self, record: logging.LogRecord) -> str:
        trace_id = getattr(record, "request_id", None) or request_id_ctx.get() or "-"
        fields = [
            _format_log_time(record.created),
            trace_id,
            getattr(record, "parent_id", "-"),
            getattr(record, "request_type", "HTTP"),
            getattr(record, "app_name", get_current_log_app_name()),
            getattr(record, "idc", get_current_log_idc()),
            getattr(record, "ip", LOCAL_IP),
            getattr(record, "start_time", "-"),
            getattr(record, "cost_time", "-"),
            getattr(record, "error_code", "0"),
            getattr(record, "ext1", "-"),
            getattr(record, "ext2", record.getMessage()),
        ]
        return "|".join(_clean_log_part(field) for field in fields)


class AlarmLogFormatter(logging.Formatter):
    """告警日志管道分隔格式。

    当前报警规则：
    - 报警只记录需要外部值班关注的失败，普通降级、可自动切换恢复的场景写 app warning。
    - 业务库/checkpoint 启动探测全部节点不可用时写 alarm；运行中当前节点失败但能切换时只写 app warning。
    - 查询数据源连接失败、高危 SQL 拦截、外部接口调用异常、大模型连接异常、大模型首 token 超时写 alarm；服务自身 5xx/未捕获异常只写 app/access 日志。
    - 当前 alarm_id 类型（细分原因一律落在 error_code）：
      DATABASE_CONNECTION_FAILED（CHATDATA_DB_CONNECTION_FAILED /
        CHECKPOINT_DB_CONNECTION_FAILED / QUERY_DATASOURCE_CONNECTION_FAILED）
      DANGEROUS_SQL_BLOCKED（MULTI_STATEMENT_BLOCKED / SQL_TYPE_NOT_ALLOWED）
      API_CALL_EXCEPTION（EXTERNAL_API_CALL_FAILED）
      LLM_EXCEPTION（LLM_CONNECTION_FAILED / LLM_FIRST_TOKEN_TIMEOUT）
    - 业务侧不做 TTL 聚合去重，报警平台负责收敛；代码只对同一个 LLM 连接异常对象做一次性标记，避免冒泡多层重复写同类 alarm。
    - ext1/ext2 由 utils.alarm 统一格式化为扁平 key=value 文本，不输出 JSON，便于报警平台检索。
    """

    def format(self, record: logging.LogRecord) -> str:
        trace_id = getattr(record, "request_id", None) or request_id_ctx.get() or "-"
        fields = [
            _format_log_time(record.created),
            trace_id,
            getattr(record, "alarm_id", "-"),
            getattr(record, "request_type", "ALARM"),
            getattr(record, "app_name", get_current_log_app_name()),
            getattr(record, "idc", get_current_log_idc()),
            getattr(record, "ip", LOCAL_IP),
            getattr(record, "error_code", "500"),
            mask_sensitive_text(record.getMessage()),
            mask_sensitive_text(str(getattr(record, "ext1", "-"))),
            mask_sensitive_text(str(getattr(record, "ext2", "-"))),
        ]
        return "|".join(_clean_log_part(field) for field in fields)


class LoggerManager:
    """日志管理器"""

    _loggers: dict[str, Any] = {}  # 缓存已创建的 logger
    _file_handler = None  # 全局唯一的文件 handler
    _file_handler_key = None  # 当前文件 handler 对应的配置
    _access_logger = None  # 访问日志 logger
    _access_file_handler = None  # 全局唯一的访问日志文件 handler
    _access_file_handler_key = None  # 当前访问日志文件 handler 对应的配置
    _alarm_logger = None  # 告警日志 logger
    _alarm_file_handler = None  # 全局唯一的告警日志文件 handler
    _alarm_file_handler_key = None  # 当前告警日志文件 handler 对应的配置
    _console_handler = None  # 全局唯一的控制台 handler
    _formatter = None  # 全局唯一的格式化器
    _access_formatter = None  # 全局唯一的访问日志格式化器
    _alarm_formatter = None  # 全局唯一的告警日志格式化器
    _async_listeners: dict[str, Any] = {}  # category -> (QueueListener|None, QueueHandler)
    _async_listener_handlers: dict[str, list[logging.Handler]] = {}  # category -> 原始 handler 列表

    @classmethod
    def _get_formatter(cls) -> logging.Formatter:
        """获取全局唯一的格式化器"""
        if cls._formatter is None:
            cls._formatter = PipeLogFormatter()
        return cls._formatter

    @classmethod
    def _get_access_formatter(cls) -> logging.Formatter:
        """获取全局唯一的访问日志格式化器。"""
        if cls._access_formatter is None:
            cls._access_formatter = AccessLogFormatter()
        return cls._access_formatter

    @classmethod
    def _get_alarm_formatter(cls) -> logging.Formatter:
        """获取全局唯一的告警日志格式化器。"""
        if cls._alarm_formatter is None:
            cls._alarm_formatter = AlarmLogFormatter()
        return cls._alarm_formatter

    @classmethod
    def _build_file_handler(
        cls, log_dir: str, log_file_name: str, backup_count: int
    ) -> TimedRotatingFileHandler | WatchedFileHandler:
        """按当前配置创建文件 handler。

        - builtin：应用内按天轮转（单进程/开发）
        - external：WatchedFileHandler + 外部 logrotate（多 worker 生产）
        两种模式文件路径、文件名、编码、格式化完全一致，只切换轮转责任方。
        """
        resolved_dir = resolve_log_path(log_dir)
        os.makedirs(resolved_dir, exist_ok=True)
        log_file = os.path.join(resolved_dir, log_file_name)
        if get_log_rotation_mode() == "external":
            file_handler: TimedRotatingFileHandler | WatchedFileHandler = WatchedFileHandler(
                log_file,
                encoding="utf-8",
            )
        else:
            file_handler = TimedRotatingFileHandler(
                log_file,
                when="midnight",
                interval=1,
                backupCount=backup_count,
                encoding="utf-8",
                utc=False,
            )
            file_handler.suffix = "%Y-%m-%d"
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(cls._get_formatter())
        return file_handler

    @classmethod
    def _get_file_handler(
        cls, log_dir: str, log_file_name: str, backup_count: int
    ) -> TimedRotatingFileHandler | WatchedFileHandler:
        """
        获取全局唯一的文件 handler

        所有 logger 共享同一个 FileHandler，确保日志切割正常工作。
        若环境变量中的日志路径配置发生变化，则重新创建 handler。
        """
        resolved_dir = resolve_log_path(log_dir)
        handler_key = (
            resolved_dir,
            str(log_file_name or "").strip() or get_current_log_file(),
            int(backup_count),
            get_log_rotation_mode(),
        )
        if cls._file_handler is not None and cls._file_handler_key == handler_key:
            return cls._file_handler
        if cls._file_handler is not None:
            # logger 自身再打日志有递归风险,且下方会立即创建新 handler,关闭失败不影响后续写入,故静默
            with contextlib.suppress(Exception):
                cls._file_handler.close()
        cls._file_handler = cls._build_file_handler(handler_key[0], handler_key[1], handler_key[2])
        cls._file_handler_key = handler_key
        return cls._file_handler

    @classmethod
    def _build_access_file_handler(
        cls, log_dir: str, log_file_name: str, backup_count: int
    ) -> TimedRotatingFileHandler | WatchedFileHandler:
        """按当前配置创建访问日志文件 handler。"""
        handler = cls._build_file_handler(log_dir, log_file_name, backup_count)
        handler.setFormatter(cls._get_access_formatter())
        return handler

    @classmethod
    def _get_access_file_handler(
        cls, log_dir: str, log_file_name: str, backup_count: int
    ) -> TimedRotatingFileHandler | WatchedFileHandler:
        """获取全局唯一的访问日志文件 handler。"""
        resolved_dir = resolve_log_path(log_dir)
        handler_key = (
            resolved_dir,
            str(log_file_name or "").strip() or get_current_access_log_file(),
            int(backup_count),
            get_log_rotation_mode(),
        )
        if cls._access_file_handler is not None and cls._access_file_handler_key == handler_key:
            return cls._access_file_handler
        if cls._access_file_handler is not None:
            # logger 自身再打日志有递归风险,且下方会立即创建新 handler,关闭失败不影响后续写入,故静默
            with contextlib.suppress(Exception):
                cls._access_file_handler.close()
        cls._access_file_handler = cls._build_access_file_handler(handler_key[0], handler_key[1], handler_key[2])
        cls._access_file_handler_key = handler_key
        return cls._access_file_handler

    @classmethod
    def _build_alarm_file_handler(
        cls, log_dir: str, log_file_name: str, backup_count: int
    ) -> TimedRotatingFileHandler | WatchedFileHandler:
        """按当前配置创建告警日志文件 handler。"""
        handler = cls._build_file_handler(log_dir, log_file_name, backup_count)
        handler.setFormatter(cls._get_alarm_formatter())
        return handler

    @classmethod
    def _get_alarm_file_handler(
        cls, log_dir: str, log_file_name: str, backup_count: int
    ) -> TimedRotatingFileHandler | WatchedFileHandler:
        """获取全局唯一的告警日志文件 handler。"""
        resolved_dir = resolve_log_path(log_dir)
        handler_key = (
            resolved_dir,
            str(log_file_name or "").strip() or get_current_alarm_log_file(),
            int(backup_count),
            get_log_rotation_mode(),
        )
        if cls._alarm_file_handler is not None and cls._alarm_file_handler_key == handler_key:
            return cls._alarm_file_handler
        if cls._alarm_file_handler is not None:
            # logger 自身再打日志有递归风险,且下方会立即创建新 handler,关闭失败不影响后续写入,故静默
            with contextlib.suppress(Exception):
                cls._alarm_file_handler.close()
        cls._alarm_file_handler = cls._build_alarm_file_handler(handler_key[0], handler_key[1], handler_key[2])
        cls._alarm_file_handler_key = handler_key
        return cls._alarm_file_handler

    @classmethod
    def _get_console_handler(cls) -> logging.StreamHandler:
        """
        获取全局唯一的控制台 handler

        所有 logger 共享同一个 ConsoleHandler
        """
        if cls._console_handler is None:
            console_handler = logging.StreamHandler()
            console_handler.setLevel(logging.DEBUG)
            console_handler.setFormatter(cls._get_formatter())
            cls._console_handler = console_handler

        return cls._console_handler

    @classmethod
    def _attach_handlers(cls, logger: logging.Logger, category: str, handlers: list[logging.Handler]) -> None:
        """按 LOG_ASYNC 决定直接挂 handler 还是经 QueueHandler 异步写。"""
        if not get_log_async_mode():
            for handler in handlers:
                logger.addHandler(handler)
            return
        cached = cls._async_listeners.get(category)
        if cached is None:
            log_queue: queue.Queue = queue.Queue(maxsize=get_log_async_queue_size())
            queue_handler = _BoundedQueueHandler(log_queue)
            queue_handler.setLevel(logging.DEBUG)
            listener = QueueListener(log_queue, *handlers, respect_handler_level=True)
            listener.start()

            def _stop_listener() -> None:
                with contextlib.suppress(Exception):
                    listener.stop()

            atexit.register(_stop_listener)
            cls._async_listeners[category] = (listener, queue_handler)
            cls._async_listener_handlers[category] = list(handlers)
        elif cached[0] is None:
            # 上一次 stop_async_listeners 停过 listener：复用原队列/handler 重新起线程，
            # 进程内重启（reload/测试）时已有 logger 的 QueueHandler 继续可用。
            stored_handlers = cls._async_listener_handlers.get(category, list(handlers))
            listener = QueueListener(cached[1].queue, *stored_handlers, respect_handler_level=True)
            listener.start()
            cls._async_listeners[category] = (listener, cached[1])
        logger.addHandler(cls._async_listeners[category][1])

    @classmethod
    def get_logger(
        cls,
        name: str,
        log_level: str = "INFO",
        log_dir: str = "logs",
        log_file_name: str = "",
        backup_count: int = DEFAULT_BACKUP_COUNT,
        console_output: bool = True,
        file_output: bool = True,
    ) -> logging.Logger:
        """
        获取或创建 logger

        Args:
            name: logger 名称（通常使用 __name__）
            log_level: 日志级别（DEBUG, INFO, WARNING, ERROR, CRITICAL）
            log_dir: 日志文件目录
            log_file_name: 日志文件名
            backup_count: 保留的日志文件数量（天数）
            console_output: 是否输出到控制台
            file_output: 是否输出到文件

        Returns:
            logging.Logger: 配置好的 logger 实例
        """
        if name in cls._loggers:
            return cls._loggers[name]

        logger = logging.getLogger(name)
        logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
        logger.propagate = False

        if logger.handlers:
            cls._loggers[name] = logger
            return logger

        logger.addFilter(LogContextFilter())
        handlers: list[logging.Handler] = []
        if console_output:
            handlers.append(cls._get_console_handler())
        if file_output:
            handlers.append(cls._get_file_handler(log_dir, log_file_name, backup_count))
        cls._attach_handlers(logger, "app", handlers)

        cls._loggers[name] = logger
        return logger

    @classmethod
    def get_access_logger(
        cls,
        name: str = "access",
        log_level: str = "INFO",
        log_dir: str = "logs",
        log_file_name: str = "",
        backup_count: int = DEFAULT_BACKUP_COUNT,
    ) -> logging.Logger:
        """获取访问日志 logger。"""
        if cls._access_logger is not None:
            return cls._access_logger

        logger = logging.getLogger(name)
        logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
        logger.propagate = False
        logger.handlers.clear()
        logger.addFilter(LogContextFilter())
        cls._attach_handlers(logger, "access", [cls._get_access_file_handler(log_dir, log_file_name, backup_count)])
        cls._access_logger = logger
        return logger

    @classmethod
    def get_alarm_logger(
        cls,
        name: str = "alarm",
        log_level: str = "WARNING",
        log_dir: str = "logs",
        log_file_name: str = "",
        backup_count: int = DEFAULT_BACKUP_COUNT,
    ) -> logging.Logger:
        """获取告警日志 logger。"""
        if cls._alarm_logger is not None:
            return cls._alarm_logger

        logger = logging.getLogger(name)
        logger.setLevel(getattr(logging, log_level.upper(), logging.WARNING))
        logger.propagate = False
        logger.handlers.clear()
        logger.addFilter(LogContextFilter())
        cls._attach_handlers(logger, "alarm", [cls._get_alarm_file_handler(log_dir, log_file_name, backup_count)])
        cls._alarm_logger = logger
        return logger

    @classmethod
    def ensure_async_listeners(cls) -> None:
        """进程内重启时恢复被停止的 QueueListener，复用原队列与 handler。"""
        for category, (listener, handler) in list(cls._async_listeners.items()):
            if listener is not None:
                continue
            stored_handlers = cls._async_listener_handlers.get(category, [])
            new_listener = QueueListener(handler.queue, *stored_handlers, respect_handler_level=True)
            new_listener.start()
            cls._async_listeners[category] = (new_listener, handler)

    @classmethod
    def stop_async_listeners(cls) -> None:
        """优雅退出时停止 QueueListener，尽量把队列里的日志刷到文件。"""
        for category, (listener, handler) in list(cls._async_listeners.items()):
            if listener is None:
                continue
            with contextlib.suppress(Exception):
                listener.stop()
            cls._async_listeners[category] = (None, handler)

    @classmethod
    def set_level(cls, name: str, level: str):
        """
        设置指定 logger 的日志级别

        Args:
            name: logger 名称
            level: 日志级别（DEBUG, INFO, WARNING, ERROR, CRITICAL）
        """
        if name in cls._loggers:
            logger = cls._loggers[name]
            logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    @classmethod
    def set_global_level(cls, level: str):
        """
        设置所有 logger 的日志级别

        Args:
            level: 日志级别（DEBUG, INFO, WARNING, ERROR, CRITICAL）
        """
        log_level = getattr(logging, level.upper(), logging.INFO)
        for logger in cls._loggers.values():
            logger.setLevel(log_level)


_THIRD_PARTY_LOGGER_LEVELS = {
    "uvicorn": logging.INFO,
    "uvicorn.error": logging.INFO,
    "httpx": logging.WARNING,
    "aiomysql": logging.WARNING,
    # MCP SDK 的 server/transport 日志都挂在 mcp.* 命名空间下；
    # 内置 MCP 与独立 server 共用该接管，避免出现 SDK 自带的 Rich 格式。
    "mcp": logging.INFO,
}
_third_party_configured = False


def configure_third_party_loggers() -> None:
    """把 uvicorn/httpx/aiomysql/mcp 等库日志接入统一文件/格式/脱敏。

    只接管白名单，避免 sqlalchemy/httpx 逐请求日志刷屏；gunicorn master 进程日志
    早于应用启动，仍由 gunicorn 自己输出，这里只管 worker 内应用可见的库 logger。
    MCP SDK 自带 RichHandler，接管时一并清除，保证内置 MCP 与项目日志格式一致。
    """
    global _third_party_configured
    if _third_party_configured:
        return

    handlers: list[logging.Handler] = [
        LoggerManager._get_file_handler(
            get_current_log_dir(),
            get_current_log_file(),
            DEFAULT_BACKUP_COUNT,
        )
    ]
    if get_current_console_output():
        handlers.append(LoggerManager._get_console_handler())

    # MCP SDK 在 MCPServer 初始化时用 logging.basicConfig 给 root 装 RichHandler；
    # 这里移除，防止同一进程出现「项目管道格式 + Rich 格式」两套日志。
    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        if type(handler).__module__.split(".", 1)[0] == "rich":
            root_logger.removeHandler(handler)

    for name, level in _THIRD_PARTY_LOGGER_LEVELS.items():
        lib_logger = logging.getLogger(name)
        lib_logger.handlers.clear()
        lib_logger.setLevel(level)
        lib_logger.propagate = False
        lib_logger.addFilter(LogContextFilter())
        LoggerManager._attach_handlers(lib_logger, "app", handlers)

    # HTTP 访问日志由 APIAccessLogMiddleware 统一记录，避免 uvicorn 再写一份
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.propagate = False
    access_logger.setLevel(logging.WARNING)

    _third_party_configured = True


def get_logger(name: str, log_level: str | None = None, console_output: bool | None = None) -> logging.Logger:
    """
    获取 logger 的便捷函数

    Args:
        name: logger 名称（建议使用 __name__）
        log_level: 日志级别（可选，默认从环境变量 LOG_LEVEL 读取）
        console_output: 是否输出到控制台（可选，默认从环境变量 LOG_CONSOLE 读取）

    Returns:
        logging.Logger: 配置好的 logger 实例
    """
    level = log_level or get_current_log_level()
    console = console_output if console_output is not None else get_current_console_output()

    return LoggerManager.get_logger(
        name=name,
        log_level=level,
        log_dir=get_current_log_dir(),
        log_file_name=get_current_log_file(),
        backup_count=DEFAULT_BACKUP_COUNT,
        console_output=console,
    )


def get_access_logger(name: str = "access", log_level: str | None = None) -> logging.Logger:
    """获取访问日志 logger。"""
    return LoggerManager.get_access_logger(
        name=name,
        log_level=log_level or "INFO",
        log_dir=get_current_log_dir(),
        log_file_name=get_current_access_log_file(),
        backup_count=DEFAULT_BACKUP_COUNT,
    )


def get_alarm_logger(name: str = "alarm", log_level: str | None = None) -> logging.Logger:
    """获取告警日志 logger。"""
    return LoggerManager.get_alarm_logger(
        name=name,
        log_level=log_level or "WARNING",
        log_dir=get_current_log_dir(),
        log_file_name=get_current_alarm_log_file(),
        backup_count=DEFAULT_BACKUP_COUNT,
    )


__all__ = [
    "get_logger",
    "get_access_logger",
    "get_alarm_logger",
    "get_log_rotation_mode",
    "get_log_async_mode",
    "get_log_async_queue_size",
    "configure_third_party_loggers",
    "get_current_log_dir",
    "get_current_log_file",
    "get_current_access_log_file",
    "get_current_alarm_log_file",
    "get_current_log_app_name",
    "get_current_log_idc",
    "resolve_log_path",
    "set_log_context",
    "clear_log_context",
]
