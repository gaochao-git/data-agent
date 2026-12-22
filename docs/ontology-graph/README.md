# 备付金业务运行本体图谱

**v0.3 · 业务运行本体（13 个对象 = 5 个实体 + 8 个事件）**

按业务语义抽象，不按源表逐表建模。原始表只是后续 ETL 抽取、清洗、映射到这些业务对象的来源。

## 13 个目标业务对象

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

余额快照、备付金月报、ACS 账户余额、待结算资金账户余额不在核心业务本体；它们属于后续指标/观测层。预警规则和预警事件属于规则层/观察层，也不在主图。

## 当前关系

- 共 20 条业务关系。图上边标签采用目标侧 noun phrase（如「服务的客户」「开立的备付金账户」「对账的清算机构」），关系详情同时展示两侧 display name（fromDisplayName / toDisplayName）
  - 16 条已验证：按 `org_code`、`customer_id`、`merchant_key`、`clear_org`、`bank_account` 对齐 Hive 快照，覆盖 100%，0 孤儿
  - 4 条候选：`备付金账户流水 → 分类/分户账入金/出金` 的“流水分流”关系，来自原图候选人关系；图上统一用实线显示，验证状态见关系详情
- 边颜色按两端类型区分：实体—实体 4 条 `#0f766e`，实体—事件 12 条 `#2563eb`，事件—事件 4 条 `#c66818`（流水分流）
- 清算机构**先只保留一条**与支付机构的对账关系，不再连接分类账/分户账入金、出金事件；后续需要时再补
- 支付机构直接关联其执行的分户账入金/出金/调账，以及分类账入金/出金/调账事件（按 `org_code`）
- 默认显示全部 20 条
- 关系 detail 中的 EVIDENCE 标为 business-key，不再以 column_reference / FK 指代全部验证关系

## 当前页面

- 只保留「本体图谱」一个视图；共享属性、建模体检、Action Types 入口已移除
- 节点为「图标 + 对象名 + 类型标签」卡片：**实体类型用玫红色 `#be123c`，事件类型用紫色 `#7c3aed`**，卡片类型标签统一为「实体类型 / 事件类型」；顶部图例显示实体类型 5 / 事件类型 8
- 节点可拖拽调整布局，位置自动保存在本机浏览器；底部「恢复默认布局」可复位
- 节点不显示 `iXX / 字段数`
- 滚轮缩放、空白处拖拽平移、点击节点看属性与关联、点击关系看 join key 与证据

## 源表到目标对象的映射（待 ETL）

| 目标业务对象 | 当前来源（待抽取/清洗） |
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

这些对象与关系是按业务语义定义的目标模型；后续从原始表抽取、清洗后再做字段映射、主键验证和数据质量校验。

## 关键质量事实

- 13 个对象：11 个候选键通过 Hive 快照唯一性校验，2 个未通过（分类账入金、分类账出金）
- 141 个属性：113 个业务字段 + 28 个 `reservedN` 预留字段
- 16 条已验证关系 + 4 条候选关系；全部 20 条默认可见
- 校验基于 Hive `poc_test` 当前快照，不是生产全量数据；所有对象类型仍是 `draft`

## 为什么按这个方式建模

- Palantir 的 Ontology 是组织的数字孪生，Object Type 表示组织中的 **entity 或 event**；先识别真实世界对象，再映射数据，而不是照着源表复制 schema
- Palantir 强调把 **identity** 和 **observation** 分开；余额快照属于观察值，不应混进核心业务运行对象
- 建模要以业务问题（预警事件下钻）为驱动：业务本体先定义实体、业务事件和它们的关系；规则和预警事件作为决策/观察层，再从事件下钻回业务本体与事实明细

依据的本地文档：

- [Ontology core concepts](/Users/gaochao/work/git_repo/data-agent/docs/palantir-ontology/ontology/core-concepts.md)
- [Why create an Ontology](/Users/gaochao/work/git_repo/data-agent/docs/palantir-ontology/ontology/why-ontology.md)
- [Ontology best practices](/Users/gaochao/work/git_repo/data-agent/docs/palantir-ontology/ontology/ontology-best-practices.md)
- [Ontology anti-patterns](/Users/gaochao/work/git_repo/data-agent/docs/palantir-ontology/ontology/ontology-anti-patterns.md)

## 文件

| 文件 | 说明 |
|---|---|
| [`index.html`](./index.html) | 离线交互式业务本体图 |
| [`ontology.json`](./ontology.json) | 13 个业务对象、属性、关系与诊断 |
| [`preview.png`](./preview.png) | 当前主图截图 |
