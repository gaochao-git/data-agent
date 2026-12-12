# 建模 bundle 契约速查

字段语义以 `SKILL.md` 为准，这里只给可直接复制的骨架与自检清单。

## 目录骨架

```text
<本体目录>_<YYYYMMDD>/          # 交付目录：outputs/ 或 outputs/<场景>/ 下
├── main.yaml
└── objects/
    ├── <object_a>.yaml
    └── <object_b>.yaml
```

草稿先在 `/mnt/user-data/workspace/<本体目录>_<YYYYMMDD>[_<HHmmss>]/` 编辑并校验，通过后再把同一份内容
（`main.yaml` + `objects/*.yaml`）写一份到交付目录 `/mnt/user-data/outputs/[<场景>/]<本体目录>_<YYYYMMDD>[_<HHmmss>]/`；
同日多版用 `<YYYYMMDD>_<HHmmss>`（如 `本体建模_20261212_230512`）。两处都以该目录为 bundle 根，且含唯一一个
`main.yaml`；校验工具只读这个目录，`bundle_dir` 传该目录的虚拟路径即可，不传文件正文。改已有 bundle 时先把
整个目录复制到 `workspace/` 的新的时间戳目录再改，`outputs/` 与 `.system/` 下的旧版本都不原地改。

## 主文件骨架

```yaml
format: chatdata.ontology-modeling
schema_version: 1
ontology:
  ontology_name: <ontology_api_name>
  display_name: <本体中文名>
  description: <可选说明>
objects:
  - ref: objects/<object_a>.yaml
  - ref: objects/<object_b>.yaml
relations:
  - relation_type_name: <relation_api_name>
    from_object_type_name: <object_a>
    to_object_type_name: <object_b>
    multiplicity: many_to_one
    from_columns: [<object_a 的关联列>]
    to_columns: [<object_b 的关联列>]
```

## 对象文件骨架

对象文件由主文件的 `ref` 定位，`format` / `schema_version` 可省略；写与不写都按对象文件解析。

```yaml
object:
  object_type_name: <object_api_name>
  display_name: <对象中文名>
  description: <可选说明>
  identifier_properties: [<标识属性>]
  title_property: <标题属性>
  properties:
    - property_name: <属性 API 名>
      display_name: <属性中文名>
      value_type: String
    - property_name: <派生属性 API 名>
      display_name: <派生属性中文名>
      value_type: Decimal
      derivation:
        kind: expression
        expression: <当前行表达式>
    - property_name: <枚举属性 API 名>
      display_name: <枚举属性中文名>
      value_type: enum
      enum_ref: <全局枚举名 或 业务域:枚举名>
```

枚举属性只引用平台全局枚举（`enum_ref`），不在建模文件里重复维护枚举值；派生属性不能是枚举属性。

建模文件只描述业务本体：`datasource_group_name`、`physical_source`、`physical_column` 都已移除，
写了会被契约按「字段已移除」拒绝；物理表与列映射在后台对象编辑中单独设置。对象写性与动作类型已下线，
建模文件不承载 `write_mode` 等旧字段。
Palantir Ontology 概念与平台字段的对应、以及对象边界/标识键/关系/派生/演进的建模方法，见 `SKILL.md` 的
「先业务，后物理」「本体范式对齐」与「建模方法」三节。

## 平台预览与导入

- 交付前自检：调用本体建模 MCP 工具 `mcp_ontology_modeling_validate_bundle`，只传 `bundle_dir`
  （草稿目录的虚拟路径，如 `/mnt/user-data/workspace/order-ontology_202612122305`），工具自己读取
  `main.yaml` 与对象文件；返回 `valid=false` 时按 `errors` 修正后重跑；不要用本地脚本或人工目测代替。
- 后台入口：本体建模页「导入业务本体建模文件」，把 bundle 目录打包成 zip 后上传（包内需含一个 `main.yaml` 与全部 `objects/*.yaml`）。
- 预览只校验业务语义：枚举是否存在于平台全局枚举、派生表达式结构与属性引用、关系两端列是否可用、
  更新是否会删除既有属性或改动已认证对象的标识/标题；不校验数据源组与物理表。
- 预览返回摘要（digest）用于锁定文件内容；预览后修改任一文件都必须重新预览。
- 文件不声明导入模式（`import_mode` / `action` 都已移除，写了会被契约拒绝）：导入按本体整体决定，
  本体不存在则整包新建，已存在则整包覆盖更新；更新不允许静默删除既有属性，对象文件必须写全属性。
- 应用是单事务：任一对象或关系失败则整体回滚。

## 自检清单

1. 每个对象文件只有一个 `object` 键；`format` / `schema_version` 可省略。
2. 主文件每个 `ref` 都指向已交付的对象文件，路径是相对路径且无 `..`。
3. 对象名、关系名不重复。
4. 每个对象恰好一个标识属性、标题属性可选，都在 `properties` 里，且不是派生属性；主键唯一，不支持联合主键。
5. 关系两端对象都在 bundle 内，`to_columns` 恰好 1 列（对方唯一标识属性），`from_columns` 与之等长。
6. YAML 无重复键、无 Tab 缩进；单文件不超 2,000,000 字符。
7. 文件里没有任何物理映射字段（`datasource_group_name` / `physical_source` / `physical_column`），也不写已下线的 `write_mode`。
8. 交付目录是 `outputs/[<场景>/]<本体目录>_<YYYYMMDD>[_<HHmmss>]/`，内含 `main.yaml` + `objects/*.yaml`；
   草稿与旧版本不留在 `outputs/`。
