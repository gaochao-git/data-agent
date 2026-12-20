# 知识管理

「知识管理」是数据智能体页面中，位于「本体建模」之后的一级模式页签（`ViewMode = knowledge`）。

当前支持：

- raw 原始资料：支持上传文章、代码、PDF、图片、Office 文档等（白名单 54 种），保存文件本体和元数据；点击目录文件后在右侧按文件类型预览：Markdown/文本、图片、PDF，docx/xlsx/pptx 走 OfficeCLI HTML 预览（`GET /knowledge/raw/{id}/office-preview`），其他格式下载；
- raw 上传/目录导入按**能力白名单**（54 个扩展名）：`knowledge_wiki_compiler.RAW_UPLOAD_EXTENSIONS` = 可编译的文本/代码/文档/图片 + 预览专用 `.css/.svg`；前端 `accept` 与过滤使用同一集合，后端 `create_raw_from_file` 也会拒绝白名单外类型（压缩包、音视频、旧版 Office、epub 不再接收）。目录扫描还跳过隐藏路径（`.` 开头）、`node_modules`/`__pycache__`/`venv`/`dist`/`build`/`target`/`__MACOSX`、`Thumbs.db`/`desktop.ini`、`~$*` 和超过 50MB 的文件；只影响跳过的文件，不删除已有 raw。
- Wiki 页面创建/编辑：草稿、审核通过状态、绑定 raw 来源、`[[另一个 Wiki 标题]]` 双向关联；
- 目录级引用/双链图：点击原始资料/Wiki 目录时用 ECharts 展示节点与关系，不作为单独一级导航；脑图只在文件详情内部；

知识库独立于项目，按多个知识库管理；每个知识库存放在 `CHAT_DATA_HOME/knowledge/bases/<knowledge_base_id>/` 下：`raw/manifest.json`、`raw/files/` 和 `wiki/*.md`。Wiki 是 Markdown 文件并带 frontmatter，图谱不单独持久化，始终由 Wiki 与 raw 资料派生。
接口前缀为 `/api/chatdata/knowledge`，随主应用提供；前端 API 前缀为 `/agents/api/chatdata/knowledge`（经现有 `/dev-api/agents` 代理）；知识库列表/创建接口为 `/knowledge/bases`，其余接口必须带 `knowledge_base_id`，前端 API 客户端在 `api/knowledge.ts`。

## 按类型抽取 adapter（knowledge_source_adapters.py）

LLM 之前先做确定性抽取，结构不交给模型猜：

- `.sql` → `sqlglot`：表、列、类型、主键/复合主键、外键（含 `ALTER TABLE ADD CONSTRAINT`）、注释、默认值；结果 `kind=sql_schema`
- 代码 → `tree-sitter` AST：定义（函数/类/方法）、导入、调用频率；支持 py/js/ts/go/java/rust/c/cpp/c#/ruby/php/swift/scala/bash/powershell/kotlin/lua（`.vue/.r/.dart` 无 grammar 时回退文本）
- `.csv` → 列画像：推断类型、空值率、样例、前 5 行；`.xlsx` → 每个 sheet 的列画像；结果 `kind=tabular_profile / spreadsheet_profile`
- 其它（PDF/Office/图片/文本）走原 `extract_source_evidence` 通用路径
- 抽取结果同时写入 `raw/extracted/<raw_id>.json` 结构化 sidecar（adapter、structured、notes），删除 raw 时清理
- 原文 `quote_text` 单独保留，SQL/代码/CSV 的引文仍按原文做 substring 校验
- SQL/代码/CSV adapter 失败会回退原通用抽取并产生 warnings；任何 adapter 都不能改变 raw 原文件

## LLM Wiki 第一版编译

raw 页面不再显示「编译为 Wiki」入口；`POST /knowledge/wiki/compile` 后端接口保留用于兼容。原有编译规则（历史说明）：

- 输入支持：文本/代码、CSV/XLSX/SQL/JSON 等表结构、PDF/DOCX/PPTX 等文档、照片（默认模型需支持 VLM）
- 视频/音频和旧版 `.doc/.ppt/.xls` 暂不支持
- 输出 **1 篇主 Wiki 文档**（不再自动拆 3–6 篇主题词条）：`wiki_type=document`、`group=知识文档`，
  标题取 raw 文件名 stem，正文保留原文主要章节，带 `source_ids=[raw_id]`、`summary`、来源证据引用；
  不生成 Graphify 的 Community/god node 页
- 同名主文档标题自动用源目录消歧（如 `材料（晋升）`），不因同名跳过/失败
- 旧版「资料摘要 / 主题词条」多页 LLM Wiki（`wiki_type=source|concept`）已合并回单主文档：
  原摘要与全部专题章节 + 来源证据都保留（专题标题降一级），`[[概念]]` 双链转普通文字
- 引用证据会在能校验的文本资料上做原文子串校验；照片资料无法校验，需要人工确认
- `wiki/index.md`、`wiki/log.md` 由编译器维护，没有 frontmatter，不进入 Wiki 词条列表
- 同一 raw 第一版不自动覆盖已有 LLM Wiki 编译稿；`origin=llm_wiki` 的页面人工修改时会被标记

LLM 使用 `utils.model_runtime` 的默认模型；视频转写、增量更新旧主题页、embedding/问答/TTL
不在第一版。

## 按场景目录提示词抽取

Wiki 知识按场景组织：先在「Wiki 知识」分区右键「新建目录」创建场景目录，再右键该目录：

- **按提示词抽取**：弹出 textarea 提示词框，调用 `POST /knowledge/wiki/directories/extract` body `{group, instruction}`。
- 后端分两阶段：先让 LLM 从当前知识库全部 raw 元数据中选择最多 12 份相关 source_id；
  再读取这些 raw 的证据文本（每份最多 12k 字、总计最多 60k 字），按提示词生成最多 8 篇 Wiki 草稿。
- 所有草稿写入目标场景 `group`（`origin=llm_wiki`、`status=draft`，每篇带 `source_ids` 和原文校验过的来源证据），并刷新 `wiki/index.md`。
- 成功后前端展开该场景目录（含所有祖先目录）并选中首篇草稿；抽取中 Wiki 分区显示状态条。
- Wiki 目录支持多级路径：任意 Wiki 目录右键「新建文件夹」，`group` / `wiki_directories` 用 `/` 分隔（如 `安全场景/权限治理`）；要求父目录已存在。右键菜单保留展开/折叠、新建文件、新建文件夹、按提示词抽取、重命名、删除；重命名只改当前层，递归更新整个子树，删除递归删子树，文件支持重命名/删除；选中/抽取后自动展开祖先目录，侧边栏按层级缩进显示。
- 错误（目录不存在、没有相关 raw、没有可用文本、模型返回无效等）以可读消息返回。

## Graphify 生成 Wiki

旧版“从 raw 生成 Wiki”的 Graphify 链路已从 Wiki 目录 UI 隐藏，主路径不再使用。
该接口仍保留为 `POST /api/chatdata/knowledge/wiki/generate?knowledge_base_id=...`（内部兼容），
执行 `graphify extract` 和 `graphify export wiki`，将 Markdown 页面转成带 frontmatter 的
`knowledge/wiki/*.md` 草稿。不要在前端重新暴露该入口；相关环境变量见 `server/.env.example` 中的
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

## 流程图视图已下线

- UI 不再提供 flow view_type、flow AI 视图、抽取流程关系按钮
- `VIEW_KINDS` 不再包含 flow；显式请求流程图会返回“流程图视图已下线”
- 旧 `view_type=flow` 不再参与前端视图选择；旧 flow view 不展示（历史文件不自动删除）
- 内部 flow 关系与 step 节点兼容代码保留，但无 UI 入口

## 每篇 Wiki 的多视图（独立 JSON 数据）

- 每篇 Wiki 可以有 0..N 份视图：`views/<view-id>.json`，每份独立，不写进 md 正文
- view record 字段：`id / owner_type=wiki / owner_id / kind(mindmap|knowledge|er|architecture|workflow|html) / title / summary /
  status=draft / origin=llm / instruction / created_at / updated_at / data{nodes,edges}`；html 的 data 为 `{nodes:[],edges:[],html}`
- `state.views` 返回所有有效视图；节点详情右栏顶部只切换已保存的 AI 视图，每份都有自己的 option/count；左侧正文始终同时可见；没有视图显示空态并保留「＋ AI 生成视图」入口（默认展示最新一条视图）
- `POST /knowledge/wiki/{wiki_id}/views/generate`，body `{instruction, kind?}`：
  读取该 Wiki，由 LLM 根据用户对话要求选 kind 并返回统一的 nodes/edges JSON；
  服务端校验节点/边/关系/evidence 后写入新 view。
  `kind=mindmap` 用 parent_of，`kind=knowledge` 用语义关系，`kind=er` 用表/列/外键
- `kind=html`：LLM 输出静态 HTML 片段（最多 200k 字符，禁止 script/iframe/form/事件属性/外部资源）；
  前端用 sandbox iframe（sandbox=""）+ CSP 渲染，不进入主 DOM；适合场景报告/对照表/时间线等自由排版
- `kind=architecture`：LLM 输出 `components / boundaries / connections`（Archify 自动布局），服务端用 Archify JSON schema 校验
- `kind=workflow`：LLM 输出 `lanes / phases(nodeIds) / mainPath / nodes / edges`（schema_version=2 + layout.mode=auto），服务端用 Archify JSON schema 校验；"生成工作流程图"走此类型
- architecture / workflow 与 ER 共用 `GET /knowledge/wiki/{wiki_id}/views/{view_id}/archify-html`，前端共用 `KnowledgeArchifyErdView` iframe；无 Node 或有错误时回退现有 ECharts 空态
- 视图区不再用单个 `view_type` 兜底；`state.views` 中已保存视图是唯一视图数据源。`view_type` 仅保留为后端兼容的历史字段，前端不读取也不提交
- 真实样例：`数据库运维管理平台体系` 生成了 `view-e19790c17059`（脑图，20 节点 / 19 边）

## 每篇 Wiki 的视图表单与详情

- Wiki 编辑/新建表单为左右栏：左侧标题/正文，右侧独立「引用 raw 来源」面板，来源列表可滚动多选并显示已选数量；窄屏（<lg）自动回退为上下布局，保存按钮仍在底部
- 表单不再显示「图谱类型」；`view_type` 为历史字段，新建/编辑保存时都不再提交，也不参与详情视图选择
- **节点详情是双栏笔记**：左侧始终显示 Wiki 正文 / raw 文本，右侧显示已生成的视图（可独立滚动）；
  从侧栏 Wiki 文件、目录图 Wiki 节点进入时统一使用这套「Wiki 文件」布局，不再额外显示「笔记 / 摘要 / 关闭」头部（该头部仅用于 step 等节点）：
  不再用图谱/文本 tab 切换。右侧视图只来自 `state.views`：选中具体视图优先，否则显示最新一条；没有任何视图时显示空态「还没有生成视图，点击上方『＋ AI 生成视图』生成」：
- Wiki 引用了 raw 时，右栏顶部增加 **「视图 | 原文」Tab**：原文按 `source_ids` 显示 raw 预览（PDF/Office/图片/文本），多个 source 用下拉切换；无 source 时不显示 Tab
- 目录级不提供视图切换；目录永远是引用/双链

## Graph-LLM-Wiki：目录引用/双链与文件内部视图

- 图谱边除显示用 `label` 外，带机器可读 `relation`：引用来源=`cites`，Wiki 双链=`links`，
- **目录级只有一张图：引用/双链。** 节点是 Wiki 词条与 raw 原始资料，边只有 cites/links；
- 点目录图节点 → 节点详情；关闭详情保留当前节点的 2 跳引用/双链子图并可返回全局。
  图谱节点附加 `wiki_type / group / summary`，step 节点带 `wiki_id`
- **文件内部按已生成视图显示**：只展示 `state.views` 中的视图；没有视图时为空态 + 「＋ AI 生成视图」入口（不再按 view_type 播正文脑图或跨文档 2 跳图）
- 目录级不提供引用/双链、脑图、Graphify 概念图之类的视图切换
- `GET /knowledge/concept-graph` 接口与 concept option builder 仍保留，但目录级没有 Graphify 概念图入口

## 目录级引用/双链图谱

点击「原始资料」或「Wiki 知识」目录（不选具体文件名/词条）时，右侧使用 ECharts 力导向图展示
引用/双链关系。

- 节点：Wiki 词条（蓝）、原始资料（灰），已审核 Wiki 带边框；不含 `type=step` 流程节点
- 边：`cites`（引用 raw 来源）与 `links`（Wiki 双链/相对链接），不含流程边
- **目录树（总图默认）**：初始展示**当前范围的全部目录层和全部文件节点**（Wiki 用 `group`，raw 用完整 `directory` 路径逐级拆分；空 Wiki 目录显示「未分组」，raw 根目录显示「根目录」）。1111 库原始资料范围初始是 6 个目录 + 32 个文件，目录簇大小按后代节点数，tooltip 显示簇内与跨目录关系数
- **默认只看自己**：`原始资料` 范围默认只显示 raw 节点；`Wiki 知识` 范围默认只显示 Wiki 节点。右上勾选「关联」后才显示另一类节点及跨类型引用/双链（11 原始资料库跨类型 7 个目录层）；取消勾选或切换栏目恢复只看自己
- 点击任意目录节点 → **进入该目录**：只显示该目录本身、它的子目录和后代文件节点；再点子目录可继续下钻。顶部面包屑「全部 / gaochao / 非现场管理项目 / …」可点任意层级返回；点「全部」回到默认全量视图
- 目录→子目录/文件用虚线「包含」边（文件的直接父节点是它所在的最深目录）；全部文件默认展开，原有引用/双链边按可见端点显示
- 已移除「返回目录聚合」「展开全部节点」按钮（初始即全展开，不再回到仅目录簇的状态）；进入目录后「关联」开关隐藏，只显示当前目录范围
- 图例区分 Wiki 词条 / 原始资料 / Wiki 目录 / 原始资料目录；目录簇和文件都用圆点，靠大小、标签数量和颜色区分
- 目录图采用语义配色：Wiki 词条蓝、原始资料琥珀橙、Wiki 目录紫、原始资料目录青绿、流程步骤玫红；引用边蓝、Wiki 双链边紫、包含边灰色虚线（目录聚合边保留同类型 relation）
  多级目录（如 `gaochao/非现场管理项目/技能说明`）默认展开得完整；目录标签优先于文件标签，不会被重叠隐藏，目录 tooltip 同时显示完整目录路径
- 侧栏 Wiki 目录/文件支持拖拽：把 Wiki 文件拖到任意文件夹改变 `group`，把文件夹拖到另一文件夹（或拖到「Wiki 知识」区顶层）移动子树；拖到自身/子目录、无变化或目标同名等非法目标不触发请求；成功后刷新并自动展开目标目录
- 拖拽多选：按住 Ctrl/⌘ 点击切换选中并设锚点，Shift 点击当前可见树顺序（Wiki/raw 群组与已展开文件）选择锚点到当前项的连续范围；拖动任一已选项批量移动。选中父目录时自动忽略它内部的已选子项，移动后清空选中；拖到自身/子目录、无变化或目标同名等非法目标不触发/由后端校验
- 侧栏操作约定：拖拽只在同一知识库内生效（跨库目标不放行、不高亮；所有库展开时也可从非当前库拖到它自己的目标，移动按拖拽来源库执行并刷新该库 state）；Esc 或点击侧栏空白清多选；打开右键菜单会清多选（菜单动作只作用于所点条目的单个文件/文件夹）；拖离目标即取消高亮；底栏常驻「Ctrl/⌘ 点击多选 · Shift 连选 · 拖动到文件夹移动」提示；重命名/删除操作统一称「文件夹」
- 节点详情聚焦子图不使用目录聚合；从节点详情返回全局后仍显示当前目录/全部状态
- 无数据时由 `KnowledgeGraphDirectory` 显示空态，并保留 raw 导入入口
- 点击节点可进入节点详情；关闭详情后的聚焦子图只通过引用/双链 2 跳计算
- 实现位于 `knowledgeGraphOption.ts`、`knowledgeDirectoryGraph.ts`、`KnowledgeGraphCanvas.vue`、`KnowledgeGraphDirectory.vue`

## Wiki 双链

生成/编辑的 Wiki 中，`[[另一个 Wiki 标题]]`（支持 `[[标题|显示文字]]`）和 Graphify 输出的相对
`.md` 链接都会解析为 Wiki 之间的“关联”边并去重。查看模式会把 `[[...]]` 渲染成可点击链接，点击
`.md` 链接或双链会在当前页跳到目标词条；词条底部显示“关联 Wiki”和“反向链接”。

## 右键管理

侧边栏树节点支持右键菜单：知识库可重命名/删除，原始资料文件与目录可重命名/删除，Wiki 主题可重命名/删除，Wiki 词条可重命名/删除。删除均有确认提示；生成的 Wiki 删除后，下次重新生成仍可能再次出现。
- 原始资料侧栏：资料分区和任意 raw 目录右键可「新建文件夹」（`raw_directories` 持久化空目录，`name` 为 `父/子` 路径，父目录须存在）；raw 文件可拖到任意 raw 文件夹改变 `source_path`，raw 文件夹可拖到另一文件夹或「原始资料」区顶层，遍历同级冲突/自身子目录会被拦截；新建/重命名/删除支持多级路径并递归处理子树，空目录可创建、重命名、删除、展示（无文件时仍显示 raw 树）
- 每个 raw 目录右键支持「上传文件」「上传目录」：上传 `relative_path` 自动带当前 `目录/` 前缀（上传目录再保留目录内相对子路径），成功后自动展开该目录并显示新文件；raw 分区右键的空态/一直可用的「导入文件 / 导入目录」仍为根目录上传

- 生成 prompt 限定在单篇 Wiki 的标题/摘要/正文，禁止引用其它文档、全局图谱或知识库节点；knowledge 不再展示跨文档引用图

- raw Office 预览复用仓库现有 OfficePreviewFrame + OfficeCLI HTML 引擎（docx/xlsx/pptx）；旧 `.doc/.ppt/.xls` 提示另存；PDF 走 iframe，图片走 img
- 知识 raw 的两个预览位置（raw 详情、Wiki 右栏原文）共用 `KnowledgeRawPreview`，内部渲染统一走 `components/preview/DocumentPreviewBody.vue`；与工作区、项目、技能预览共用展示内核，但保留 knowledge 自己的 API/缓存/加载状态


## ER 图（`er`）view

- `kind=er`：`data.nodes` 是表 → `{id,label,summary,columns:[{name,type,primary_key,nullable,comment}]}`；
  `data.edges` 是表间关系 → `{source,target,relation,source_columns,target_columns,evidence}`，relation 用
  `one_to_one / one_to_many / many_to_one / many_to_many / references`
- 生成说“生成ER图 / 实体关系图”即可走 ER prompt；只基于当前 Wiki 的 SQL/表结构内容
- 大量表：上限 200 表 / 400 关系 / 每表 80 列；旧 ECharts 兜底图只画「表名 + 字段数」表级总览，
  点击表节点或右上 select 看字段（列名/类型/PK/可空/说明）；>40 张表自动切圆形布局，避免力导向过重
- **Archify 渲染（默认）**：激活 ER / architecture / workflow 视图时 `GET /knowledge/wiki/{wiki_id}/views/{view_id}/archify-html`
  把 view 转成对应 Archify JSON（ER：`columns→attributes`，PK/FK/`references`，关系 cardinality/optional；architecture/workflow 直接用已校验的结构化数据并启用自动布局），
  服务端 Node 18+ 运行 `vendor/archify/renderers/{erd,architecture,workflow}/render-*.mjs`，返独立 HTML；前端 `KnowledgeArchifyErdView`
  用 `iframe srcdoc sandbox="allow-scripts"` + CSP（禁网络/iframe/表单，允许 inline style/script 和 data/blob）
  展示，无 same-origin。恢复 Archify 大标题但隐藏副标题，标题与主题/风格/静态/全屏工具栏同一行垂直居中，隐藏 Export 菜单；容器 min-height 撑满 iframe，SVG 顶部对齐不拉伸，工具栏浮在右上。后端无 Node / 转换失败时自动回退 ECharts ER，
  旧字段表保留。相关：`services/archify_erd.py`、`vendor/archify/`
- 相关：`knowledgeErOption.ts`、`knowledgeViewOption.ts`、`KnowledgeViewPane.vue` 的 `knowledge-er-table-detail`


## raw 编译接口（UI 已移除）

- 原始资料侧栏、raw 文件详情、raw 目录右键与分区右键都不再显示「编译为 Wiki」或批量编译入口；raw 区专注上传、新建文件夹、拖拽归类和目录管理
- `POST /knowledge/wiki/compile` 等后端编译接口保留用于兼容，不在原始资料 UI 暴露；不把多个 raw 合并成一篇 Wiki，不跨文档生成视图
- 已有 `llm_wiki`（`source_ids` 引用该 raw）的仍由后端跳过；Graphify 旧页面不算已编译 LLM Wiki
