# Dashboard Services

本目录负责看板配置、SQL 规格校验、查询元数据和看板运行编排。

看板卡片只保存直接只读 SQL，不依赖语义模型或 DSL。写入前通过统一 SQL guard 和实际预执行校验；
看板运行复用 `services/sql_run/` 的 SQL 执行和统一查询结果结构。
