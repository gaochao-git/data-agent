# agent_app/mcp — MCP client 能力

> 协议对齐：MCP 规范 **2026-07-28**（SDK ``mcp==2.2.0``，2.x Client 门面 ``mode=auto``）。
> 新协议 server 走 ``server/discover`` + 按请求模型；旧协议 server 自动回退 initialize 握手。

宿主作为 **MCP client**，在 agent 装配时枚举外部 MCP server 的工具，与内置
注册表工具（`tools/registry.py`）一起进入装配；外部 MCP 实体工具不直接暴露给模型，
而是经 `mcp_tool_load` 按需加载定义、再由 `mcp_tool_call` 代理执行。
插件（`agent_app/plugins/`）声明的 MCP server 也经此链路生效。

## 模块

| 文件 | 职责 |
| --- | --- |
| `config.py` | server 配置解析与校验：当前来源为**当前用户可见的已启用插件 `mcp_servers` 声明**（独立挂载后续提供）；任一 server 非法、未通过准入或重复时告警跳过，运行期不阻断基础问答 |
| `manager.py` | 按可信用户与项目上下文枚举和调用、会话管理（仅 streamable_http，2.x 门面按需建连用完即关）、工具枚举 TTL 缓存（采纳服务端 ``ttlMs`` 提示，并按配置指纹与调用者身份提前失效）、调用（内建 MRTR ``input_required`` 处理）、健康检查（``tools/list`` 探针——``ping`` 已随 2026-07-28 移除）、LangChain `StructuredTool` 包装 |
| `catalog.py` | 按完整工具名索引的工具目录 + `mcp_tool_load` 按需加载工具；两级加载的第二级，见下文 |
| `access.py` | 装配期冻结的 MCP 实体工具名视图；只认显式 metadata `origin="mcp"`，不按名称猜测，供中间件、预算、子图与追问恢复共用 |

## 按需加载（固定）

插件/MCP server 增多后，全量挂载工具 schema 会造成 token 风暴与选择噪声。
装配固定启用按需加载模式，不再提供 `off` / `auto` / `forced` 配置：只要存在
MCP 动态工具，目标实体工具就全部隐藏；系统提示词全量列出工具名（不截断、不附描述），
模型按完整工具名加载。

按需加载模式下的运行方式：

1. **全量注册、实体工具不进模型工具面**：全部 MCP 工具仍注册进 ToolNode，供
   `mcp_tool_call` 代理执行；但每次模型请求只保留内置工具、`mcp_tool_load` 与
   `mcp_tool_call`，所有实体 `mcp_*` 工具都不进入请求 tools。过滤由
   `agent_app/agent_core/middleware/mcp_tool_load.py` 在请求侧完成（注册表与可见性分离）；
   模型直接调用实体工具会被中间件拒绝并提示改用代理。
2. **先加载后调用**：系统提示词全量列出可用 MCP 工具名；模型调用 `mcp_tool_load`
   （`query` 传完整工具名，多个用 `|` 分隔）拿到对应工具的定义与 schema，再通过
   `mcp_tool_call({name,input})` 执行。
   加载名单由 MCP 加载中间件并入 state 的 `loaded_tool_names`（会话累积、随
   checkpoint 持久），只用作 `mcp_tool_call` 的调用门禁；它不会把实体工具直出到
   模型工具列表。加载结果被通用结果外置改写时，中间件按本次 `query` 恢复加载名单，
   且仍受装配期允许集约束；写盘失败导致的截断结果不恢复。加载工具同时绑定装配时的
   `tools_by_name` 允许集，运行中目录刷新出的新工具需下一次装配后才可用。
3. **目录失效**：`MCPCatalog.sync` 按工具清单内容指纹（完整工具名 +
   描述 + 入参 schema + 展示名 + 必需技能）判断是否重建条目表；枚举结果沿用 manager 的 TTL 缓存
   与插件变更 reset 机制，本模块不新增缓存。
4. `mcp_server_ids`：server 白名单（`None` 全量），在 `MCPToolInfo` 层按
   server_id 精确过滤，白名单外 server 不暴露；插件人员权限先于该白名单生效。

装配可观测性：装配完成日志输出 builtin/mcp 工具数量、是否装配加载工具与工具
schema token 估算；MCP 工具描述超过 500 字符时告警（提示插件作者精简以降低成本）。

## 工具命名

工具完整名由 MCP server 在定义时给出（约定 `mcp_<server>_<tool>`，全部下划线分割），
manager 原样使用，不做前缀拼接、字符清洗或重名改名。完整名必须匹配
`^mcp_[A-Za-z0-9_]+$` 且长度不超过 64，并在全局唯一；非法或冲突时该 server
整体跳过并记录错误。完整名与内置工具名空间隔离，杜绝撞名。`general` 子智能体
同样使用 MCP 按需加载网关，并挂 `MCPToolLoadMiddleware`：代理模式下模型只看到
`mcp_tool_load` / `mcp_tool_call`，目标实体工具通过代理调用，统一先 load 再 call；
子图的网关与提示词按子图审批边界重建，`ask` 档 MCP 工具不会被加载或代理调用。
explore 只读白名单不含 MCP。见 `data_agent.create_agent_from_spec`。

## 配置

```bash
# server/.env（MCP 连接相关的全局参数）
CHAT_DATA_MCP_TOOL_TIMEOUT_SECONDS=60       # 全局默认工具超时；插件可按工具覆盖 timeout_ms
CHAT_DATA_MCP_CONNECT_TIMEOUT_SECONDS=15    # initialize/discover 握手超时，与工具超时分离
CHAT_DATA_MCP_TOOLS_CACHE_TTL_SECONDS=300   # 工具枚举缓存 TTL（配置指纹变化时提前失效）
```

**配置来源：当前仅插件 `plugin.json` 的 `mcp_servers` 声明**（随插件安装/启停生效）。
独立的 MCP server 挂载与管理页面后续提供，届时再恢复部署级/DB 配置来源。

transport 只支持 `streamable_http`（`url`/`headers`）。`stdio`/`sse` 不再接受：前者等同宿主任意进程执行，后者已废弃。
`enabled: false` 的配置项不参与装配。

`tls_verify`（默认 `true`）控制 MCP 连接（含 `tools/list`、工具调用及管理端探测）是否校验
HTTPS 证书。仅当 MCP server 使用自签证书/内部 CA 且暂未纳入系统信任链时才显式设
`false`；此时准入返回 `tls_verify_disabled` 告警，存在中间人风险。优先方案是把根 CA
加入系统信任链，而不是关闭校验。

## 与插件的关系

`agent_app/plugins/` 的 `plugin.json` 可声明 `mcp_servers`（字段 schema 见上），
由 `config.load_mcp_server_configs(username)` 按插件人员权限读取并逐条准入；重复 id 后到者忽略。

## 安全边界与信任级别

**装配本模块的配置等于向宿主进程授予两类能力，插件安装入口必须受控（仅管理员，网关侧校验）：**

  声明方（插件 manifest）只能来自可信管理员；绝不能把插件安装能力开放给普通用户。
- `streamable_http` 的 `url` 仍构成**内网访问面（SSRF）**，需 https + host 白名单约束。
  上线前确认部署网络的边界策略，必要时在网关出口限制可达网段。

**准入检查（`admission.py`，不满足即"不支持"）**：

| 检查 | 默认策略 |
|---|---|
| 远程 URL | 必须 https（loopback 例外，`CHAT_DATA_MCP_REQUIRE_HTTPS=true`）；禁止 URL 内嵌凭据 |
| host 白名单 | `CHAT_DATA_MCP_ALLOWED_HOSTS`（逗号分隔，支持 `*.example.com`），留空不限制 |
| headers | 含控制字符拒绝（防头注入） |
| 工具面 | `tools/list` 空 → 拒绝；单 server 工具数 >16、单工具 schema >2KB → 拒绝；重名/非法 schema → 拒绝 |
| 工具描述 | 单工具描述 >1024 字符 → 截断并告警；含控制字符 → 告警；不阻断挂载 |

配置级准入在 `load_mcp_server_configs()` 逐条执行，硬错误
只跳过该 server 并记录原因；工具级准入在 `tools/list` 之后执行。插件安装时同口径校验
声明的 `mcp_servers`，未通过直接拒绝安装。

**MCP 工具策略（B 端固定策略）**：MCP 工具默认执行前审批；每工具的 `label/approval/timeout_ms` 统一由插件 `mcp_servers[].tools.<工具名>` 配置，未配置的工具走默认（工具名 / ask / 全局超时）。审批档位只有 `ask/allow`；不需要的工具应在插件声明或装配层直接不挂载、不可加载。

服务端无用户角色模型，`/admin/plugins` 与其他 admin 接口同口径：靠 service token +
可信代理入口控制；service token 不得下发到普通用户侧。

普通 Agent 运行必须从认证层透传可信 `user_id` 和 `user_name`。插件 `scope_type=selected` 时，
未授权用户不会读取到该插件的 MCP server，因此工具装配、`mcp_tool_load` 和
`mcp_tool_call` 都不可见且不可调用；实际调用前还会用同一 username 重新解析可见配置，
防止历史工具对象或直接调用绕过装配阶段过滤。`username=None` 只保留给系统/管理端全量探测。

## 调用者上下文

每个 MCP server 的 JWT `audience` 固定取插件 `plugin.json` 中 `mcp_servers[]` 的 server `id`：

```json
{
  "id": "chatdata",
  "transport": "streamable_http",
  "url": "http://127.0.0.1:5001/ontology/{ontology_name}/mcp"
}
```

`{ontology_name}` 是占位符：插件安装后按部署手工替换为具体本体 API 名（取本体详情页显示的
MCP Server 地址）；未替换时该地址无法连通，对应 MCP server 在枚举阶段被跳过。

- ChatData 在每次 `tools/list`、`tools/call` 和健康探测前用 RS256 私钥签发短时
  JWT，`sub` 是唯一权限身份，`user_name` 只用于展示和审计，`aud` 为 server `id`。
- 必填 `MCP_IDENTITY_KEY_ID` 会写入 JWT header 的 `kid`，需与公钥目录中的
  `<kid>.pem` 文件名一致，让验签方精确选钥；配套 `MCP_IDENTITY_PUBLIC_KEY_DIR`
  见 `ontology_app/mcp/README.md`，支持不停机轮换公钥。
- 插件不能配置静态 `Authorization` header。
- MCP server 侧的 `MCP_IDENTITY_AUDIENCE` 必须等于该 server 在插件中的 `id`。
- MCP server 必须只从验签后的 claims 读取身份；`_meta` 不再承载
  `user_id/user_name`，只承载 `request_time`、`conversation_id`、`query_text`
  等非身份上下文。
- 可信上下文统一放在 JWT `ctx` 扩展对象中（当前为 `project_id` / `conversation_id`）；
  未来新增需要防篡改的字段加在 `ctx`，非安全请求上下文放 `_meta`。
- server 调用下游内部接口时，`user_id` 用于权限判断，`user_name` 用于展示/审计，二者一并透传。
- `datasource_id` 属于 Query/Dashboard MCP 自身的部署配置，不由 Agent 或项目传入。

查询插件场景还会在 `_meta` 附加 `conversation_id`、`query_text`。`request_time`
在每次实际调用时由系统生成，但 `_meta` 未签名，只能用于展示；审计时间应使用
JWT 中已签名的 `iat`。模型只能生成工具业务入参，不能覆盖这些上下文字段。
这些字段不会自动进入模型上下文；server 不应把 `user_id/user_name` 原样作为工具结果返回。

插件可在 `tools.<工具名>.required_skills` 声明技能前置。该声明进入 LangChain 工具
`metadata`，主图和子图的 `SkillPrerequisiteMiddleware` 会统一拦截未加载技能的直调；
按需加载模式下经 `mcp_tool_call` 代理执行时也会按目标工具名执行同一门禁。

## 明确不做（v2）

- 不做常驻连接池：每次枚举/调用按需建立会话、用完即关；枚举结果有 TTL + 配置指纹缓存兜开销
  （2026-07-28 远程传输已无状态化，该取舍与新协议方向一致）。
- explore 子智能体不继承 MCP 工具；general 继承 MCP 加载网关与实体工具，使用同样的
  load → call 按需加载模式。子图侧只读约束由 explore 白名单保证，不在 MCP server 侧重复收紧。
- 准入只校验顶层 schema（properties/required/类型合法性），嵌套结构与 `$ref` 仍按 Any 透传——
  2026-07-28 已将 inputSchema 放宽到完整 JSON Schema 2020-12，递归校验留待后续版本。
- MCP 工具不携带内置工具的 `intent` 参数（那是内置工具的用户展示约定）。
