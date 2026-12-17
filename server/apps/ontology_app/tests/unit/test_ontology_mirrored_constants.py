"""本体业务域与 agent 内核的镜像常量守护。

本体生产代码不得反向依赖 agent_app（独立入口边界测试守护），因此镜像
``/mnt/user-data`` 前缀。注释级的契约不会让测试变红，这里直接比较两侧取值，
改一边不改另一边时立即失败。
"""

from __future__ import annotations

from apps.agent_app.agent_core.workspace.workspace_path_policy import USER_DATA_VIRTUAL_ROOT
from apps.ontology_app.mcp import tools as mcp_tools


def test_business_mirror_matches_core_virtual_root():
    """``ontology_app/mcp/tools.py`` 的镜像值与内核权威常量一致。"""
    assert mcp_tools._USER_DATA_VIRTUAL_ROOT == USER_DATA_VIRTUAL_ROOT
