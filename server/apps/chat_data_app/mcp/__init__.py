"""项目内置 MCP 协议入口。

MCP 协议由主 FastAPI 进程直接提供，工具直接调用项目 service，不经过 HTTP 路由转发。

挂载路径固定为 ``/mcp/semantic``、``/mcp/ontology``、``/mcp/dashboard``、
``/mcp/ontology-modeling``，复用主 API 端口；插件 manifest 中的 ``url`` 需要指向这些路径。
"""
