---
name: semantic-query
title: 语义查询
description: 用自然语言查数与结果分析。负责检索当前项目语义模型、确认指标维度口径、生成 DSL 或只读 SQL、执行查询并分析结果。用户提出查数、看明细、统计汇总、趋势排行、结论对比、同环比或占比等问题时使用本技能。
metadata:
  domain: 数据分析
  category: semantic_query
  output_type: mixed
---

# 语义查询

## 适用范围

本技能只负责查询与结果分析。语义模型的创建、优化和治理在项目文件侧完成；看板组织由独立的 `dashboard-builder` 插件承接。

## 资料分层

```text
references/
└── analysis/     查询与分析：取数与结果处理、SQL 方言差异
```

## 共享前置：语义模型与字段口径

语义模型检索与口径确认规则**唯一依据是 `references/analysis/query.md`「标准流程」的「1. 检索语义模型」与「2. 通过查询门禁」**。

以下硬约束不因走哪条路径而放宽：

- 语义文件只来自当前项目文件。系统提示词“当前项目”给出项目根目录；进入项目后先读取根目录的 `AGENTS.md`（存在时），再读取 `semantic/_semantic_catalog.yaml`。该目录文件是语义资产目录（每个启用模型一条 file/description/business_notes），模型 YAML 只从当前项目的 `semantic/` 子目录读取。没有当前项目或 `semantic/_semantic_catalog.yaml` 时，直接说明当前项目未提供语义模型，不读取其他目录兜底。
- 模型文件名通常为 `{模型名}__{id后缀}.yaml`。先用 `file_read` 整读 `semantic/_semantic_catalog.yaml` 定位候选模型，再用 `file_grep(path="<当前项目路径>/semantic", ...)` 按业务关键词定位细节（宽泛词命中过多时先 `output_mode="files_with_matches"` 收敛到文件），只有命中候选才 `file_read` 分页精读。**禁止为找模型逐个读取项目里的 YAML，也不要读取 `semantic/` 之外的目录。**
- 指标、维度、业务口径不明确时必须澄清，不能凭常识编造，也不能用 SQL 绕过。
- 当前用户的可用执行对象清单不进系统提示词：涉及查询时先调用 `mcp_semantic_list_datasources` 选择数据源组，再调用 `mcp_semantic_list_targets(datasource_id=...)` 实时获取执行对象清单，`member_datasource_ids` 只能从返回清单中选（细则见 `references/analysis/query.md`「1. 获取数据源组与执行对象清单」）。
- 一次查询执行只使用一个 `semantic_config_id`，不混合多个模型的字段、分组或 JOIN。

## 查询工具

优先使用当前工具列表中的语义查询 MCP 工具：

| 能力 | MCP 工具 |
|---|---|
| 获取执行对象 | `mcp_semantic_list_targets` |
| 执行语义 DSL | `mcp_semantic_query_dsl` |
| 执行只读 SQL | `mcp_semantic_query_sql` |
| 查询说明与参数契约 | `mcp_semantic_help` |

所有查询动作只通过本插件声明的 MCP 工具执行，不再存在内建兼容入口。
不确定参数时先调用 `mcp_semantic_help`，不要猜测字段。

## 能力路由细则

读取 `references/analysis/query.md`，按其「标准流程」执行。

补充必读：涉及 Hive 方言，或原生 SQL 的日期、字符串、窗口等方言差异时，读取 `references/analysis/dialect.md`。

## 通用边界

- 不编造指标、维度、表、字段、枚举或查询结果；确认不了的口径就问，不猜。
- 每次调用工具前先输出一句短句说明当前动作，工具返回后用一句短句概括发现；不把参数、JSON、DSL、SQL 或原始工具返回原文写进用户正文，除非用户明确要求解释技术原因。

## 完成判定

`references/analysis/query.md`「多步分析与结果处理」——回答具体数值或形成业务结论前，必须已读取 `result_path` 中的实际数据。
