# 知识管理

「知识管理」是数据智能体页面中，位于「本体建模」之后的一级模式页签（`ViewMode = knowledge`）。

当前支持：

- raw 原始资料：支持直接上传多个文件（文章、论文、代码、PDF、图片、音视频等），保存文件本体和元数据；点击目录文件后在右侧预览原文（Markdown 渲染、文本、图片、PDF，其他格式可下载）；
- Wiki 页面创建/编辑：草稿、审核通过状态、绑定 raw 来源、`[[另一个 Wiki 标题]]` 双向关联；
- 目录级知识图谱：点击原始资料/Wiki 目录时用 ECharts 展示节点与关系，不作为单独一级导航；

知识库独立于项目，按多个知识库管理；每个知识库存放在 `CHAT_DATA_HOME/knowledge/bases/<knowledge_base_id>/` 下：`raw/manifest.json`、`raw/files/` 和 `wiki/*.md`。Wiki 是 Markdown 文件并带 frontmatter，图谱不单独持久化，始终由 Wiki 与 raw 资料派生。
接口前缀为 `/api/chatdata/knowledge`；知识库列表/创建接口为 `/knowledge/bases`，其余接口必须带 `knowledge_base_id`，前端 API 客户端在 `api/knowledge.ts`。

## Graphify 生成 Wiki

Wiki 区域的“从 raw 生成 Wiki”会调用 `POST /api/chatdata/knowledge/wiki/generate?knowledge_base_id=...`，
由后端执行 `graphify extract` 和 `graphify export wiki`，将 Markdown 页面转成带 frontmatter 的
`knowledge/wiki/*.md` 草稿并返回最新项目状态。相关环境变量见 `server/.env.example` 中的
`GRAPHIFY_CLI / GRAPHIFY_BACKEND / GRAPHIFY_MODEL / GRAPHIFY_BASE_URL / GRAPHIFY_API_KEY`。


## Wiki 生成与增量更新

- 首次生成：Graphify 的 `graphify-out/wiki/*.md` 转成 `wiki/wiki-graphify-*.md` 草稿；frontmatter 写入
  `origin`、`manually_edited`、`generated_hash`、`generated_file`，用于判断是否被人工改过。
- 增量输入：raw 复制到稳定的 `.graphify-input/` 后调用 Graphify，未变文件命中增量缓存；新增 raw
  后只补抽新内容并重新导出 Wiki。
- 合并策略：原有生成的草稿若 `generated_hash` 仍等于上次生成内容才会自动更新；已审核
  （`status=reviewed`）、人工编辑（`manually_edited=true`）或手工创建的页面不会被自动覆盖，
  在状态里标记为 `has_pending_update`。
- 待更新应用：用户可在查看区点击“应用生成更新”，显式接受最新 Graphify 版本；应用后页面变回
  `draft` 并需要重新审核。
- 生成接口返回 `created / updated / unchanged / skipped / generated` 与最新 `state`；最近一次
  统计写入知识库根目录的 `.generation.json`；`stats.pending_update_count` 表示待处理更新数量。

## 目录级知识图谱

点击「原始资料」或「Wiki 知识」目录（不选具体文件/词条）时，右侧使用 ECharts 力导向图展示当前知识库的
节点和关系。目录图卡顶部可在「引用/双链」与「Graphify 概念图」两个视图之间切换：

- 引用/双链：Wiki 词条、原始资料分色，已审核 Wiki 带边框；点击节点可进入对应原文或 Wiki 详情。
  数据来自 `state.graph`，由 `source_ids` 引用和 Wiki 双链实时派生。
- Graphify 概念图：按需调用 `GET /knowledge/concept-graph?knowledge_base_id=...`，读取
  `graphify-out/graph.json` 的 `nodes` / `links`（不使用 Graphify 自带的 graph.html），按
  `file_type` 分类着色，节点大小按 degree，悬停展示 community/来源文件，关系标注 relation 与
  confidence。超过 2000 节点时按连接度截断并标注。该接口只读，不触发 Graphify。

无数据时由 `KnowledgeGraphDirectory` 显示空态。实现位于 `knowledgeGraphOption.ts`、
`knowledgeConceptGraphOption.ts`、`KnowledgeGraphCanvas.vue`、`KnowledgeGraphDirectory.vue`。

## Wiki 双链

生成/编辑的 Wiki 中，`[[另一个 Wiki 标题]]`（支持 `[[标题|显示文字]]`）和 Graphify 输出的相对
`.md` 链接都会解析为 Wiki 之间的“关联”边并去重。查看模式会把 `[[...]]` 渲染成可点击链接，点击
`.md` 链接或双链会在当前页跳到目标词条；词条底部显示“关联 Wiki”和“反向链接”。

## 右键管理

侧边栏树节点支持右键菜单：知识库可重命名/删除，原始资料文件与目录可重命名/删除，Wiki 主题可重命名/删除，Wiki 词条可重命名/删除。删除均有确认提示；生成的 Wiki 删除后，下次重新生成仍可能再次出现。
