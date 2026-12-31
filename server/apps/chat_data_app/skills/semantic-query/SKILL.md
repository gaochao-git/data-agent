---
name: semantic-query
title: 语义查询与看板
description: 项目已绑定数据源组时的统一入口，按需加载两类能力——用自然语言查数与结果分析（检索语义模型、确认指标维度口径、生成 DSL 或只读 SQL、执行查询并分析结果），生成可预览的分析看板草案。用户提出查数、看明细、统计汇总、趋势排行、结论对比、同环比、占比，或生成看板、做分析面板、预览看板时使用。
metadata:
  domain: 数据分析
  category: semantic_query
  output_type: mixed
---

# 语义查询与看板

## 适用范围

本技能只负责查询分析、看板生成两条路径。语义模型的创建、优化和治理在项目文件侧完成，不在本技能范围内。

**先判断任务属于哪条路径，再只读该路径的能力文档；不要预读另一条路径的资料。**

| 路径 | 典型触发语 | 能力文档 | 产物 |
|---|---|---|---|
| 查询与分析 | 查个数、看明细、统计、汇总、趋势、排行、对比、同环比、占比、Top N | `references/analysis/query.md` | 系统落盘的查询结果，前端按 `result_id` 展示 |
| 看板生成 | 生成看板、做分析面板、看板草案、预览看板、沉淀分析视图 | `references/dashboard/workflow.md` + `references/dashboard/guide.md` | `outputs/*.dashboard.json` |

「先查数，满意后再沉淀成看板」是两个连续轮次，各自按对应路径执行，不要在一条路径里预读另一条路径的资料。

## 资料分层

```text
references/
├── analysis/     查询与分析：取数与结果处理、SQL 方言差异
└── dashboard/    看板生成：入口与产物契约、规格与图表规范
assets/dashboard/examples/   看板示例（需求宽泛时按需取一个）
```

`references/` 按能力分目录，每条路径只读自己目录下的资料。

## 共享前置：语义模型与字段口径

两条路径都依赖同一套语义模型检索与口径确认规则，**唯一依据是 `references/analysis/query.md`「标准流程」的「1. 获取执行对象清单」「2. 检索语义模型」「3. 通过查询门禁」**；本文件与 `references/dashboard/workflow.md` 都不重复定义。

以下硬约束不因走哪条路径而放宽：

- 语义文件只来自当前项目文件。系统提示词“当前项目”给出项目根目录；进入项目后先读取根目录的 `AGENTS.md`（存在时），再读取 `semantic/_semantic_catalog.yaml`。该目录文件是语义资产目录（每个启用模型一条 file/description/business_notes），模型 YAML 只从当前项目的 `semantic/` 子目录读取。没有当前项目或 `semantic/_semantic_catalog.yaml` 时，直接说明当前项目未提供语义模型，不读取其他目录兜底。
- 项目绑定多个数据源组时，根目录 catalog 只有 `datasource_groups`（每组一条 `datasource_group_id`/`group_name`/`directory`），各组模型与各自 catalog 在该组的 `semantic/<directory>/` 下；先按问题选定组，再读该组目录里的模型。
- 模型文件名通常为 `{模型名}__{id后缀}.yaml`。先用 `file_read` 整读 `semantic/_semantic_catalog.yaml` 定位候选模型，再用 `file_grep(path="<当前项目路径>/semantic", ...)` 按业务关键词定位细节（宽泛词命中过多时先 `output_mode="files_with_matches"` 收敛到文件），只有命中候选才 `file_read` 分页精读。**禁止为找模型逐个读取项目里的 YAML，也不要读取 `semantic/` 之外的目录。**
- 指标、维度、业务口径不明确时必须澄清，不能凭常识编造，也不能用 SQL 绕过。
- 当前用户的可用执行对象清单不进系统提示词：涉及查询或看板卡片 SQL 时先调用 `semantic_query_tool(action="list_execution_targets")` 实时获取执行对象清单，`member_datasource_ids` 只能从返回清单中选（细则见 `references/analysis/query.md`「1. 获取执行对象清单」）。
- 数据源组由项目绑定决定：建模型项目会在项目里绑定一个或多个数据源组，工具只接受绑定范围内的 `datasource_group_id`，不接受任意 `datasource_id`。
- 一条 SQL 只落一个数据源组，组之间不关联、不做跨组 JOIN；需要多组数据时分别查询后分别说明来源。
- 一次查询执行只使用一个 `semantic_config_id`，不混合多个模型的字段、分组或 JOIN。

## 工具

本项目的全部数据能力都在 `semantic_query_tool` 里，按 `action` 区分：

| 能力 | 工具与动作 |
|---|---|
| 获取执行对象与方言 | `semantic_query_tool(action="list_execution_targets")` |
| 只校验 DSL（返回编译后 SQL） | `semantic_query_tool(action="validate_dsl", action_payload={"dsl": <DSL>, "semantic_config_id": "<指标集ID>"})` |
| 执行语义 DSL | `semantic_query_tool(action="execute_query", action_payload={"dsl": <DSL>, "semantic_config_id": "<指标集ID>", "member_datasource_ids": ["<成员ID>"]})` |
| 执行只读 SQL | `semantic_query_tool(action="execute_query", action_payload={"sql": "<只读 SQL>", "member_datasource_ids": ["<成员ID>"]})` |
| 校验看板 | `semantic_query_tool(action="validate_dashboard", action_payload={"dashboard_spec": <看板 spec>})` |

`execute_query` 的 `dsl` 与 `sql` 必须且只能二选一，不要传 `mode`。所有查询动作只通过本工具执行，不存在其它内建兼容入口。

所有动作都可传 `datasource_group_id` 选择本次查询落在哪个数据源组（取值来自工具描述里的绑定组清单）；项目只绑定一个组时可省略，绑定多个组时必须显式传。`list_execution_targets` 会返回本次组与全部可用组（`datasource_groups`），换组时重新调用即可。

## 能力路由细则

- 查询与分析：读取 `references/analysis/query.md`，按其「标准流程」执行；不确定参数时先读该文件，不要猜测字段。涉及 Hive 方言，或原生 SQL 的日期、字符串、窗口等方言差异时，再读 `references/analysis/dialect.md`。
- 看板生成：读取 `references/dashboard/workflow.md` 走完流程，规格、布局、图表和 SQL 规则以 `references/dashboard/guide.md` 为准；需求宽泛时按需读 `assets/dashboard/examples/` 下的一个示例。卡片 SQL 用 `action="validate_dsl"` 从已确认 DSL 编译得到，不允许手工改写。

## 通用边界

- 不编造指标、维度、表、字段、枚举或查询结果；确认不了的口径就问，不猜。
- 每次调用工具前先输出一句短句说明当前动作，工具返回后用一句短句概括发现；不把参数、JSON、DSL、SQL 或原始工具返回原文写进用户正文，除非用户明确要求解释技术原因。
- 看板预览文件写入 `outputs/` 后必须调用 `present_artifacts` 显式展示；看板写入业务系统只能由用户在前端点“写入看板”触发，模型不自动写入。

## 完成判定

- 查询与分析：`references/analysis/query.md`「多步分析与结果处理」——回答具体数值或形成业务结论前，必须已读取 `result_path` 中的实际数据。
- 看板生成：`references/dashboard/workflow.md`「完成判定」——整份 spec 已批量校验通过、已生成 `outputs/*.dashboard.json` 并 `present_artifacts` 展示。
