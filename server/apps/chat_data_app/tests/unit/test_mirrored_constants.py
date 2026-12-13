"""跨包镜像常量守护。

业务域生产代码不得 import 内核（``test_agent_boundary.py`` 守护），只能复制字面值
并靠注释说明来源。注释级的契约不会让任何测试变红，所以这里直接比较两侧取值：
改一边不改另一边时，本文件立刻失败。

当前守护的镜像：会话虚拟路径前缀 ``/mnt/user-data``（权威源
``agent_core/workspace/workspace_path_policy.USER_DATA_VIRTUAL_ROOT``）。
"""

from __future__ import annotations

from apps.agent_app.agent_core.workspace.workspace_path_policy import USER_DATA_VIRTUAL_ROOT
from apps.agent_app.agent_service.run import user_message_suffixes
from apps.chat_data_app.mcp import tools as mcp_tools


def test_business_mirror_matches_core_virtual_root():
    """``chat_data_app/mcp/tools.py`` 的镜像值与内核权威常量一致。"""
    assert mcp_tools._USER_DATA_VIRTUAL_ROOT == USER_DATA_VIRTUAL_ROOT


def test_run_layer_mirror_matches_core_virtual_root():
    """``agent_service/run/user_message_suffixes.py`` 的镜像值与权威常量一致。"""
    assert user_message_suffixes._USER_DATA_VIRTUAL_ROOT == USER_DATA_VIRTUAL_ROOT
