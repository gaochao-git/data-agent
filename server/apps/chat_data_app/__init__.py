"""Chat Data 业务域。

路由和 Agent 注册由 server 组合根 ``bootstrap.initialize_chat_data_app``
在应用启动入口显式完成，避免业务子模块导入时反向触发 Agent 初始化并形成包级循环依赖。
"""

AGENT_ID = "chat_data"

__all__ = ["AGENT_ID"]
