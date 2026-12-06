---
name: dashboard-builder
title: 看板构建
description: 将已经确认的只读 SQL 组织成可校验、可预览的看板规格。用户提出生成看板、制作分析面板、编排 KPI/趋势/结构/排行/明细、调整图表或布局时使用本技能。
metadata:
  domain: 数据分析
  category: dashboard_builder
  output_type: dashboard_spec
---

# 看板构建

本技能只负责看板层：分析视角、卡片编排、图表选择、布局、批量校验和预览产物。

看板只接收已经确认的只读 SQL。语义模型、DSL、SQL 生成和数据查询不属于本技能；需要构造或确认 SQL 时，使用当前项目绑定的查询或本体查询工具，并遵守工具返回的 `query_context` 业务规则。

## 边界

- 不读取项目目录，也不假设项目里存在固定的 `semantic/` 或本体目录。
- 不自行拼接数据库连接、用户名、密码或 MCP 地址。
- 不把数据源组 ID、执行成员或用户权限写进看板规格；这些由平台可信运行上下文解析。
- 不编造表、字段、查询结果或执行成功状态。
- 看板规格直接保存每张卡片的只读 SQL；不使用 `semantic_config_id`、`dsl` 或查询结果数据。

## 输入

开始生成前必须具备：

- 用户的分析目标、对象和期望视角。
- 当前平台数据源组上下文。
- 每张卡片已经确认的只读 SQL。
- 查询字段的结果形态，用于判断时间轴、分类轴、数值指标和图表类型。

SQL 必须来自当前项目可信查询工具或用户明确提供。无法确认表、字段或口径时先追问，不要猜。

## 流程

1. 明确看板主题、分析对象和核心问题。
2. 通过当前项目的查询或本体查询工具准备每张卡片的只读 SQL。
3. 按业务目标选择 KPI、趋势、结构、排行、诊断等视角。
4. 生成完整 `dashboard_spec`，每张卡片必须包含：

```text
title
chart_type
layout
sql
```

5. 读取 `references/guide.md`，检查图表、布局、SQL 和样式约束。
6. 一次性调用 `mcp_dashboard_validate(dashboard_spec=dashboard_spec)` 批量校验整份规格。
7. 根据逐卡 `panels`、`warnings` 和执行结果修正完整规格，禁止拆成单卡重复校验。
8. 将草稿写入 `/mnt/user-data/workspace/dashboard_draft.json`。
9. 校验通过后移动到 `/mnt/user-data/outputs/<业务主题>-<唯一后缀>.dashboard.json`。
10. 调用 `present_artifacts` 展示最终 `.dashboard.json`。

详细产物契约和工具顺序见 `references/workflow.md`。

## 设计底线

- 每张卡片必须提供一条只读 SQL。
- 只允许单条 `SELECT` / `WITH ... SELECT`，禁止 DML、DDL 和多语句。
- 趋势图必须有时间维度。
- 排行图必须有排序和限制。
- KPI 通常只展示一个核心指标。
- 明细表用于追溯和诊断，不承担总览职责。
- 默认生成最小可用看板，建议 4-8 张卡片，最多 12 张。
- 卡片中不要写入查询结果数据、`semantic_config_id`、`dsl`、`datasource_id` 或任意新增的图表类型。

## 完成判定

只有同时满足以下条件才算完成：

1. 完整 `dashboard_spec` 已通过一次批量校验。
2. 最终 `.dashboard.json` 已写入 `outputs/`。
3. 已调用 `present_artifacts` 展示预览。
4. 用户已在预览区看到“写入看板”入口。

仅写入草稿、仅执行查询或仅在正文描述卡片都不算完成。

