# Query MCP Server

ChatData 查询能力的独立 MCP 边界。该目录包含运行所需的全部代码、配置样例和依赖，
不引用其他 MCP server，也不引用 `mcp_servers` 根目录的公共代码或 `.env`。
server 只负责协议适配和可信上下文转发，不直接连接业务库，也不重复实现
DSL 编译、成员权限或语义模型校验。

## Tools

- `query_list_targets`
- `query_compile`
- `query_execute`
- 本体只读工具（`QUERY_MCP_ONTOLOGY_ONLY=1` 时注册）：
  `help` / `catalog` / `relations` / `object_detail` / `object_dsl` / `targets` / `list_action_types`，
  工具策略由 `plugins/chatdata-ontology` 声明（默认独立端口 3007 + audience `chatdata_ontology`，
  避免与语义查询实例的 JWT audience 冲突）。

调用链：

```text
Agent -> Query MCP -> POST /internal/query/actions -> ChatData query actions
```

## Environment

见本目录 `.env.example`：

- `QUERY_MCP_HOST` / `QUERY_MCP_PORT`
- `MCP_IDENTITY_PUBLIC_KEY` 或 `MCP_IDENTITY_PUBLIC_KEY_FILE`：RS256 验签公钥
- `MCP_IDENTITY_AUDIENCE`：JWT audience 校验值，必须等于插件 manifest 中该 server 的 `id`
- `QUERY_DATASOURCE_ID`：当前 Query MCP 实例绑定的数据源组 ID
- `QUERY_MCP_ONTOLOGY_ONLY`：本体专用实例置 `1`，只注册上述本体只读工具，
  不暴露依赖 `semantic_config_id` 的 `query_compile` / `query_execute`
- `MOCK_MEMBER_PERMISSIONS_JSON`：临时成员权限映射
- `CHAT_DATA_INTERNAL_BASE_URL`
- `CHAT_DATA_INTERNAL_SERVICE_TOKEN`
- `CHAT_DATA_INTERNAL_TIMEOUT_SECONDS`

JWT issuer 固定为 `chatdata`，不需要配置。

一个 Query MCP 进程只服务一个数据源组。Agent 和项目只负责选择、绑定该插件，
不向 MCP 传递 `datasource_id`；`query_list_targets` 使用本实例配置的数据源组
列出组内授权执行成员。

## 成员权限

当前先用环境变量模拟后续权限接口：

```json
{
  "10001": ["ORG_CODE1", "ORG_CODE2"],
  "10002": ["ORG_CODE1"],
  "*": []
}
```

- 只按可信 `user_id` 匹配，最后使用 `*`；`user_name` 不参与任何权限判断。
- `MOCK_MEMBER_PERMISSIONS_JSON` 未配置时，沿用 ChatData 后端返回的成员权限。
- 配置后，`query_list_targets` 只返回允许成员；`query_execute` 同时拒绝越权成员。
- `query_execute` 未指定成员时，自动使用当前用户允许的全部成员。
- 后续接入真实权限接口时，只替换 `permissions.py` 中的 provider 工厂。

## 安全边界（部署约束）

- 入口使用 RS256 公钥验签，`sub` 是唯一权限身份，
  `user_name` 只用于展示和审计；`_meta.user_id` / `user_name` 即使伪造也不会进入权限链路。
- `tools/list`、`tools/call` 和健康探测都必须携带 ChatData 动态签发的短时 JWT；
  没有可信用户上下文时不发起匿名请求。
- ChatData 内部接口 `POST /internal/query/actions` 只校验
  `CHAT_DATA_INTERNAL_SERVICE_TOKEN`，并**以传入的 `user_id` 作为已认证用户**做后续
  授权（`list_authorized_execution_targets_async`、语义模型校验、结果归属等都使用该值）。
  因此伪造 `user_id` 等价于冒用他人身份获得其数据源组与执行成员权限。
- JWT 模式下入口验签签名、issuer、audience、有效期与 `jti`；成员可见性过滤是
  `permissions.py` 的 mock provider（未配置时沿用后端授权结果）。
- 所以本 server **必须只在可信网络内可达**：同机部署把 `QUERY_MCP_HOST` 设为
  `127.0.0.1`；跨机部署用防火墙/安全组限制来源，禁止公网暴露。
  `CHAT_DATA_INTERNAL_SERVICE_TOKEN` 按 `SERVICE_AUTH_TOKEN` 同等级保密，
  不得下发到浏览器或终端用户。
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

主应用安装并启用 `plugins/chatdata-query` 后，插件 manifest 直接声明本 server 地址
（server `id` 为 `chatdata`，JWT `audience` 固定取该 `id`），
并配置 ChatData 侧 `MCP_IDENTITY_PRIVATE_KEY_FILE`。
`CHAT_DATA_INTERNAL_SERVICE_TOKEN` 必须是 ChatData `SERVICE_AUTH_TOKEN` 解密后的明文。

插件安装时会严格校验本 MCP 的配置。运行期连接失败、鉴权失败或工具不完整只会让本轮
缺少 Query 工具，不阻断智能体基础问答和其它工具调用。
