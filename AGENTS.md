# AGENTS.md

本文件用于说明 ChatData 智能问数模块的开发规范与协作约定。修改前先阅读本文件、根目录 `README.md` 以及相关模块 README。

## 1. 模块范围

当前模块范围：
- 后端应用：`server/apps/chat_data_app/`
- 本体业务域：`server/apps/ontology_app/`（本体建模、治理、对象投影查询与本体内置 MCP；含 `main.py`、`daos/`、`routers/`、`services/ontology/`、本地 `services/{datasource,meta,query,sql_run}/`、`mcp/`、`tests/`）
- 智能体核心域：`server/apps/agent_app/`（data_agent 装配、tools/ 工具、middleware/ 中间件、workspace/ 会话工作区、prompts/ 提示词、run/ 运行时服务、skills/ 技能、context/ 上下文预算；各子包带 README）
- 对话与 LLM/LangGraph 通用能力：`server/utils/`（`llm.py` 模型创建、`llm_json.py` 模型输出 JSON 解析、`conversation.py` 会话管理、`checkpoint.py` 检查点）
- 上传文件服务：`server/apps/chat_data_app/services/agent_run/uploaded_file_service.py`
- 前端页面：`web-vue/src/views/chat-data/`
- 前端路由入口：`web-vue/src/router/index.ts`

各 app 的生产代码不得互相 import；跨 app 公共能力由 `server/utils/` 公共端口提供并由组合根注册（模型运行时、运行配置、项目资产等）。数据源、全局枚举、查询执行属于 `chat_data_app` 的业务能力，不向 `utils` 导出全局 provider；其他 app 如需共享数据，在自己的域内基于同一数据库表实现读取，禁止反向依赖 ChatData 实现。
例外：为支持 `ontology_app` 脱离 `chat_data_app` 独立运行，`ontology_app` 内保留数据源、全局枚举与查询运行时的本地副本（允许与 `chat_data_app` 冗余）；这些副本直接使用共享数据库表、不得反向依赖 `chat_data_app`，详见 `server/apps/ontology_app/README.md`。

如需新增 Agent 或业务模块，需先明确边界，再补充对应 README、路由挂载与环境变量示例。

## 2. 环境搭建

### 2.1 后端
- 入口：`server/main.py`（主应用）；`server/apps/ontology_app/main.py`（本体独立入口）
- 依赖：`server/requirements.txt`
- 环境变量示例：`server/.env.example`

### 2.2 前端
- 入口：`web-vue/`
- 依赖：`web-vue/package.json`
- 环境变量示例：`web-vue/.env.example`

### 2.3 本地进程重载（macOS）
- 本地 gunicorn **不要用 SIGHUP 重载**（`kill -HUP <master>`）：SIGHUP 只重启 worker、不更换 master；在 macOS 上 fork 新 worker 还可能触发 ObjC/Swift 的 fork 安全检查，worker 直接 SIGABRT，日志关键字为 `objc_initializeAfterForkError`。
- 正确方式：Ctrl+C 等 master 完全退出后重新执行启动命令；脚本中用 `kill -TERM <master_pid>` 停止后再拉起。
- 确认 `server/gunicorn.conf.py` 的 `preload_app = False`，启动命令不要加 `--preload`，也不要通过 `GUNICORN_CMD_ARGS` 注入 preload。
- 仅本地临时调试可设置 `export OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES` 绕过检查；该变量只是规避崩溃，不是根因修复，生产环境不要设置。

详细步骤参考：
- `server/README.md`
- `web-vue/README.md`

## 3. 测试与构建

- 后端测试：`cd server && pytest`
- 后端导入检查：`cd server && python - <<'PY'\nimport main\nprint('backend import ok')\nPY`
- 前端构建：`cd web-vue && npm run build-only`
- 前端完整检查：`cd web-vue && npm run build`
- 后端覆盖率命令：`cd server && pytest --cov=apps/chat_data_app --cov=apps/agent_app --cov=apps/ontology_app --cov-report=term-missing`（分支模式与 tests 排除由 `server/.coveragerc` 配置，branch=True）；后端条件覆盖率和行覆盖率目标为95%（多包合并口径）
- sonar代码复杂度要控制复杂度不能大于15，控制好for循环、if-else、except分支复杂度，已有的可以不改，新的功能代码一定要控制
- 单个方法的参数不能大于13: `python /server/apps/chat_data_app/tests/scan_cognitive_complexity.py`
- 复杂度权威口径是 SonarQube Cognitive Complexity（S3776），与 radon 圈复杂度不是同一度量（radon 数决策点，Sonar 按嵌套加罚），radon 全绿不代表 Sonar 达标；本地按 Sonar 口径手动扫描：`cd server && python apps/chat_data_app/tests/scan_cognitive_complexity.py`（纯标准库，支持 `--target`/`--threshold`/`--top`）
- 后端 lint：规则集与豁免见仓库根 `ruff.toml`（bug 级 `F`/`B`/`SIM` + 格式类 `I` import 排序、`W` 行尾空白与文件末行换行；风格类 E501/UP/E402 暂不纳入），**存量必须为零**（不设 baseline）；本地跑 `python scripts/checks/ruff.py`（`--statistics` 看分布）。注意：**F401 不要用 `--fix` 批量删**——本仓存在「为测试 monkeypatch 而有意重导出」的导入，ruff 认不出来，误删会打断测试打桩；确属重导出的加 `# noqa: F401` 并写明理由。同理，`--fix` 只修格式类时必须限定规则（`--select I`），不要裸跑全规则 `--fix`
- lint 手工对拍必须在仓库根执行：`ruff.toml` 的 `src` 按调用方 cwd 解析，换目录会让 `I` 的首方包分类漂移；门禁脚本已钉死 `cwd=REPO_ROOT`，手工复现用 `python -m ruff check --config ruff.toml --no-cache <path>`（不加 `--no-cache` 会读到旧结果，误以为已修）
- 以上检查的唯一本地入口：`scripts/verify`（`--fast` 为改完必跑，`--all` 追加覆盖率/openapi 快照/前端单测与构建）

## 4. 代码风格

- 保持与现有代码一致，优先复用已有结构、命名和工具函数。
- 所有改动控制在当前需求范围内，避免顺手重构无关模块。
- FastAPI 接口和智能体链路优先使用异步实现，避免阻塞主线程。
- Hive direct 等无法真正 async 的同步库调用，使用线程池包裹；后续下线前不做大改。
- 业务库访问建议统一使用 ORM/session；历史手写 SQL 逐步收敛，不在无关需求里大面积改造。
- 所有包导入放在文件头部，避免在函数或类内部 import，除非为了解决明确的循环依赖或可选依赖。
- 模型输出 JSON 的场景，服务端必须做解析校验与失败处理，不能直接信任模型原样输出。
- 异常不能静默吞掉；`except` 后继续流程时，至少记录真实错误信息和必要上下文。
- 智能体消息第一条必须是 system，且只能有一个 system 消息；必须包含 Human 消息。
- 千问 3.5+ 模型对消息格式要求严格，改提示词或消息结构时必须验证。
- 除了SQL运行接口需要把完整错误给用户，其他错误堆栈不要直接返回到前端，做好给用户看的错误提示

### 4.1 核心链路治理

- 智能问数、可视化查询、SQL 查询、看板等共享能力必须复用统一后端结果结构、前端类型和通用组件，不允许在各入口重复拼装一套相似但字段口径不同的逻辑。
- 多执行对象查询结果统一以 `results[]` 表达，每个成员结果至少保持 `member_datasource_id`、`member_name`、`status`、`sql`、`columns`、`data`、`total_count`、`execution_time_ms`、`error` 等字段口径一致；成员成功与否由 `status` 单一表达（`succeeded`/`failed`/`cancelled`/`running`），不使用 `success` 布尔字段；新增字段要同步后端返回、前端 API 类型、页面消费和测试。
- 查询结果展示统一走共享结果组件；如果智能问数、可视化查询、SQL 查询需要新增展示能力，应扩展共享组件和共享类型，而不是在某个入口单独实现 Tab、状态栏、保存到看板、结果解析等逻辑。
- `member_name` 用于用户可见展示；`member_datasource_id` 用于执行对象定位、保存到看板、历史回放、权限校验和必要的 hover 详情，不要在各入口自行拼接成不同的可见标题格式。
- 修改查询执行、结果展示、保存到看板、多数据源执行、历史 SQL 等核心链路时，必须同时 review 后端路由/服务、前端 API/types、智能问数、可视化查询、SQL 查询和看板消费侧，确保字段、状态、执行对象和错误处理口径一致。

### 4.2 公共底座治理

- 同一类底层能力必须只有一个权威入口；不同业务入口只能在编排层分流，不能各自复制一套底层实现。
- 缓存读取、实时访问、同步写入、健康校验等不同语义必须用清晰边界表达，不要用含糊参数或临时分支把多种口径混在同一个调用里。
- 公共能力一旦出现第二套相似实现，应优先收敛公共入口，再继续功能开发。
- 废弃入口和历史兼容逻辑应有明确下线判断；无真实调用或可同步迁移时要清理干净，不要长期保留形成误用。

### 4.3 AI Coding 协作经验

- 开始修改前先找现有权威入口、调用链和测试约束；没有确认前不要新建平行文件、临时 helper 或局部私有实现。
- 做跨入口改动时必须列出受影响的业务入口、公共服务、前端类型/组件和测试；不能只验证当前页面。
- AI 生成代码后必须主动搜索重复实现、越层调用、裸错误码、直接事务提交、旧兼容残留、接口字段口径漂移等治理问题。
- 修改核心链路时必须补充或更新对应测试；只靠手工页面验证不算完成。
- 如果用户中断或回滚后继续讨论，应先确认最新意图和工作区状态，不要把上一轮半成品当成已完成结论继续扩大改动。
- 单个文件后端不要超过2000行，前端不超过3000行
- 拆分 Vue SFC 时不要把外部 `import type` 的 Props 类型直接用于 `defineProps<T>()` / `withDefaults(defineProps<T>(), ...)`；ChatData 会被嵌入到未安装 `typescript` 的内网宿主项目，外部类型会触发 `@vue/compiler-sfc` 加载 TypeScript 并导致编译失败。需要跨文件复用 props 类型时，优先使用运行时 `defineProps({ ... })` 配合 `PropType`，或把 `defineProps` 所需类型保持在当前 `.vue` 文件内。

### 4.4 代码治理底线

- 日志、配置加载、数据库/session、认证/用户信息、统一响应、错误脱敏、SQL 执行结果、执行对象选择等公共基础能力必须只有一个权威入口；新增能力优先扩展现有公共模块，不允许在路由、服务、前端页面或组件里复制一套相似实现。
- 新增接口错误码必须先在统一错误码定义中声明，再在业务响应中引用；错误码数字不允许复用；新增代码不允许直接在 `business_response(code=...)` 中写裸数字。
- 后端统一采用 `routers -> services -> daos -> database` 分层：routers 只做 HTTP 入参、权限入口和统一响应；services 放业务规则、流程编排、事务边界和结果组装；daos 只做数据库读写、SQL/ORM 查询和持久化映射；database 只做 engine、session、事务提交/回滚、连接池和 failover 等基础能力。
- 新代码中 routers 和 daos 不主动 `commit()`；普通事务由 services 编排，database 的 `get_session()` 负责提交/回滚机制。确需分阶段提交时，只能在 service 中显式处理并说明原因。
- 新增或调整功能必须保持清晰分层，外部系统访问放 adapter/client；涉及智能问数、可视化查询、SQL 查询、看板等共享链路时，必须同步检查所有消费侧和必要测试，避免只修一个入口导致口径漂移。

### 4.5 前端层级（z-index）规范

- 跨组件层级的 z-index 一律引用 `web-vue/src/views/chat-data/styles/z-index.css` 中的 `--z-*` CSS 变量（模块内唯一事实来源，随 chat-data 目录拷贝）：样式表写 `z-index: var(--z-*)`，Tailwind 类写 `z-[var(--z-*)]`；EP 组件的 `:z-index` prop 只接受 number，使用 `web-vue/src/views/chat-data/utils/zIndex.ts` 的 `Z_INDEX` 常量镜像，改值必须与 z-index.css 两处同步。
- 2000~2999 是 Element Plus PopupManager 的动态分配区（首个弹层 2001 起递增）：业务整页容器若落在该区间之上，必须同步把依赖的 EP 弹层显式抬高，否则弹窗（含遮罩）会被压在容器之下（参考 `pages/index.vue` 的 MessageBox 修复注释与 `.el-overlay.is-message-box` 规则）。
- 组件内部相对排序的小层级（1~320，如 sticky 表头、局部浮层）不纳入变量管理，直接写数字；新增跨组件层级时必须先在 z-index.css 归位到对应分层再引用，禁止直接写魔法数字。

### 4.6 工程协作纪律（参考 pi.dev AGENTS.md，适配本仓技术栈）

- 用户提问时，**先回答问题**，再做修改或跑实现命令。
- 回应反馈或分析时，先明确说**同意还是不同意**，再说改了什么。
- 解释设计或问题用固定结构：**问题 → 具体例子或短 trace → 方案**，并说明方案为什么必要、哪些是可选复杂度。
- **移除看起来有意图的功能或代码前，先询问**——即使它看起来是死代码；拿不准就标记并留待确认，不静默删除。
- 大范围修改前、修改未完整读过的文件前，**先完整读文件**，不依赖搜索片段下结论；提交前以陌生人视角通读每个改过的文件，不跳读也要能看懂。
- 校验只发生在**信任边界**（pydantic/schema 入口、线上输入）：类型已保证的内部值不再做防御性 isinstance/shape 检查；剩余的运行时检查必须注明它守护的边界。
- 只有一个调用点的单行 helper 直接内联；同一逻辑不写两遍。
- 前端大组件**按概念分文件，不按大小**：一个概念可以长（约 1000 行内合理），出现第二个概念才是分拆理由（Conversation.vue 的教训）。
- 不为了消类型错误而删除功能或降级依赖——升级依赖或修类型，不顺手砍代码。
- 改代码后跑 `scripts/verify --fast`，修完所有 error/warning/info 再提交；创建了测试文件就跑通它。
- 临时脚本写到系统临时目录（如 `/tmp`），运行、按需修改、用完删除；不在 bash 命令里内嵌多行脚本。

## 5. 目录与文件约定

### 5.1 不要随意改动
- 运行产物/缓存：`CHAT_DATA_HOME/`（默认 `chat_data/`，见 `utils/storage_paths.py`）、`server/logs/`、`web-vue/dist/`
- 依赖目录：`web-vue/node_modules/`、`server/venv/`、`__pycache__/`
- 环境文件：`.env`、`*.local`、密钥配置
- 系统文件：`.DS_Store`

### 5.2 新增文件
- 新模块必须带 README。
- 新配置必须补充到对应 `*.env.example`。
- 新接口应与现有 URL 风格、认证方式和返回结构保持一致。

## 6. MySQL 表结构规范

### 必填字段

- `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID'
- `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间'
- `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间'
- `create_by` varchar(255) NOT NULL DEFAULT '' COMMENT '创建人'
- `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称'
- `update_by` varchar(255) NOT NULL DEFAULT '' COMMENT '更新人'
- `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称'

字段语义：
- `create_by`、`update_by` 存用户 ID，用于权限、归属和审计。
- `create_by_name`、`update_by_name` 存用户名，用于前端展示和审计可读性。
- `user_id` 表示业务归属用户，与创建人/修改人不是同一个概念。

### 其他规则

- 除主键 `id` 外，业务字段使用小写下划线命名。
- 不使用外键。
- 不使用 MySQL JSON 字段类型；需要扩展结构时优先使用字符串字段存储 JSON 文本，并在服务端解析校验。
- 每表索引不超过 5 个。
- 组合索引字段不超过 5 个。
- 表名、列名、索引名不超过 32 个字符。
- 唯一索引以 `uniq_` 开头。
- 二级索引以 `idx_` 开头。
- SQL结果以接口数据返回为准，不要私自进行四舍五入或者格式化
- JavaScript 的 Number 不能精确表示超过 2^53 - 1 的整数

## 7. 安全与合规

- 禁止提交真实密钥、Token、账号密码和业务数据。
- 涉及鉴权、CORS、上传大小、HTTP Hive 对接参数时，必须评估联调和生产影响。
- HTTP 调用外部 Hive 服务时，只在边界层转换对方要求的字段命名；项目内部字段保持小写下划线。
- 相关功能不允许SQL注入
- 相关功能不允许横向越权

## 8. 不确定时的处理方式

- 先查：`README.md`、`server/README.md`、`web-vue/README.md`、相关模块 README。
- 再查：入口文件、路由、服务层和测试。
- 仍不确定：记录假设与风险，先询问再改动。

## 9. 文档维护
- 后台管理使用手册
- 普通用户使用手册
- 系统内核链路手册

## 10. 内部依赖模块与接口契约

当前已知的依赖方式：

- **前端**：内网宿主项目整体拷贝 `web-vue/src/views/chat-data/`，该项目的其他组件依赖这份模块
  导出的组件或接口；
- **后端**：目前尚未被其他内部项目直接调用，只有对话相关接口处于对外暴露状态，由拷贝的
  ChatData 前端模块间接使用。

代码只能说明“暴露/导出了哪些模块与接口”，不能说明“实际谁在依赖”；接口维护人要按模块/接口组
维护依赖方。以下契约变化除代码和测试外，还须同步更新契约文档并通知依赖方（版本差异登记在
`server/apps/next_version.md`）。

### 10.1 后端

- 当前后端依赖面仅限**对话相关接口**，以 `/api/chatdata/conversations/**` 为主；具体暴露范围以
  宿主实际调用和网关配置为准。其他接口组（查询/看板、数据源/语义/元数据/本体管理、项目/技能/
  插件/模型/评测、本体 MCP 等）暂未确认被其他内部项目直接使用，不能默认按依赖契约对外承诺。
- 对话相关接口契约以 `server/apps/chat_data_app/tests/api/openapi.json` 对应条目为准，路由聚合在
  `server/apps/chat_data_app/routes.py`，鉴权和权限边界见 `server/README.md` 的「权限边界」。
- 以后有新的接口组被直接依赖时，先把接口组、依赖方和暴露范围补充到本节，再按下面的规则维护。
- 以下变化都算依赖接口变更：路由/方法/路径参数/query/请求体、响应字段与类型、状态码/错误码、
  SSE 事件名与载荷、默认值，以及不移除字段但改变返回内容或裁剪规则的行为变化。

### 10.2 前端

- 当前内网宿主项目的依赖入口：`web-vue/src/views/chat-data/index.ts` 的公开导出：`chatDataRoutes`、
  `ChatDataDialog`、`ChatDataFloat`、`DataAgentPage`，以及 `api` / `types` / `composables` / `utils`
  的既有导出；`api/index.ts`、`types/index.ts` 是兼容导出桶。
- 被依赖的路由/嵌入页面：`pages/index.vue`、`pages/ChatDataDialog.vue`、`pages/ChatDataFloat.vue`。
- 宿主接入契约：`ChatDataDialog` / `ChatDataFloat` 的 props、事件和 `ChatDataOptions` 字段
  （`parentComponentName`、`defaultMode`、`modeLabels`、`hideTabs`、`initialSql`、
  `initialBuilderConfig`、`onSqlChange` 等），以及 `DataAgentPage` 的 props/emits。
- 接入说明以 `web-vue/src/views/chat-data/INTEGRATION.md`（尤其「公开导出与内部边界」）和
  `pages/README.md` 为准；宿主只应依赖稳定入口，不要直接依赖内部组件或实现文件。
- 公开导出名、函数签名、类型定义、组件 props/事件、options 字段、路由路径和主模式行为发生变化，
  均需评估依赖项目/宿主兼容性并更新上述集成文档。

### 10.3 提交流程

- 先判断是否触碰当前已知依赖面（对话相关接口、ChatData 模块导出及宿主接入契约）；未暴露接口
  暂不按依赖契约承诺，但新增暴露面时必须补充本节并确认依赖方。
- 新增可选参数默认保持旧行为，已有字段不随意删除或改变含义。
- 后端接口变化重新生成 OpenAPI 快照；前端公开入口或嵌入契约变化更新 `INTEGRATION.md` /
  `pages/README.md`。
- 在 `server/apps/next_version.md` 登记变更和不兼容点；涉及真实依赖方的按接口组通知并写明适配方式。
- 改完运行 `scripts/verify --fast`；涉及前端嵌入构建契约时再运行 `npm run build-only`。
