"""本体 API 契约测试复用 ChatData 的共享应用夹具。

API 测试需要与 ChatData 相同的服务 token、认证头、测试用 FastAPI app 与
外部边界打桩；直接复用共享 conftest，避免复制一份 600 多行的夹具。
"""

from apps.chat_data_app.tests.api.conftest import (  # noqa: F401
    _default_models_registry,
    _no_db_workspace_date,
    _no_project_binding_db,
    auth_headers,
    client,
)
