# 基于本体的备付金风险分析智能体

**v0.4 · 13 个核心业务对象 + 4 个风险分析对象 = 17 个对象**

按业务语义抽象，不按源表逐表建模。原始表只是后续 ETL 抽取、清洗、映射到这些业务对象的来源。

## 17 个对象

### 核心业务本体（13）

**实体（5）**

1. 支付机构
2. 客户
3. 特约商户
4. 清算机构
5. 备付金账户

**事件（8）**

6. 收单交易
7. 备付金账户流水
8. 分类账入金
9. 分类账出金
10. 分类账调账
11. 分户账入金
12. 分户账出金
13. 分户账调账

### 风险分析层（4）

14. 指标定义（`meta_data_element`，28 行）
15. 预警规则（`pub_alert_rule`，3 条示例规则）
16. 预警事件（`pub_alert_event`，3 条示例事件）
17. 清算对账批次（清算机构提供的对账数据；当前为待接入草案）

指标、规则、预警与对账在独立的风险分析层，不混入业务运行主图；业务主图仍保持 5 实体 + 8 事件。风险分析层中，指标定义、预警规则为定义型实体，预警事件、清算对账批次为事件。
余额快照、备付金月报、ACS 账户余额、待结算资金账户余额不在核心业务本体，属于后续指标/观测层。

## 当前关系

- 共 26 条关系；图上边标签采用目标侧 noun phrase，关系详情同时展示两侧 display name
  - **20 条已验证**
    - 业务本体内：16 条（16 条按 `org_code`、`customer_id`、`merchant_key`、`clear_org`、`bank_account` 对齐 Hive 快照，覆盖 100%，0 孤儿）
    - 风险分析层：4 条
      - `预警规则 → 预警事件`（`rule_code`）
      - `预警规则 → 指标定义`（`shared_code`）
      - `预警事件 → 支付机构`（`org_code`）
      - `预警事件 → 指标定义`（`shared_code`）
  - **6 条候选**
    - 4 条：`备付金账户流水 → 分类账 / 分户账入金、出金` 的“流水分流”关系，来自原图候选人关系
    - 2 条：`清算对账批次 → 支付机构 / 清算机构`；预期按 `org_code`、`clear_org` 关联，对账数据尚未接入，未做 join-key 快照验证
- 边颜色 = 关系分组：实体—实体 4 条 `#0f766e`，实体—事件 12 条 `#2563eb`，事件—事件 4 条 `#c66818`，风险分析层 6 条 `#0e7490`
- 所有关系统一实线；验证状态见关系详情
- 清算机构仍只保留一条与支付机构的对账关系（`对账的清算机构`）；清算对账批次作为独立对账证据对象，不改变原有的清算机构—支付机构关系
- 支付机构直接关联其执行的分户账入金/出金/调账，以及分类账入金/出金/调账事件（按 `org_code`）

## 页面

- 页面不再显示「本体图谱」标签；共享属性、建模体检、Action Types 入口仍隐藏
- 顶部显示 **17 个对象类型 · 26 条关系（20 条已验证） · 201 个属性**
- 右侧默认显示「备付金风险分析流程」架构图：任务入口是预警事件，智能体接收预警规则、指标定义、支付机构业务本体、清算对账批次与业务数据，生成《备付金风险分析报告》；侧边栏加宽至约 600–720px，按「左侧业务本体/分析技能 — 中间任务入口/智能体 — 右侧分析报告」布局；五条流程连接线用 SVG 按元素实际位置绘制（派发、本体/技能加载、数据查询、生成），窗口变化会重新对准
- 底部「业务数据」用四个独立区域展示四类数据：支付机构上报数据、清算机构对账数据、指标规则数据、预警数据
- 左、右标题顶部对齐，标题下方用贯通分隔线划分内容区
- 节点为「图标 + 对象名 + 类型标签」卡片：
  - 实体类型：玫红 `#be123c`
  - 事件类型：紫色 `#7c3aed`
  - 风险分析层：青色 `#0e7490`；节点类型标签仍为「实体类型 / 事件类型」
- 节点可拖拽调整布局，位置自动保存在本机浏览器（布局缓存已升级为 v3）；底部「恢复默认布局」可复位
- 滚轮缩放、空白处拖拽平移、点击节点看属性与关联、点击关系看 join key 与证据
- 风险分析层默认与业务本体同图显示，可用顶部搜索定位对象

## 源表到目标对象的映射（待 ETL）

| 目标对象 | 当前来源（待抽取/清洗） |
|---|---|
| 支付机构 | `obj_payment_institution_view`（来自 I07） |
| 客户 | `obj_customer_view`（来自 I01） |
| 特约商户 | `obj_merchant_view`（来自 I05） |
| 清算机构 | `clear_org` 值域派生（10/11/12，无独立名称主档） |
| 备付金账户 | i27 流水按 `org_code + bank_account` 去重派生 |
| 收单交易 | `obj_acquiring_transaction_view`（I30/I31/I32 合并） |
| 备付金账户流水 | i27_reserve_fund_account_flow |
| 分类账入金 | i12_classified_ledger_in |
| 分类账出金 | i14_classified_ledger_out |
| 分类账调账 | i13_classified_ledger_adjustment |
| 分户账入金 | i19_customer_ledger_in |
| 分户账出金 | i21_customer_ledger_out |
| 分户账调账 | i20_customer_ledger_adjustment |
| 指标定义 | `meta_data_element`（数据元口径目录，28 行） |
| 预警规则 | `pub_alert_rule`（3 条示例规则） |
| 预警事件 | `pub_alert_event`（3 条示例事件） |
| 清算对账批次 | 清算机构提供的对账数据（尚未接入 `poc_test`；字段为接入前草案） |

## 关键质量事实

- 17 个对象：14 个候选键通过 Hive 快照唯一性校验，3 个未通过（分类账入金、分类账出金、清算对账批次）
- 201 个属性：173 个业务字段 + 28 个 `reservedN` 预留字段
- 20 条已验证关系 + 6 条候选关系；全部 26 条默认可见
- 预警规则/预警事件来自 Hive `poc_test` 的 3 条示例数据；指标定义来自 28 行 `meta_data_element`；对账批次尚未接入，无法校验
- 校验基于 Hive `poc_test` 当前快照，不是生产全量数据；所有对象类型仍是 `draft`

## 为什么按这个方式建模

- Palantir 的 Ontology 是组织决策的统一模型，包含 Data / Logic / Action / Security；规则也是 Ontology 对象，预警可以成为对象并触发动作
- 核心业务对象回答“业务怎么运行”；指标、规则、预警和对账证据回答“为什么预警、怎样证明”
- 智能体下钻路径：**预警事件 → 预警规则 → 指标定义 → 支付机构等业务对象 → 业务事件明细 → 清算对账证据 → 风险结论**
- 对账批次当前仅给出预期 join key，不提前宣称已验证；数据接入后再做覆盖率与基数校验

依据的本地文档：

- [Ontology core concepts](/Users/gaochao/work/git_repo/data-agent/docs/palantir-ontology/ontology/core-concepts.md)
- [Why create an Ontology](/Users/gaochao/work/git_repo/data-agent/docs/palantir-ontology/ontology/why-ontology.md)
- [Ontology best practices](/Users/gaochao/work/git_repo/data-agent/docs/palantir-ontology/ontology/ontology-best-practices.md)
- [Ontology anti-patterns](/Users/gaochao/work/git_repo/data-agent/docs/palantir-ontology/ontology/ontology-anti-patterns.md)

## 文件

| 文件 | 说明 |
|---|---|
| [`index.html`](./index.html) | 离线交互式本体图谱（业务本体 + 风险分析层） |
| [`ontology.json`](./ontology.json) | 17 个对象、属性、关系与诊断 |
| [`preview.png`](./preview.png) | 当前主图截图 |
