# ChatData 插件模板

## 1. 修改插件元信息

编辑 `plugin.json`：

- `name`：插件唯一标识，必须匹配 `^[a-z][a-z0-9_-]{1,63}$`，同时作为安装目录名；
- `version`：非空字符串；
- `display_name` / `description`：管理页展示；
- `skills`：声明 `skills/<技能名>/SKILL.md`；
- `mcp_servers`：可选，声明 MCP server（见下方示例）。

> `plugin.json` 是严格 JSON，不支持注释；各字段含义见本文档。

## 2. 技能

技能目录必须与 `skills` 中的名字一致：

```text
skills/example-skill/SKILL.md
skills/example-skill/references/
skills/example-skill/assets/
```

`SKILL.md` 是入口正文，必须带 frontmatter；`references/` 放详细资料，`assets/` 放模板/素材，其他目录不允许：

```markdown
---
name: example-skill
title: 示例技能
description: 一句话说明
metadata:
  category: custom
  output_type: text
---
```

正文建议控制在 32KB 内；详细资料放 `references/`，按技能正文指示读取。

## 3. MCP server（可选）

模板的 `plugin.json` 已内置一个 `enabled: true` 的 streamable_http 示例；
修改 `url` 后即可连接；若不使用 MCP，请把 `enabled` 改为 `false` 或删除该声明。

> 安装前务必把 `url` 改成真实地址；示例域名不可达时每轮装配会告警并跳过该 server。示例：

```json
{
  "id": "demo-http",
  "transport": "streamable_http",
  "url": "https://mcp.example.com/mcp",
  "tls_verify": true,
  "enabled": true,
  "tools": {
    "mcp_demo_http_read_data": {
      "label": "读取数据",
      "approval": "allow",
      "timeout_ms": 10000
    },
    "mcp_demo_http_write_data": {
      "label": "写入数据",
      "approval": "ask"
    }
  }
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 是 | `plugin.json` 中 `mcp_servers[]` 的 server id，全局唯一；同时作为 JWT `audience`。插件内、跨插件都不能重复。工具完整名由 server 定义，约定 `mcp_<id>_<tool>`（全部下划线分割）。 |
| `transport` | 是 | 固定 `streamable_http`，其他值安装时直接拒绝。 |
| `url` | 是 | MCP 实际地址，必须 `http(s)`，远程必须 HTTPS；示例地址仅占位，安装前务必替换。 |
| `tls_verify` | 否 | 是否校验 HTTPS 证书，默认 `true`。仅在 MCP server 使用自签证书且暂时无法加入信任链时才显式设 `false`；关闭后存在中间人风险。 |
| `enabled` | 否 | `true`（默认）参与装配并连接；`false` 只保留声明、不连接。不使用 MCP 时改为 `false` 或删除 `mcp_servers`。 |
| `tools` | 否 | 按 MCP 完整工具名（`mcp_...`）配置；未配置的工具走默认策略。 |
| `tools.<name>.label` | 否 | 展示名，默认取工具名。 |
| `tools.<name>.approval` | 否 | `ask`（默认，执行前人工确认）/ `allow`（免确认）。 |
| `tools.<name>.timeout_ms` | 否 | 单次工具调用超时（毫秒），缺省用全局值。 |
| `tools.<name>.required_skills` | 否 | 调用前必须已加载的技能名数组。 |

补充说明：

- ChatData 在每次枚举/调用前动态签发短时 JWT，插件禁止配置静态 `Authorization` header；
- 安装时会做 MCP 准入检查，未通过会拒绝安装。

### MCP Server 必须按新版协议实现

插件只负责声明 MCP Server，**不在插件包内实现 Server**；Server 需独立部署。
当前只接受 **MCP 2026-07-28 + streamable_http**：

```text
POST https://your-host/mcp
MCP-Protocol-Version: 2026-07-28
Mcp-Method: server/discover | tools/list | tools/call
```

新版协议要求：

- 不再使用 `initialize` / `initialized` 握手；
- 不再使用 `Mcp-Session-Id`；
- 每个请求在 `params._meta` 中携带：

```json
{
  "io.modelcontextprotocol/protocolVersion": "2026-07-28",
  "io.modelcontextprotocol/clientCapabilities": {}
}
```

- `tools/call` 额外带 `Mcp-Name: <tool_name>`；
- 用 `server/discover` 发现能力；
- 列表响应可带 `ttlMs` / `cacheScope`；
- 响应使用 `resultType` 等新版字段。

语言 SDK 现状：

- Python：官方 `mcp>=2.2.0`，使用 `mcp.server.mcpserver.MCPServer`；
- Java：官方 Java SDK `2.2.0-M1` 已有 modern server（server-only，modern client 尚未支持），生产接入需评估里程碑版本风险；
- 其他语言/框架需确认已实现 2026-07-28 协议，不能只实现旧版 Streamable HTTP。

生产要求 HTTPS；本地回环地址例外。MCP Server 侧必须自行实现 RS256 JWT 验签
和网络访问限制。

## 4. 打包安装

把 `plugin.json`、`skills/` 等放在 zip 根目录（或唯一顶层目录）后上传：

```text
example-plugin/
  plugin.json
  skills/example-skill/SKILL.md
  skills/example-skill/references/
  skills/example-skill/assets/
```

安装后对新会话与新装配生效。
