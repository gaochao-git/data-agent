"""本体 API 契约测试当前复用 ChatData 的共享应用夹具。

API 测试需要同类服务 token、认证头、测试用 FastAPI app 与外部边界打桩；
运行时代码不依赖 chat_data_app，这里的复用仅限测试夹具，后续再独立拆分。
"""

from apps.chat_data_app.tests.api.conftest import (  # noqa: F401
    _default_models_registry,
    _no_db_workspace_date,
    _no_project_binding_db,
    auth_headers,
    client,
)
