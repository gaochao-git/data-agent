"""项目内置 MCP 协议入口。

MCP 协议由主 FastAPI 进程直接提供，工具直接调用项目 service，不经过 HTTP 路由转发。

挂载路径为 ``/ontology/{ontology_name}/mcp``，复用主 API 端口并按本体收口。
"""
