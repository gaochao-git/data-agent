# Query MCP Server

ChatData 查询能力的独立 MCP 边界。该目录包含运行所需的全部代码、配置样例和依赖，
不引用其他 MCP server，也不引用 `mcp_servers` 根目录的公共代码或 `.env`。
server 只负责协议适配和可信上下文转发，不直接连接业务库，也不重复实现
DSL 编译、成员权限或语义模型校验。

## Tools

- `query_list_targets`
- `query_compile`
- `query_execute`
- `dashboard_validate`
- `semantic_model_check`

调用链：

```text
Agent -> Query MCP -> POST /internal/query/actions -> ChatData query actions
```

## Environment

见本目录 `.env.example`：

- `QUERY_MCP_HOST` / `QUERY_MCP_PORT`
- `MCP_AUTH_TOKEN`
- `QUERY_DATASOURCE_ID`：当前 Query MCP 实例绑定的数据源组 ID
- `MOCK_MEMBER_PERMISSIONS_JSON`：临时成员权限映射
- `CHAT_DATA_INTERNAL_BASE_URL`
- `CHAT_DATA_INTERNAL_SERVICE_TOKEN`
- `CHAT_DATA_INTERNAL_TIMEOUT_SECONDS`

一个 Query MCP 进程只服务一个数据源组。Agent 和项目只负责选择、绑定该插件，
不向 MCP 传递 `datasource_id`；`query_list_targets` 使用本实例配置的数据源组
列出组内授权执行成员。

## 成员权限

当前先用环境变量模拟后续权限接口：

```json
{
  "10001": ["ORG_CODE1", "ORG_CODE2"],
  "测试用户": ["ORG_CODE1"],
  "*": []
}
```

- 优先按可信 `user_id` 匹配，其次按 `user_name`，最后使用 `*`。
- `MOCK_MEMBER_PERMISSIONS_JSON` 未配置时，沿用 ChatData 后端返回的成员权限。
- 配置后，`query_list_targets` 只返回允许成员；`query_execute` 同时拒绝越权成员。
- `query_execute` 未指定成员时，自动使用当前用户允许的全部成员。
- 后续接入真实权限接口时，只替换 `permissions.py` 中的 provider 工厂。

## 安全边界（部署约束）

- `tools/call` 的 `_meta.user_id` / `user_name` 是**可信通道**：本 server 不校验身份来源，
  直接把它作为调用者身份转发给 ChatData；第三方客户端不注入时字段为空，调用会因
  「缺少可信调用者身份」被拒绝。
- ChatData 内部接口 `POST /internal/query/actions` 只校验
  `CHAT_DATA_INTERNAL_SERVICE_TOKEN`，并**以传入的 `user_id` 作为已认证用户**做后续
  授权（`list_authorized_execution_targets_async`、语义模型校验、结果归属等都使用该值）。
  因此伪造 `user_id` 等价于冒用他人身份获得其数据源组与执行成员权限。
- 入口鉴权是静态 `MCP_AUTH_TOKEN`（Bearer），成员可见性过滤是 `permissions.py` 的
  mock provider（未配置时沿用后端授权结果），两者都不构成对调用者身份的二次校验。
- 所以本 server **必须只在可信网络内可达**：同机部署把 `QUERY_MCP_HOST` 设为
  `127.0.0.1`；跨机部署用防火墙/安全组限制来源，禁止公网暴露。
  `MCP_AUTH_TOKEN` 与 `CHAT_DATA_INTERNAL_SERVICE_TOKEN` 按 `SERVICE_AUTH_TOKEN`
  同等级保密，不得下发到浏览器或终端用户。
- `.env.example` 中 `QUERY_MCP_HOST=0.0.0.0` 是便于容器/跨机联调的默认值，
  生产部署需按上述口径显式收紧监听范围。

## Lifecycle

```bash
cd mcp_servers/query_server
cp .env.example .env
python -m pip install -r requirements.txt
./start.sh
./status.sh
./restart.sh
./stop.sh
```

`start.sh` and `restart.sh` default to `python3`. Set `PYTHON_BIN` when the MCP SDK is
installed in a different interpreter:

```bash
PYTHON_BIN=/path/to/python ./start.sh
```

Runtime PID and logs live in `.run/`.

启动时只加载 `mcp_servers/query_server/.env`。

主应用安装并启用 `plugins/chatdata-query` 后，插件环境变量
`CHAT_DATA_PLUGIN_CHATDATA_QUERY_MCP_URL` 指向本 server，
`CHAT_DATA_PLUGIN_CHATDATA_QUERY_AUTH_TOKEN` 必须与这里的 `MCP_AUTH_TOKEN` 一致；
`CHAT_DATA_INTERNAL_SERVICE_TOKEN` 必须是 ChatData `SERVICE_AUTH_TOKEN` 解密后的明文。

插件将本 MCP 声明为必需依赖，不做故障静默降级：连接失败、鉴权失败或工具不完整会
直接阻断 Agent 装配，不存在内建兼容工具。
