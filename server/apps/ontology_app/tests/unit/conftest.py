"""本体单测当前复用 ChatData 的共享单元测试夹具。

这些 autouse fixture 负责隔离模型注册表、运行期配置、设置表与数据库访问；
本体生产代码已使用本应用内的数据源/设置实现，这里只是测试夹具的过渡复用，
后续可将共享夹具移到独立的测试支撑目录。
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
