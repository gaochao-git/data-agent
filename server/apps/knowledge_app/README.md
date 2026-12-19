# knowledge_app

知识管理业务模块：多个知识库的 raw 原始资料、Markdown Wiki、审核、LLM 编译与派生视图。

随主应用 `server/main.py` 同一进程运行，路由通过 `server/routes.py` 以 `/api/chatdata/knowledge/**` 挂载；不再提供独立服务入口或独立端口。

## 启动

只需启动主应用：

```bash
cd server
python main.py
# 生产
PORT=5001 gunicorn main:app -c gunicorn.conf.py
```

前端使用主应用 ChatData 前缀 `/agents/api/chatdata/knowledge`（经现有 `/dev-api/agents` 代理到主应用），不再需要知识管理独立代理。

## 目录

```text
apps/knowledge_app/
├── routers/knowledge.py            # knowledge HTTP 路由
├── services/
│   ├── knowledge_service.py        # 知识库/raw/Wiki 文件存储与编排
│   ├── knowledge_wiki_compiler.py  # raw → LLM Wiki 编译
│   ├── knowledge_scenario_extractor.py # 场景目录提示词 → 选 raw → 抽取 Wiki 草稿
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
- 不再有独立组合根；模型注册表与运行期配置由主应用组合根 `server/bootstrap.py` 统一注册。
- 数据仍使用现有 `CHAT_DATA_HOME` 下的知识库目录结构，无需迁移。
- Wiki 目录支持多级路径：`wiki.group` / `wiki_directories` 用 `/` 分隔；创建子目录要求父目录存在，rename/delete 递归处理子树
- 原始资料目录：`raw_directories` 持久化空目录；`POST /knowledge/raw/directories` 建目录、`POST /knowledge/raw/{raw_id}/move` 移文件、`POST /knowledge/raw/directories/move` 移目录；rename/delete 递归处理目录与文件路径
- Wiki 侧栏拖拽移动：`POST /knowledge/wiki/{wiki_id}/move`（group）与 `POST /knowledge/wiki/directories/move`（path,parent）；校验目标存在、同名冲突与自身/子目录循环并递归更新 group 路径
- 按场景目录抽取 Wiki：`POST /knowledge/wiki/directories/extract`，两阶段 LLM 先从 raw 选相关 source_id，再由原始资料证据生成草稿并写入目标 group；最多 12 份来源、8 篇草稿，source_ids/evidence 做校验
- 全局引用/双链图谱的 raw 节点带 `directory`（来自 `source_path` 的父目录），前端按其中的第一级目录聚合；Wiki 节点沿用 `group`
- ER / architecture / workflow 视图默认用 vendored Archify 生成独立 HTML（`GET /knowledge/wiki/{wiki_id}/views/{view_id}/archify-html`）；
  architecture 用 schema_version=1 + auto layout，workflow 用 schema_version=2 + auto layout；两种结构化数据在生成时经 Archify JSON schema 校验并设数量上限。
  运行期需要 Node.js 18+。没有 Node 或渲染失败时回退。
- 主应用 `server/routes.py` 已挂载 knowledge router，和其他业务共用同一进程与 HTTP 入口。

## 测试

```bash
cd server
python -m pytest -p no:hydra_pytest apps/knowledge_app/tests/unit
```
