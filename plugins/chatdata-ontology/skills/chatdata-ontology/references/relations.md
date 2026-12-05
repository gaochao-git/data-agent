# 本体关系导航

## 适用

```text
对象一跳关系
沿关系找对端对象
关系方向确认
多跳链路（拆成多轮一跳推进）
```

## 参数契约

关系读取是 `mcp_chatdata_ontology_ontology_query` 的 `operation="relations"`：`params.object_type` 定中心，`params.relation_type` 可选（不传=展开该类型全部一跳关系）。字段名、必填与上限以工具 `operation="help"` 返回为准，本文只写返回什么、边界与回退规则。

## 一跳关系

```text
关系类型由本体定义，不能自行拼外键
关系方向：from 侧持有外键，to 侧持有主键
单次一跳，每关系最多 20 条
```

返回每条关系的物理连接列与对端对象导航条目：

```text
join：from_columns / to_columns，未解析时带 unresolved: true
neighbor：对端对象的属性 / 绑定 / 映射，relations 只列名字提示下一跳
unresolved: true 时，回读 catalog 的对象类型详情，核对 properties[].source 与 source_bindings
```

`object_detail` 除 `links` 外还返回 `links_meta`：

```text
relation_count：当前对象参与的关系总数
relation_limit：本次最多展开的关系数（20）
has_more_relations：关系总数超过上限时为 true
relations.<name>.limit / has_more：该关系返回的对端引用上限（20）与是否还有更多
```

`has_more_relations` 或任一关系的 `has_more` 为 `true` 时，只能表述为部分结果；同时检查 `warnings` 中的截断说明，不能称为全量一跳关系。

## 多跳链路：拆成多轮一跳

没有图查询，多跳只能一跳一跳走：

```text
第 1 轮 object_dsl 拿起点对象（或按属性过滤）
第 2 轮 object_detail 对每个起点对象取 links，拿到对端 key
第 3 轮 object_detail 对需要的对端 key 再取一跳
```

要点：

```text
每轮只解决一跳，不要试图一次拿到整条链路
扇出大时只对前 N 个对象继续推进，回答里说明“只覆盖部分对象”
join 列以 relations 返回的 from_columns / to_columns 为准，不要自行推断外键
```

不要声称“全量链路无断点”：要回答“有没有断点”，必须逐跳核对，不能凭一跳结果外推。
