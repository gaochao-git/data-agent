"""本体独立入口的隔离启动校验。

在干净的子进程中导入入口，确认 ontology_app 的运行时不再依赖
chat_data_app / agent_app，也不依赖组合根中的全局端口注册。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_SERVER_DIR = Path(__file__).resolve().parents[4]

_IMPORT_SCRIPT = """
import sys

import apps.ontology_app.main as entry
import apps.ontology_app.services.datasource.manager
import apps.ontology_app.services.datasource.table_catalog
import apps.ontology_app.services.meta.global_enum_service
import apps.ontology_app.services.query.access
import apps.ontology_app.services.query.execution
import apps.ontology_app.services.sql_run.runtime

loaded = set(sys.modules)
assert not any(name == "apps.chat_data_app" or name.startswith("apps.chat_data_app.") for name in loaded)
assert not any(name == "apps.agent_app" or name.startswith("apps.agent_app.") for name in loaded)
for module_name in (
    "utils.data_source_platform",
    "utils.global_enum_platform",
    "utils.query_execution_platform",
    "utils.query_access",
    "utils.table_catalog",
    "utils.model_runtime",
):
    assert module_name not in loaded, module_name

paths = {getattr(route, "path", "") for route in entry.app.routes}
assert "/api/chatdata/admin/meta/ontology/ontologies" in paths
assert "/mcp/ontology" in paths
assert "/mcp/ontology-modeling" in paths
print("ontology standalone import ok")
"""


def test_standalone_entry_imports_no_chat_or_agent() -> None:
    # API 测试夹具会用测试密钥覆盖 ENCRYPT_KEY / SERVICE_AUTH_TOKEN；子进程需重新从
    # conf/.env-dev 读取同一套密文与密钥，避免继承互相不匹配的测试 env。
    env = os.environ.copy()
    for name in ("ENCRYPT_KEY", "SERVICE_AUTH_TOKEN", "CHAT_DATA_HTTP_AUTH_TOKEN"):
        env.pop(name, None)
    result = subprocess.run(
        [sys.executable, "-c", _IMPORT_SCRIPT],
        cwd=_SERVER_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"stdout:\\n{result.stdout}\\nstderr:\\n{result.stderr}"
    assert "ontology standalone import ok" in result.stdout
