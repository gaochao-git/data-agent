# Semantic Query MCP Server

语义查询的独立 MCP 边界。server 只负责协议适配和可信上下文转发，不直接连接业务库，
也不重复实现 DSL 编译、成员权限或语义模型校验。

## Tools

| 工具 | 作用 |
|---|---|
| `list_targets` | 列出当前用户在当前数据源组内可查询的执行成员 |
| `query_dsl` | 编译并执行一个语义模型 DSL（必须传 `semantic_config_id`） |
| `query_sql` | DSL 无法表达时执行单条只读 SQL |
| `help` | 返回工具契约、参数与参考文档位置 |

插件 manifest 中的 server `id` 为 `semantic`，因此运行时全名为
`mcp_semantic_list_targets` / `mcp_semantic_query_dsl` / `mcp_semantic_query_sql` /
`mcp_semantic_help`。

调用链：

```text
Agent -> Semantic Query MCP -> POST /internal/query/actions -> ChatData query actions
```

共享的 JWT 验签、调用者上下文、内部接口客户端和成员权限实现位于
`mcp_servers/query_common/`；本体查询 MCP 复用同一套协议适配层。

## Environment

见本目录 `.env.example`：

- `QUERY_MCP_HOST` / `QUERY_MCP_PORT`
- `MCP_IDENTITY_PUBLIC_KEY` 或 `MCP_IDENTITY_PUBLIC_KEY_FILE`：RS256 验签公钥
- `MCP_IDENTITY_AUDIENCE`：JWT audience 校验值，必须等于插件 manifest 中该 server 的 `id`（`semantic`）
- `QUERY_DATASOURCE_ID`：当前实例绑定的数据源组 ID
- `MOCK_MEMBER_PERMISSIONS_JSON`：临时成员权限映射
- `CHAT_DATA_INTERNAL_BASE_URL`
- `CHAT_DATA_INTERNAL_SERVICE_TOKEN`
- `CHAT_DATA_INTERNAL_TIMEOUT_SECONDS`

JWT issuer 固定为 `chatdata`，不需要配置。

一个进程只服务一个数据源组。Agent 和项目只负责选择、绑定该插件，
不向 MCP 传递 `datasource_id`；`list_targets` 使用本实例配置的数据源组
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
- 配置后，`list_targets` 只返回允许成员；`query_dsl` / `query_sql` 同时拒绝越权成员。
- `query_dsl` / `query_sql` 未指定成员时，自动使用当前用户允许的全部成员。

## 安全边界（部署约束）

- 入口使用 RS256 公钥验签，`sub` 是唯一权限身份，`user_name` 只用于展示和审计。
- `tools/list`、`tools/call` 和健康探测都必须携带 ChatData 动态签发的短时 JWT。
- ChatData 内部接口只校验 `CHAT_DATA_INTERNAL_SERVICE_TOKEN`，并以传入的 `user_id`
  作为已认证用户做后续授权；因此本 server 必须只在可信网络内可达。
- `CHAT_DATA_INTERNAL_SERVICE_TOKEN` 按 `SERVICE_AUTH_TOKEN` 同等级保密，
  不得下发到浏览器或终端用户。

## Lifecycle

```bash
cd mcp_servers/semantic_query_server
cp .env.example .env
python -m pip install -r requirements.txt
./start.sh
./status.sh
./restart.sh
./stop.sh
```

`start.sh` and `restart.sh` default to `python3`. Set `PYTHON_BIN` when the MCP SDK is
installed in a different interpreter. Runtime PID and logs live in `.run/`.
