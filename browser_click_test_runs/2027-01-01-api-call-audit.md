# 2027-01-01 页面点击 → 后台接口调用合理性专项审计

> 主题：不是功能回归，而是逐次点击核对「这次调用是否必要、是否重复、是否无效、是否越层」，对应基线 ST-01 / ST-06 / SYS-02 的接口侧判据。
> 代码基线：`master` HEAD `7bcfe4b5`，工作区干净；入口 `http://localhost:8089/chatdata?parentComponentName=执法检查`，后端 5001 / 前端 Vite 8089，视口 1600×1200，角色：本地默认管理员。
> 采集方式：Playwright 在 `page.on('request')` 按阶段记录全部 `/api/` 请求（含 method、完整 URL、postData、status），必要时注入 `XMLHttpRequest.prototype.open` / `fetch` 调用栈取证。所有操作均为只读或打开弹窗后取消，未写库。
> 证据与脚本：`/tmp/apiaudit/`（`lib.mjs`、`admin_nav2.mjs`、`admin_deep2.mjs`、`biz.mjs`、`biz2.mjs`、`doubleclick.mjs`、`trace.mjs` 及对应 `.out`）。

## 1. 判定口径（6 类）

| 类别 | 定义 |
| --- | --- |
| A 无效调用 | 门禁/校验拦截、取消、关闭、未变更状态下仍发出请求；参数被吞导致错误请求 |
| B 重复调用 | 同一次点击或同一交互窗口内出现相同 `method + 完整 URL`（含 query）≥2 次 |
| C 冗余刷新 | 读取类点击触发无关列表重拉；回访已加载面板重复全量 GET |
| D 越层/不合理入口 | 普通读走 `/admin/**`；只读动作发写方法；绕过公共缓存入口重复拉同一配置 |
| E 并发/竞态 | 快速重复点击缺乏 in-flight 锁，产生重复任务/请求 |
| F N+1 退化 | 列表渲染逐条请求详情 |

重复判据统一按**完整 URL（含 query）**，避免把 `dashboards?scope=mine` 与 `dashboards?scope=public` 误判为重复。

## 2. 测试任务清单（17 组，可复用）

| 组 | 基线编号 | 点击动作 | 期望接口 / 禁止调用 |
| --- | --- | --- | --- |
| T-01 | SYS-02 | 后台管理 11 个导航首次进入、关闭重开、回访 | 仅首次进入发本面板必要 GET；回访 0 请求 |
| T-02 | EVAL-01/06 | 评测切页签、新建评测集弹窗开关、填写记录弹窗开关 | 切页签不重拉；弹窗开关 0 请求 |
| T-03 | SCHED-05/06 | 定时任务连续输入搜索词、新建任务弹窗取消、全局调度开关确认取消 | 无逐字请求；确认弹窗取消不发写请求 |
| T-04 | SET-01/02 | 运行配置连续输入搜索词、覆盖弹窗取消 | 无逐字请求；取消不发 PUT |
| T-05 | SYS-05 | 枚举值选「通用域」 | 保留 `business_domain=` 空参数，只发 1 次 GET |
| T-06 | PROJ-05 | 编辑项目弹窗打开/取消、清空名称保存 | 打开只发选项 GET；空名拦截 0 PUT |
| T-07 | SEM-01/03/18 | 语义建模进入、切换数据源组、切换模型、导入/新建指标弹窗开关、折叠开关 | 弹窗/折叠 0 请求；切换组只发 schema + semantic-configs + 必要字典 |
| T-08 | DS-01/04/12 | 数据源编辑/校验弹窗开关 | 弹窗开关 0 请求 |
| T-09 | SKILL-07 / SYS-06 | 技能总览、插件、大模型搜索输入 | 无逐字重复请求 |
| T-10 | ENT-01 | 顶部模式切换与往返回访 | 只加载目标模式必要资源，无跨模式冗余写操作 |
| T-11 | CTX-05/08 | 新建会话、搜索输入、选中历史会话 | 仅选中会话发 context/history/subagent-tasks/runs |
| T-12 | FILE-04/10 | 展开/收起工作区、点击文件 | 展开与收起 0 请求；点击文件按需读内容 |
| T-13 | SKILL-01/03 | 技能管理弹窗开关、分类切换 | 打开 1 次 `GET /skills`，切分类 0 请求 |
| T-14 | BI-01/02/04/05 | 加维度/指标、改聚合、预览 SQL、重置 | 仅预览发 1 次 compile POST，其余 0 请求 |
| T-15 | SQL-01/04/08 | 进入 SQL 模式、快捷查询、收藏弹窗 | 进入只拉必要配置与收藏，弹窗 0 请求 |
| T-16 | DB-01/04 | 进入看板、新建看板弹窗取消 | 进入加载看板与面板数据；取消 0 写请求 |
| T-17 | ST-01 | 快速双击预览 SQL、编辑项目弹窗 | 双击仅产生 1 次有效请求 |

## 3. 验证矩阵（真实点击 + 请求采集）

| 组 | 结果 | 关键证据 |
| --- | --- | --- |
| T-01 | PASS | 11 项导航首次进入各 1~5 条必要 GET；回访「评测/数据源/语义建模/定时任务」均 0 请求；符合 SYS-02「首次进入加载、切换后不重复请求」 |
| T-02 | PASS | 评测切 tab 0 请求；新建评测集弹窗开关 0 请求 |
| T-03 | PASS | 连续输入「测/测试/测试用」0 请求；新建任务弹窗与调度确认弹窗取消均 0 写请求 |
| T-04 | PASS | 连续输入「C/CH/CHAT」0 请求；覆盖弹窗取消 0 写请求；搜索回车仅 1 次 `GET /admin/settings?keyword=...` |
| T-05 | PASS | 仅 1 次 `GET /admin/meta/enums?business_domain=` |
| T-06 | PASS | 编辑弹窗打开发 `GET /admin/plugins?limit=200&offset=0` + `GET /admin/projects/source-specs`（选项依赖，合理）；空名保存 0 PUT；取消 0 写请求 |
| T-07 | **FAIL（B 类）** | 导入/新建指标/折叠开关 0 请求；但进入语义建模与切换数据源组时同一 `GET .../tables/{table}/column-dicts` 连发 2 次 → DEF-API-01 |
| T-08 | PASS | 编辑/校验弹窗开关 0 请求 |
| T-09 | PASS | 插件/技能/大模型连续输入 3 字符均 0 请求 |
| T-10 | **FAIL（D 类）** | 本体建模走 `/admin/meta/ontology/*` 属 SYS-02 管理端能力，合理；但每次切回可视化查询/SQL查询重复 `GET /config`，绕过模块级缓存 → DEF-API-02 |
| T-11 | PASS | 选中会话仅发 context / history / subagent-tasks / runs / inputs 共 5 条必要 GET；新建与搜索 0 请求 |
| T-12 | PASS | 工作区展开/收起/点击文件 0 冗余请求 |
| T-13 | PASS | 打开 1 次 `GET /skills?scope=all`，分类切换与关闭 0 请求 |
| T-14 | PASS | 加维度、加指标、改聚合、重置均 0 请求；预览 SQL 1 次 `POST /compile-semantic-builder-sql` |
| T-15 | PASS | 进入仅 `GET /query-favorites?query_type=sql` + `GET /config`（重复项见 DEF-API-02）；快捷查询/收藏弹窗 0 请求 |
| T-16 | PASS | 进入看板发 `GET /dashboards?scope=mine`、`?scope=public`、`GET /dashboards/{id}` 与 `POST /dashboards/{id}/panels/execute-batch`（`loadDashboard` 首屏面板加载，合理）；新建弹窗取消 0 写请求 |
| T-17 | PASS | 快速双击「预览SQL」仅 1 次 compile POST；快速双击「编辑项目」仅 1 组选项 GET |

零 `pageerror`、零失败业务请求（审计中 `status=[?]` 均为切换过早导致响应尚未返回的连接状态，非报错）。

## 4. 缺陷与观察项

### DEF-API-01（B 类重复调用，低severity）

- 现象：进入语义建模页或切换数据源组时，`GET /api/chatdata/admin/datasources/{ds}/tables/{table}/column-dicts` 对同一表连续发出 2 次（`admin_nav2`、`admin_deep2`、`trace` 均复现；`trace` 中曾出现 `shipments/column-dicts ×2`）。
- 调用栈取证：`SemanticConfigPanel.vue` → `refreshFieldColumnDictVisibleMap()` → `getAdminDatasourceTableColumnDicts()`（`api/chatdata.ts:263`）。
- 根因：`SemanticConfigPanel.vue:1872` 的 watch 签名包含 `configId` 与 `scope`（含物理列），表结构异步返回前后签名变化各触发一次 `loadFieldRows()` → `refreshFieldColumnDictVisibleMap()`（`:1774`）；`:1681` 的 `columnDictLoadSeq` 只用于丢弃旧响应，**没有对相同 `(datasourceId, tableName)` 做在途去重或结果缓存**。可对照 `composables/useColumnDictCache.ts:26-45` 已有的 `tableColumnDictLoading` 在途集合。
- 修复建议：在 `refreshFieldColumnDictVisibleMap` 内按 `(datasourceId, tableName)` 对 `getAdminDatasourceTableColumnDicts` 做在途去重并缓存成功结果，`handleColumnDictSaved`（`:1746`）后按 key 失效。注意 `useColumnDictCache.ts` 绑定的是业务端 `getDatasourceTableColumnDicts`（`api/chatdata.ts:242`），与此处管理端接口（`:263`）虽返回结构相同但 URL 前缀不同，不可直接跨层复用其缓存实例，只需沿用相同的在途 Set 模式。

### DEF-API-02（D 类重复调用 + 违反公共能力单一入口，低severity）

- 现象（复测订正）：同一会话内 `GET /api/chatdata/config` 共发 3 次——首屏 `useModelOptions.ts` 1 次（合理的首次加载），首次进入「可视化查询」、首次进入「SQL查询」时各多拉 1 次；之后在 6 个模式间来回切换 10 次均不再新增 `/config`。**原记录「每次切回都发」表述不准确**，实际是「首次挂载 BI / SQL 组件时绕过模块级缓存各多拉 1 次」，仍属同会话重复请求同一静态配置。
- 调用栈取证（`retest_config.out`）：`useModelOptions.ts:18:21`（首屏）、`loadRuntimeConfig (useQueryBuilderExecution.ts:90:24)`、`loadRuntimeConfig (SqlEditor.vue:263:26)`。
- 根因：`composables/useModelOptions.ts:10-20` 已把 `config` 提升到模块级并做 `inflight` 去重，注释明确说明是为避免「新建任务/重挂载时重复请求 `/config`」；但 `components/SqlEditor.vue:330` 与 `components/QueryBuilder/composables/useQueryBuilderExecution.ts:132` 各自复制了一份 `loadRuntimeConfig()` 直接调用 `getChatDataConfig()` 读取 `query_cache_enabled`，绕开模块级缓存。`QueryBuilder/index.vue:9` 还存在未使用的 `getChatDataConfig` 导入。
- 修复建议：把 `query_cache_enabled` 纳入 `useModelOptions` 的模块级 `config`，两处 `loadRuntimeConfig` 改为消费同一份缓存，并清理多余导入。

### OBS-API-01（可接受，非单次点击重复）

- 切模式往返会重拉 `/datasources/{ds}/schema`、`/query-favorites?...`、`/tables/{table}/column-dicts`：组件重挂载后的刷新语义，单一交互窗口内无重复，未发现副作用。

### OBS-API-02（非点击触发）

- 后台管理弹窗打开时，背后主会话页仍按 30s 间隔轮询 `GET /conversations?agent_id=chat_data&page=1&page_size=20&view=grouped`（`ChatDataConversation.vue:626` `startRunStatusPolling(active ? 5000 : 30000)`），用于 CTX-09 后台状态刷新。属设计行为；如需进一步降噪，可在管理弹窗打开期间暂停该轮询，非本轮点击缺陷。

## 5. 未覆盖项

- 本轮不触发真实写操作（创建/保存/删除/执行查询/发布），因此 ST-01 中「保存/同步/删除/发布按钮快速重复点击」的写幂等性未在浏览器实测，需由测试人员在测试环境执行（对应基线 §6.3）。
- 多角色（USER_A / USER_B / NO_SCOPE_USER）的接口越权调用不在本地范围。
- 本体建模、数据血缘等子面板内部点击未逐项展开，仅审计了进入时的 3 条 `/admin/meta/ontology/*` GET。

## 6. 复测确认（两项缺陷均为真问题）

复测脚本与输出：`/tmp/apiaudit/retest_confirmed.mjs|.out`、`retest_config.mjs|.out`、`retest_repeat.mjs|.out`；Playwright + `addInitScript` 注入 XHR 调用栈探针，复测期间零 `pageerror`、零写请求、环境无残留。

| 缺陷 | 复测方法 | 结果 |
| --- | --- | --- |
| DEF-API-01 | 3 轮独立浏览器上下文，各进入「后台管理 → 语义建模」；另测数据源组切换与回访 | **3/3 稳定复现**，每轮 `GET .../tables/shipments/column-dicts` 发 2 次（间隔 +32ms / +55ms / +2ms，完整 URL 一致、调用栈同为 `SemanticConfigPanel.vue` 的 `refreshFieldColumnDictVisibleMap`）；切到 `cloud4db` 亦复现 `auth_group_permissions/column-dicts ×2`（+14ms）；回访语义建模 0 请求 |
| DEF-API-02 | 3 轮独立浏览器上下文，首次进入 BI / SQL，再在 6 个模式间切换 10 次；打印每笔 `/config` 调用栈 | **3/3 稳定复现**，每轮 `/config` 固定 3 次：`useModelOptions.ts` 1 + `useQueryBuilderExecution.ts:loadRuntimeConfig` 1 + `SqlEditor.vue:loadRuntimeConfig` 1；后续 10 次切换 0 新增。确认绕过模块级缓存成立，同时订正「每次切回都发」为「首次挂载 BI / SQL 时各多拉 1 次」 |

结论：两项均确认为真实问题（低危、只读、不产生脏数据），且非偶发；缺陷描述以本节订正后的口径为准。

补充确认（`/tmp/apiaudit/retest_final.mjs|.out`，页面内 XHR `load` 钩子直接比对响应体）：

| 请求 | 次数 | HTTP 状态 | 响应长度 / FNV 哈希 | 结论 |
| --- | --- | --- | --- | --- |
| `GET /config` | 3（来源 `useModelOptions.ts`、`useQueryBuilderExecution.ts`、`SqlEditor.vue` 各 1） | 200 ×3 | 2050 / `23ff883` ×3 | 三笔响应完全一致，后两笔纯冗余；`ChatDataRuntimeConfig`（`api/agent.ts:345`）已含 `query_cache_enabled`，`useModelOptions` 缓存的 `config` 可直接复用 |
| `GET .../admin/datasources/{ds}/tables/shipments/column-dicts` | 2（间隔 105ms） | 200 ×2 | 132 / `b44448ff` ×2 | 两笔响应完全一致，纯重复只读请求；`SemanticConfigPanel.vue` 的 `columnDictLoadSeq` 仅丢弃旧响应，无在途去重或结果缓存 |
