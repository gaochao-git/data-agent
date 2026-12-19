# knowledge_app

独立的知识管理后端服务：多个知识库的 raw 原始资料、Markdown Wiki、审核、LLM 编译与派生视图。

入口：`apps.knowledge_app.main:app`，默认端口 `5003`。不挂载 Agent 会话、ChatData 查询、本体建模或 MCP；不依赖 `agent_app` / `chat_data_app` 的业务路由。

## 启动

```bash
cd server
PORT=5003 python -m apps.knowledge_app.main
# 生产
PORT=5003 gunicorn apps.knowledge_app.main:app -c gunicorn.conf.py
```

前端通过 `/dev-api/knowledge` 代理到本服务，实际 HTTP 前缀仍为 `/api/chatdata/knowledge`：

```text
VITE_API_BASE_URL_KNOWLEDGE=http://127.0.0.1:5003
```

## 目录

```text
apps/knowledge_app/
├── main.py                         # 独立 FastAPI 入口（lifespan/health/ready）
├── routes.py                       # service-token 依赖 + /api/chatdata 路由聚合
├── routers/knowledge.py            # knowledge HTTP 路由
├── services/
│   ├── knowledge_service.py        # 知识库/raw/Wiki 文件存储与编排
│   ├── knowledge_wiki_compiler.py  # raw → LLM Wiki 编译
│   ├── knowledge_source_adapters.py
│   ├── knowledge_views.py          # mindmap/knowledge/er/architecture/workflow/html 视图
│   ├── knowledge_flow_relations.py # 旧 flow 关系兼容代码（无 UI 入口）
│   ├── office_preview.py           # OfficeCLI HTML 预览（本地 helper）
│   └── archify_erd.py              # er/architecture/workflow view → Archify JSON + Node CLI 渲染
├── vendor/archify/                 # vendored Archify renderer (erd/architecture/workflow) + template/assets/license
└── tests/unit/
```

## 依赖边界

- 业务代码只依赖 `server/utils/` 和本 app 内模块，不 import `agent_app` / `chat_data_app`。
- 文档解析（markitdown / PDF 扫描转写）位于公共的 `utils/uploaded_file_parser.py`、`utils/scanned_pdf.py`。
- `main.py` 是组合根：通过 `utils.model_runtime` / `utils.runtime_settings` 注册共享模型注册表与运行期配置适配器，并在启动时预热模型注册表；服务层不直接 import 适配器所在 app。
- 数据仍使用现有 `CHAT_DATA_HOME` 下的知识库目录结构，无需迁移。
- ER / architecture / workflow 视图默认用 vendored Archify 生成独立 HTML（`GET /knowledge/wiki/{wiki_id}/views/{view_id}/archify-html`）；
  architecture 用 schema_version=1 + auto layout，workflow 用 schema_version=2 + auto layout；两种结构化数据在生成时经 Archify JSON schema 校验并设数量上限。
  运行期需要 Node.js 18+。没有 Node 或渲染失败时回退。
- 主应用 `server/routes.py` 不再挂载 knowledge router。

## 测试

```bash
cd server
python -m pytest -p no:hydra_pytest apps/knowledge_app/tests/unit
```
