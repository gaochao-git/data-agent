---
name: dashboard-builder
title: 看板构建
description: 将已经确认的分析查询定义组织成可校验、可预览的看板规格。用户提出生成看板、制作分析面板、编排 KPI/趋势/结构/排行/明细、调整图表或布局时使用本技能。
metadata:
  domain: 数据分析
  category: dashboard_builder
  output_type: dashboard_spec
---

# 看板构建

本技能只负责看板层：分析视角、卡片编排、图表选择、布局、批量校验和预览产物。

指标口径、语义模型、DSL 生成和数据查询不属于本技能。需要构造或确认查询定义时，先加载当前可用的数据查询技能，由查询技能产出每张卡片的 `semantic_config_id` 和 `dsl`。

## 边界

- 不读取项目目录，也不假设项目里存在固定的 `semantic/` 或本体目录。
- 不自行拼接数据库连接、用户名、密码或 MCP 地址。
- 不把数据源组 ID、执行成员或用户权限写进看板规格；这些由平台可信运行上下文解析。
- 不编造指标、维度、过滤字段或查询结果。
- 看板规格保存查询定义，SQL 由平台校验和编译。SQL 是执行产物，不是本技能维护的业务语义来源。

## 输入

开始生成前必须具备：

- 用户的分析目标、对象和期望视角。
- 当前平台数据源组上下文。
- 每张卡片的查询定义：`semantic_config_id` 和 `dsl`。
- 查询字段的结果形态，用于判断时间轴、分类轴、数值指标和图表类型。

查询定义由数据查询技能提供。无法确认指标或维度时先追问，不要猜。

## 流程

1. 明确看板主题、分析对象和核心问题。
2. 通过数据查询技能准备每张卡片的查询定义。
3. 按业务目标选择 KPI、趋势、结构、排行、诊断等视角。
4. 生成完整 `dashboard_spec`，每张卡片必须包含：

```text
title
semantic_config_id
chart_type
layout
dsl
```

5. 读取 `references/guide.md`，检查图表、布局、DSL 和样式约束。
6. 一次性调用 `mcp_chatdata_dashboard_validate(dsl=dashboard_spec)` 批量校验整份规格。
7. 根据逐卡 `panels`、`warnings` 和编译结果修正完整规格，禁止拆成单卡重复校验。
8. 将草稿写入 `workspace/dashboard_draft.json`。
9. 校验通过后移动到 `outputs/<业务主题>-<唯一后缀>.dashboard.json`。
10. 调用 `present_artifacts` 展示最终 `.dashboard.json`。

详细产物契约和工具顺序见 `references/workflow.md`。

## 设计底线

- 每张卡片只使用一个 `semantic_config_id`。
- 同一张卡片不得混用多个语义模型。
- 趋势图必须有时间维度。
- 排行图必须有排序和限制。
- KPI 通常只展示一个核心指标。
- 明细表用于追溯和诊断，不承担总览职责。
- 默认生成最小可用看板，建议 4-8 张卡片，最多 12 张。
- 卡片中不要写入查询结果数据、SQL、x/y 字段别名或任意新增的图表类型。

## 完成判定

只有同时满足以下条件才算完成：

1. 完整 `dashboard_spec` 已通过一次批量校验。
2. 最终 `.dashboard.json` 已写入 `outputs/`。
3. 已调用 `present_artifacts` 展示预览。
4. 用户已在预览区看到“写入看板”入口。

仅写入草稿、仅执行查询或仅在正文描述卡片都不算完成。

