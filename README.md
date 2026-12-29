---
base_model:
- ""
frameworks:
- other
tasks: []
---

# Data Agent

Data Agent 是面向数据查询与分析场景的智能问数项目，当前支持语义模型与本体两条查询路线，并包含项目、技能、插件、MCP、评测等智能体平台能力；后端为 FastAPI 服务，前端为 Vue 应用。

## 查询能力边界

当前在同一业务域（数据源组）内，**语义模型**与**本体**两条查询路线二选一：

- **语义模型路线**：以指标、维度、口径的统一定义支撑智能问数、可视化查询和看板，是默认路线，也是没有可用本体的数据源组的回退路线。
- **本体路线**：部署级开关 `CHAT_DATA_QUERY_MODE=semantic|ontology`（默认 `semantic`）设为 `ontology` 后，若数据源组存在可用本体（对象类型、关系及物理映射），数据智能体使用本体对象/关系查询；没有可用本体仍回退语义模型。

两条路线在同一数据源组内不会混用。

## 项目结构

```text
data-agent/
├── server/       # 后端服务，FastAPI 入口为 server/main.py；本体独立入口为 server/apps/ontology_app/main.py
├── web-vue/      # 前端应用，Vue 3 + Vite
├── plugins/      # 资源型插件（技能与 MCP server 声明）
├── mcp_servers/  # 独立 MCP server 实现
├── docs/         # 设计、评审与评测记录
├── scripts/      # 校验脚本（统一入口为 scripts/verify）
└── AGENTS.md、后台管理/普通用户使用手册、系统内核链路手册、架构.md（均在仓库根目录）
```

## 核心能力

- 数据源、表结构、字段字典与全局枚举管理
- 语义模型（指标、维度、口径）配置与语义查询
- 本体建模与治理，以及对象投影/关系查询（含本体 MCP）
- 项目上下文与项目绑定能力（绑定数据源组后提供查数与看板工具/技能）
- 自然语言智能问数（数据智能体）、可视化查询、SQL 查询
- SQL 执行、结果展示、查询历史、收藏与智能体会话工作区
- 看板配置与面板查询
- 技能、插件、定时任务、评测与模型管理
- 语义模型统一指标口径（指标 + 维度 + 条件 + 时间），本体承接对象/关系及对象投影查询

前端默认提供 6 个主模式页签：`数据智能体`、`可视化查询`、`SQL查询`、`数据看板`、`后台管理`、`本体建模`。`后台管理`、`本体建模` 仅在具备管理员权限时显示。

## 插件、技能与 MCP

- 资源型插件位于 `plugins/`，通过 `plugin.json` 声明技能与 MCP server；当前内置 `ontology-query`、`fault-analysis`。
- 项目绑定数据源组后，会提供项目专属的 `semantic_query_tool` 与 `semantic-query` 技能。
- MCP 工具由插件声明，在会话中动态装配；主应用内置按本体挂载的本体查询 MCP `/ontology/{ontology_name}/mcp`（插件 URL 使用 `{ontology_name}` 占位），独立 MCP server 实现位于 `mcp_servers/`。


## 本地启动

### 后端

```bash
pip install -r server/requirements.txt
python server/main.py
```

默认端口为 `5001`，可通过 `PORT` 环境变量修改。

本体业务域也可以单独启动（不加载 `agent_app` / `chat_data_app`）：

```bash
cd server
PORT=5002 python -m apps.ontology_app.main
```

### 前端

```bash
cd web-vue
npm install
npm run dev
```

默认访问地址为 `http://localhost:8089`（见 `web-vue/vite.config.ts` 的 `server.port`）。

## 常用检查

```bash
# 后端全量测试（包含 chat_data_app、agent_app、ontology_app）
cd server
pytest

# 前端构建（含 vue-tsc 类型检查）
cd web-vue
npm run build
```

说明：`npm run build` 会同时执行 `vue-tsc` 类型检查与 Vite 打包，当前可完整通过；仅需快速验证打包时可用 `npm run build-only`。

仓库根目录的 `scripts/verify --fast` 是本地统一校验入口，包含全量 pytest、lint 与类型检查等；`scripts/verify --all` 额外覆盖覆盖率与 OpenAPI 快照。

## 远程仓库

当前 `origin` 指向 GitHub：

```text
git@github.com:gaochao-git/data-agent.git
```

网页地址：`https://github.com/gaochao-git/data-agent.git`。默认分支为 `master`；当前仓库还保留 `feat/ontology-rebuild`、`feat/knowledge-wiki-graph`、`codex/general-agent-projects` 等功能分支。

## 安全说明

- 不要提交真实 `.env`、密钥、Token、运行日志和上传文件。
- `server/conf/.env-*`、`web-vue/.env` 等本地环境文件已在 `.gitignore` 中忽略。
- 如曾在命令行或对话中暴露 GitHub Token，建议及时在 GitHub 账号设置中重置。
