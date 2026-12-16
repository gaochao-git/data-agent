"""本体单测复用 ChatData 的共享单元测试夹具。

这些 autouse fixture 负责隔离模型注册表、运行期配置、设置表与数据库访问；
本体服务仍然依赖 ChatData 的公共数据源/设置能力，因此需要同一套测试隔离。
"""

from apps.chat_data_app.tests.unit.conftest import (  # noqa: F401
    _agent_runtime_ports,
    _default_agent_runtime_settings,
    _default_model_runtime,
    _default_models_registry,
    _no_db_workspace_date,
    _no_project_binding_db,
    _no_setting_table_db,
)
