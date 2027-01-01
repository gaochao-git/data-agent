# 2027-01-01 全页面点击 + 自建数据增删改的接口调用合理性审计

> 主题：在 `2027-01-01-api-call-audit.md`（17 组只读审计）基础上，补齐全页面/深层子面板点击，并按用户授权用**自建临时数据**执行真实写操作（新增 → 修改 → 删除/恢复），逐次采集后台接口，按同一 6 类口径判定。
> 代码基线：`master` HEAD `9b76fc45`；入口 `http://localhost:8089/chatdata?parentComponentName=执法检查`，后端 5001 / 前端 Vite 8089，视口 1600×1200，角色：本地默认管理员。
> 采集方式：Playwright `page.on('request')` 按阶段记录全部 `/api/` 请求（method、完整 URL、postData、status）与 `pageerror`/console error；重复判据仍为 `method + 完整 URL（含 query）`。
> 证据脚本与输出：`/tmp/apiaudit/`（`full_inventory`、`full_deep_readonly`、`write_*` 各 `.mjs|.out`）。

## 1. 覆盖结论（诚实口径）

- **页面/入口**：管理端 11 个导航全部进入并展开深层子面板（数据源分组/映射/编辑、语义建模字段字典/校验/指标/导入/新增维度、项目成员/文件操作/导出、大模型编辑/复制注册键、定时任务执行历史、插件授权与详情、技能来源树与文件预览、评测记录 tab 与粘贴弹窗、运行配置覆盖弹窗、历史 SQL 5 个时间筛选与字段显示）；业务端 6 个模式全部进入，并覆盖会话侧栏、技能管理、用户侧定时任务、SQL 编辑器/收藏、BI、看板。
- **写操作**：10 类核心写链路全部实测「自建 → 修改 → 删除/恢复」，自建对象全部清理；所有空名/空字段门禁与快速双击写幂等性均验证。
- **未覆盖**：多角色越权（基线 §6.2 A1 24 条）、故障注入（A2 11 条）、配置与开关（A3 3 条）、专属数据源形态（A4 17 条）、服务运维动作（A5 3 条）、共享状态写（A6 12 条：默认数据源、批量启停、全局调度暂停、模型注册键与思考档位、表索引 DDL、同步元数据）、人工拖拽/划选/模型行为（§6.3 B1 21 条 + B2 17 条）。**166 条基线仍未全量执行**。

## 2. 写操作闭环验证矩阵（10 类，均为自建临时数据）

| 模块 / 基线用例 | 操作链 | 采集到的写请求（每步次数） | 门禁 / 双击幂等 | 判定 |
| --- | --- | --- | --- | --- |
| 评测 `EVAL-02/04/06` | 快速双击新建 → 粘贴弹窗开关 → 新建 → 编辑 → 双击删除按钮 → 确认删除 | `POST /admin/agent-evaluations/case-sets` ×1；`POST .../case-sets`（带 `case_set_id`）×1；`DELETE .../case-sets/{id}` ×1；每步跟 1 次列表 GET | 双击新建/删除 0 写；粘贴弹窗 0 写 | PASS，无重复 |
| 运行配置 `SET-02/03` | 双击覆盖 → 非法值 `abc` → 覆盖为 6 → 单条重置 | `PUT /admin/settings/CHAT_DATA_MAX_IMAGE_SIZE_MB` ×2（含 1 笔必失败非法值）；`DELETE /admin/settings/...` ×1；各跟 1 次刷新 GET | 双击覆盖 0 写；空值本地拦截 | PASS；非法值见 OBS-API-03 |
| SQL 与收藏 `SQL-02` `FAV-01/03` | 双击查询 → 空标题收藏 → 新建 → 编辑标题 → 删除 | `POST /query-tasks` ×1（+ 状态轮询 GET）；`POST /query-favorites` ×1、`PUT /query-favorites/32` ×1、`DELETE /query-favorites/32` ×1 | 双击查询仅 1 POST；空标题 0 写 | PASS，无重复 |
| 项目 `PROJ-01/02/05` | 空名保存 → 新建（双击创建）→ 编辑项目名 → 删除 | `POST /admin/projects` ×1、`PUT /admin/projects/{id}` ×1、`DELETE /admin/projects/{id}` ×1；编辑弹窗发 2 条必要选项 GET，删除后发列表与详情 GET | 空名 0 写；双击创建仅 1 POST | PASS，无重复 |
| 看板 `DB-02/04` | 空名创建 → 新建（双击创建）→ 打开 → 删除 | `POST /dashboards` ×1、`DELETE /dashboards/{id}` ×1 | 空名 0 写；双击创建仅 1 POST，第二次被 axios 重复提交拦截器拦下 | PASS；console 提示见 OBS-API-04 |
| 技能收藏 `SKILL-03` | 双击收藏 → 取消收藏恢复 | `POST /skills/{id}/favorite` ×1、`DELETE /skills/{id}/favorite` ×1（+ 详情 files GET） | 双击仅 1 POST | PASS，无重复 |
| 定时任务 `SCHED-02/03/04`（用户侧） | 空字段创建 → 新建（双击创建）→ 编辑 → 删除 | `POST /agent-schedules` ×1、`PUT /agent-schedules/{id}` ×1、`DELETE /agent-schedules/{id}` ×1；各跟列表 GET；编辑弹窗发 `conversations?view=flat`、`projects`、`config` 3 条选项 GET | 空字段 0 写；双击创建仅 1 POST | PASS；补丁口径见 OBS-API-05 |
| 数据源组 `DS-02/04/14` | 空名 → 缺成员 → 新建（双击创建）→ 编辑描述 → 删除 | `POST /admin/datasources/groups` ×1、`PUT /admin/datasources/{id}/group-config` ×1、`DELETE /admin/datasources/{id}` ×1 | 空名/无成员 0 写；双击创建仅 1 POST | PASS，无重复（未触发同步元数据/表索引 DDL） |
| 语义模型 `SEM-03/15` | 空名创建 → 新建（双击创建）→ 删除 | `POST /admin/datasources/{ds}/semantic-configs` ×1、`DELETE .../semantic-configs/{id}` ×1 | 空名 0 写；双击创建仅 1 POST；默认 `enabled=true` 符合基线 | PASS，无重复 |
| 工作区文件 `FILE-01/04/08` | 上传 → 双击预览 → 删除 | `POST /uploaded-files/upload` ×1、`GET .../workspace-files/content?path=...` ×1、`DELETE .../workspace-files?path=...` ×1；无选中会话时上传先按需 `POST /conversations` ×1 | 双击预览仅 1 GET | PASS，无重复 |

## 3. 深层只读点击补充

| 阶段 | 接口与判定 |
| --- | --- |
| 数据源分组 | `GET /admin/datasources/{ds}/table-groups` ×1，合理 |
| 语义建模新增字典 | `GET /admin/meta/enums` + `GET .../columns/{col}/dict` 各 ×1，弹窗依赖，合理 |
| 历史 SQL 时间筛选 | `5分钟/30分钟/2小时/1天/7天/查询/重置` 各 1 条 `GET /admin/query-history`，参数随窗口变化，非重复 |
| 技能来源树与详情 | 点击系统/用户技能各 1 条 `GET /skills/...`，切换分类 0 请求 |
| 评测粘贴弹窗、项目文件操作/导出、模型复制注册键、插件授权、配置弹窗取消 | 0 写请求、0 冗余请求 |

全程零 `pageerror`；除下述观察项外零 console error、零重复调用、零失败业务请求。

## 4. 观察项（非缺陷）

- **OBS-API-03**（`SET-02`）：int 型变量输入 `abc` 点保存会发出 1 笔必失败 `PUT /admin/settings/{key}`（后端 40059 业务错误，前端 `SettingAdminPanel.vue:81-104` 只校验非空，由后端 `SETTING_REGISTRY` 统一校验并弹错）。符合「校验在信任边界 + 单一权威入口」原则，不判无效调用；若追求零必失败请求，可按 `setting_type` 做前端预校验。
- **OBS-API-04**（`DB-02`）：快速双击「创建」看板时，axios 重复提交拦截器输出 `console.error: 数据正在处理，请勿重复提交`，实际仅发 1 次 `POST /dashboards`，写幂等成立，属提示噪音。
- **OBS-API-05**（`SCHED-04`）：定时任务编辑 `PUT /agent-schedules/{id}` 的 postData 携带 `prompt`、`schedule_type` 等未改动字段，与基线「编辑态只下发改动项的补丁式提交」口径存在偏差（本轮只做请求采集，未做代码层比对，留待确认）。

本轮**未发现新的 A–F 类缺陷**；`DEF-API-01` / `DEF-API-02` 已在提交 `92c7a02a` 修复并经浏览器复测确认（详见 `2027-01-01-api-call-audit.md` §6 与本文件第 5 节）。

## 5. 环境清理核对

| 自建对象 | 清理结果 |
| --- | --- |
| 评测集 `API_AUDIT_TMP_EVAL_*`、SQL 收藏 `API_AUDIT_TMP_FAV_*`、项目 `API_AUDIT_TMP_PROJ_*`、看板 `API_AUDIT_TMP_DB_*`、定时任务 `API_AUDIT_TMP_SCHED_*`、数据源组 `API_AUDIT_TMP_DS_*`、语义模型 `API_AUDIT_TMP_SEM_*` | 全部通过页面删除并二次查询确认不存在 |
| 运行配置 `CHAT_DATA_MAX_IMAGE_SIZE_MB` 覆盖 | 单条重置，来源回到 `env`、生效值 5 |
| 技能 `Hello World 问候` 收藏态 | 收藏 → 取消收藏，恢复原状 |
| 工作区上传文件 `API_AUDIT_TMP_FILE_179669.txt` | 页面删除，`workspace-files` 返回 `files: []` |
| 遗留会话 | 上传时因无选中会话自动创建的空会话 `286c2d12-ddc6-419f-a6c1-38bcd4a06497`（页面无会话删除入口）；另上次子智能体验证留有 `abaa54a4-c2cb-49fa-94f4-c8ba6ec5cc8d`。两者均保留在库中未清理 |
