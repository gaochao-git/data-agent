# 下一版本变更

以下内容均由发布流程/DBA 在上线前手工执行，应用启动不会自动建表、也不会自动安装依赖。

建议顺序：**DDL → 存量库结构迁移（见数据库变更小节）→ 配置同步 → 存量会话目录迁移 → 依赖升级 → 重启服务**。目录迁移应在切流或停写窗口执行；依赖升级与重启必须在同一发版窗口内覆盖所有后端节点（含 Active 机房全部 worker 节点与 Standby 机房），避免同一会话的请求落到新旧版本混装的进程上。

## 数据库变更

### 本体命名空间迁移（存量库必做）

对象/关系类型改为在本体内唯一，存量库必须先完成结构迁移再发布本版本；迁移语句、预检与续跑说明见
`chat_data_app/services/ontology/README.md` 的「命名空间：对象/关系按本体唯一」小节。
新环境按本节 CREATE 建表即为新结构，不需要执行该迁移。

### 评测集结构化用例

评测集从整段 Markdown 改为按用例行维护。生产库账号无 DELETE 权限，用例行只能软删；
唯一键只放 `(case_set_id, case_no)`，同编号删除后再保存通过 `delete_flag` 复活同一行。
上线前执行建表 SQL：

```sql
CREATE TABLE `chat_data_agent_eval_case` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `case_set_id` varchar(64) NOT NULL DEFAULT '' COMMENT '评测集ID',
  `case_no` varchar(32) NOT NULL DEFAULT '' COMMENT '用例编号',
  `question_text` text NOT NULL COMMENT '问题',
  `expected_answer` mediumtext NOT NULL COMMENT '标准答案',
  `remark_text` varchar(500) NOT NULL DEFAULT '' COMMENT '备注',
  `sort_no` int NOT NULL DEFAULT '0' COMMENT '排序号',
  `delete_flag` tinyint NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(255) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(255) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_agent_eval_case_no` (`case_set_id`, `case_no`),
  KEY `idx_agent_eval_case_set_sort` (`case_set_id`, `sort_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ChatData智能体评测用例表';
```

测试记录按「批次 × 用例」保存结果明细，批次创建时快照问题与标准答案，准确率按明细统计：

```sql
CREATE TABLE `chat_data_agent_eval_run_result` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `run_id` varchar(64) NOT NULL DEFAULT '' COMMENT '评测运行ID',
  `case_no` varchar(32) NOT NULL DEFAULT '' COMMENT '用例编号',
  `question_text` text NOT NULL COMMENT '问题快照',
  `expected_answer` mediumtext NOT NULL COMMENT '标准答案快照',
  `actual_answer` mediumtext NOT NULL COMMENT '实际结果',
  `result_status` varchar(20) NOT NULL DEFAULT 'not_run' COMMENT '结果:not_run/passed/failed',
  `fail_reason` varchar(500) NOT NULL DEFAULT '' COMMENT '不通过原因',
  `sort_no` int NOT NULL DEFAULT '0' COMMENT '排序号',
  `delete_flag` tinyint NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(255) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(255) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_agent_eval_run_case` (`run_id`, `case_no`),
  KEY `idx_agent_eval_run_result_sort` (`run_id`, `sort_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ChatData智能体评测结果明细表';
```

发布顺序：建表 → 停止评测集编辑并执行存量迁移脚本
（`cd server && CHAT_DATA_ENV=dev python scripts/migrate_eval_cases_to_table.py --dry-run`，确认后去掉
`--dry-run` 执行）→ 发布前后端同版代码 → 验证后恢复编辑。父表 `case_markdown` 本版保留为回滚快照，
新代码保存时同步写入；后续版本确认稳定后再 DROP 该列并移除双写。

### 插件人员权限

存量插件通过 `scope_type` 默认值 `all` 保持原行为；新表仅用于插件及其随插件安装的
技能授权，不用于 MCP 授权。上线前执行：

```sql
ALTER TABLE `chat_data_plugin`
  ADD COLUMN `scope_type` varchar(20) NOT NULL DEFAULT 'all'
  COMMENT '权限范围: all-全部用户, selected-指定用户';

CREATE TABLE `chat_data_plugin_permission` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `plugin_name` varchar(64) NOT NULL DEFAULT '' COMMENT '插件名',
  `user_name` varchar(100) NOT NULL DEFAULT '' COMMENT '授权用户名',
  `delete_flag` tinyint NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(255) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(255) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_plugin_permission` (`plugin_name`, `user_name`),
  KEY `idx_plugin_permission_user` (`user_name`, `plugin_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ChatData 插件人员权限表';
```

`chat_data_plugin_permission` 的唯一键不含 `delete_flag`。生产库账号无 DELETE 权限，
撤销授权只能软删；重新授权必须复活同一行，不能插新行。

### 通用智能体项目

项目使用稳定 `project_id`，数据库只保存项目元数据、绑定的插件和成员关系；
项目文件正文保存在 `CHAT_DATA_HOME/projects/<project_directory>/`，单文件上限
20MB、项目总上限 50MB。`project_directory` 是用户上传的一级目录名，同时作为
物理存储根和智能体挂载名：用户上传 `ontology/AGENTS.md` 后，物理路径为
`projects/ontology/AGENTS.md`，会话工作区挂载为 `.system/ontology/AGENTS.md`。
项目名只用于展示，与物理目录解耦；`project_name` 与 `project_directory` 都在
未删除项目中唯一，由数据库唯一索引兜底（软删行改墓碑名释放原名）。
会话暂复用
`user_threads.datasource_id` 列保存项目 ID，不新增项目列、不记录版本号。该列为
临时承载方案，后续项目契约稳定后再改成正式 `project_id` 列。上线前执行：

```sql
CREATE TABLE `chat_data_project` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `project_id` varchar(64) NOT NULL DEFAULT '' COMMENT '项目稳定ID',
  `project_name` varchar(128) NOT NULL DEFAULT '' COMMENT '项目名称',
  `project_directory` varchar(128) NOT NULL DEFAULT '' COMMENT '用户上传的一级目录名（物理存储根与挂载名）',
  `project_description` varchar(1000) NOT NULL DEFAULT '' COMMENT '项目说明',
  `owner_user_id` varchar(100) NOT NULL DEFAULT '' COMMENT '项目owner用户ID',
  `owner_user_name` varchar(100) NOT NULL DEFAULT '' COMMENT '项目owner用户名',
  `plugin_names_json` text NOT NULL COMMENT '项目绑定的插件名JSON数组',
  `datasource_group_id` varchar(128) NOT NULL DEFAULT '' COMMENT '绑定的数据源组ID，空表示目录型项目',
  `delete_flag` tinyint NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_project_id` (`project_id`),
  UNIQUE KEY `uniq_project_name_del` (`project_name`, `delete_flag`),
  UNIQUE KEY `uniq_project_directory_del` (`project_directory`, `delete_flag`),
  KEY `idx_project_owner` (`owner_user_id`, `delete_flag`),
  KEY `idx_project_datasource_group` (`datasource_group_id`, `delete_flag`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ChatData 通用智能体项目';

CREATE TABLE `chat_data_project_member` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `project_id` varchar(64) NOT NULL DEFAULT '' COMMENT '项目稳定ID',
  `user_name` varchar(100) NOT NULL DEFAULT '' COMMENT '成员用户名',
  `remark_text` varchar(255) NOT NULL DEFAULT '' COMMENT '成员备注',
  `delete_flag` tinyint NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_project_member` (`project_id`, `user_name`),
  KEY `idx_project_member_name` (`user_name`, `delete_flag`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ChatData 通用智能体项目成员';
```

存量环境（新装环境直接用上面的建表语句）：

- `project_directory` 必须是项目实际上传的一级目录名（如 `ontology`、`semantic`），
  与服务端保证的 `project_name` 一起在未删除项目内唯一；
- 物理目录同步为 `projects/<project_directory>`；旧布局
  （`projects/<项目名>/<上传目录>/`）不做自动兼容，需要人工整理或重新导入；
- 应用已不再回退 `projects/<project_id>`：`project_directory` 为空的项目必须先迁移，
  否则项目读写会直接报「项目目录未初始化」。

缺少 `project_directory` 列时先补列，再按项目改成实际目录名：

```sql
ALTER TABLE `chat_data_project`
  ADD COLUMN `project_directory` varchar(128) NOT NULL DEFAULT ''
  COMMENT '用户上传的一级目录名（物理存储根与挂载名）' AFTER `project_name`;

UPDATE `chat_data_project`
SET `project_directory` = 'ontology'
WHERE `project_id` = '<项目ID>' AND `delete_flag` = 0;
```

旧数据迁移（改名物理目录 + 回填 `project_directory`）用
`server/scripts/migrate_project_directories.py`，先 dry-run 再 `--apply`。

唯一约束与既有 `semantic_config` / `model_registry` 一致：唯一索引包含 `delete_flag`，
软删时把 `project_name` / `project_directory` 改写为墓碑名（`原名__d<id>_<日期>`），
墓碑不占用业务名称，同名项目可以删除后重建，重复删除也不会撞唯一键。

```sql
-- 存量软删行先补墓碑名，否则同名软删行会让唯一索引创建失败
UPDATE `chat_data_project`
SET `project_name` = CONCAT(LEFT(`project_name`, 100), '__d', `id`, '_', DATE_FORMAT(NOW(), '%Y%m%d')),
    `project_directory` = CONCAT(LEFT(`project_directory`, 100), '__d', `id`, '_', DATE_FORMAT(NOW(), '%Y%m%d'))
WHERE `delete_flag` <> 0;

ALTER TABLE `chat_data_project`
  ADD UNIQUE KEY `uniq_project_name_del` (`project_name`, `delete_flag`),
  ADD UNIQUE KEY `uniq_project_directory_del` (`project_directory`, `delete_flag`);
```

执行顺序：先跑目录迁移，确认未删除项目里 `project_directory` 全部非空且
`project_name` / `project_directory` 都没有重复，再执行上面的 `ALTER`，最后发布应用。
存量重复数据会让唯一索引创建失败，必须人工改名或合并后重试。

成员表以用户名作为唯一身份，存量环境需要先检查、再删 `user_id` 列：

```sql
-- 0) 必须为 0：未删除项目缺少 owner 用户名（否则成员维护与鉴权都会失败）
SELECT COUNT(*) FROM `chat_data_project`
WHERE `delete_flag` = 0 AND `owner_user_name` = '';

-- 1) 必须为 0：成员用户名为空
SELECT COUNT(*) FROM `chat_data_project_member` WHERE `user_name` = '';

-- 2) 同一项目内成员用户名不能重复（含软删行，唯一索引不含 delete_flag）
SELECT `project_id`, `user_name`, COUNT(*) AS cnt
FROM `chat_data_project_member`
GROUP BY `project_id`, `user_name`
HAVING cnt > 1;

-- 3) 重复行保留 id 最小的一行，其余改写墓碑名后软删
UPDATE `chat_data_project_member` m
JOIN (
  SELECT `project_id`, `user_name`, MIN(`id`) AS `keep_id`
  FROM `chat_data_project_member`
  GROUP BY `project_id`, `user_name`
  HAVING COUNT(*) > 1
) d ON m.`project_id` = d.`project_id`
   AND m.`user_name` = d.`user_name`
   AND m.`id` <> d.`keep_id`
SET m.`user_name` = CONCAT(LEFT(m.`user_name`, 80), '__d', m.`id`),
    m.`delete_flag` = 1;

ALTER TABLE `chat_data_project_member`
  DROP INDEX `uniq_project_member`,
  DROP INDEX `idx_project_member_user`,
  DROP COLUMN `user_id`,
  ADD COLUMN `remark_text` varchar(255) NOT NULL DEFAULT '' COMMENT '成员备注' AFTER `user_name`,
  ADD UNIQUE KEY `uniq_project_member` (`project_id`, `user_name`),
  ADD KEY `idx_project_member_name` (`user_name`, `delete_flag`);
```

若 `user_id` 列此前已被手工删除，去掉 `DROP COLUMN user_id`：

```sql
ALTER TABLE `chat_data_project_member`
  DROP INDEX `uniq_project_member`,
  DROP INDEX `idx_project_member_user`,
  ADD COLUMN `remark_text` varchar(255) NOT NULL DEFAULT '' COMMENT '成员备注' AFTER `user_name`,
  ADD UNIQUE KEY `uniq_project_member` (`project_id`, `user_name`),
  ADD KEY `idx_project_member_name` (`user_name`, `delete_flag`);
```

删列时 MySQL 会把引用该列的组合索引收缩成剩余列，`(project_id, user_id)` 会变成
`(project_id)`，导致一个项目只能有一条成员记录；执行后用 `SHOW CREATE TABLE` 确认
唯一键是 `(project_id, user_name)`、索引是 `(user_name, delete_flag)`。

成员唯一键按列 collation 判定：`utf8mb4_*_ci` 下 `Zhang` 与 `zhang` 视为重复，
上面的查重/去重依赖这一行为；若列的 collation 为二进制，请把查重与去重条件改为
`LOWER(user_name)`。

空用户名的成员行无法按用户名匹配，需先根据原 `user_id` 到用户中心补齐用户名；
确认无效的行同样改写墓碑名并置 `delete_flag = 1`。

会话创建时把 `project_id` 暂写入 `user_threads.datasource_id`；项目文件更新后，
绑定该项目的会话在下一次运行从项目文件目录重新复制到只读工作区。
成员被移除后，下一次工具调用会由 `ProjectPermissionMiddleware`
重新查库并拒绝，不需要重建会话。

### 本体完整建表

以下 10 张表按全新环境首次创建整理，直接使用最终结构。新环境只执行本节 `CREATE TABLE`，
不执行任何本体历史升级语句。

```sql
CREATE TABLE `chat_data_ontology` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `ontology_name` varchar(64) NOT NULL COMMENT '本体API名，仅字母数字下划线，全局唯一',
  `display_name` varchar(128) NOT NULL DEFAULT '' COMMENT '展示名',
  `description_text` varchar(512) NOT NULL DEFAULT '' COMMENT '本体描述',
  `delete_flag` smallint(6) NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人ID',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人ID',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_ontology_name` (`ontology_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体表';

CREATE TABLE `chat_data_ontology_object_type` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `object_type_name` varchar(128) NOT NULL COMMENT '对象类型API名，仅字母数字下划线，certified 后冻结',
  `display_name` varchar(128) NOT NULL DEFAULT '' COMMENT '展示名',
  `description_text` varchar(1024) NOT NULL DEFAULT '' COMMENT '对象类型描述',
  `lifecycle_status` varchar(16) NOT NULL DEFAULT 'draft' COMMENT '生命周期: draft/experimental/certified/deprecated',
  `write_mode` varchar(16) NOT NULL DEFAULT 'read_only' COMMENT '写性: read_only/action_writable/action_created',
  `conflict_resolution` varchar(32) NOT NULL DEFAULT 'apply_user_edits' COMMENT '读时冲突策略: apply_user_edits/apply_most_recent_value',
  `conflict_timestamp_property` varchar(128) NOT NULL DEFAULT '' COMMENT '源行 timestamp 属性API名',
  `ontology_id` bigint(20) DEFAULT NULL COMMENT '所属本体ID（chat_data_ontology.id，逻辑关联无外键），NULL=未挂本体',
  `deprecation_reason` varchar(512) NOT NULL DEFAULT '' COMMENT '废弃原因，status=deprecated 时有效',
  `deprecated_until` datetime DEFAULT NULL COMMENT '废弃删除期限，status=deprecated 时有效',
  `successor_object_type_name` varchar(128) NOT NULL DEFAULT '' COMMENT '替代对象类型API名，status=deprecated 时有效',
  `delete_flag` smallint(6) NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人ID',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人ID',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_ontology_object_type` (`ontology_id`, `object_type_name`),
  KEY `idx_object_type_status` (`lifecycle_status`, `delete_flag`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体对象类型表';

CREATE TABLE `chat_data_ontology_property` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `object_type_id` bigint(20) NOT NULL COMMENT '所属本体对象类型ID（chat_data_ontology_object_type.id，逻辑关联无外键）',
  `property_name` varchar(128) NOT NULL COMMENT '属性API名，仅字母数字下划线，对象类型内唯一，certified 后禁删',
  `display_name` varchar(128) NOT NULL DEFAULT '' COMMENT '展示名',
  `description_text` varchar(1024) NOT NULL DEFAULT '' COMMENT '属性描述',
  `value_type` varchar(32) NOT NULL DEFAULT 'String' COMMENT '值类型: String/Integer/Decimal/Boolean/Date/DateTime 或 enum',
  `enum_ref` varchar(260) NOT NULL DEFAULT '' COMMENT '全局枚举引用，value_type=enum 时非空',
  `render_hints_json` text COMMENT '渲染提示JSON文本',
  `derivation_json` text COMMENT '派生属性推导定义JSON文本（NULL=普通存储属性）',
  `is_identifier` smallint(6) NOT NULL DEFAULT '0' COMMENT '标识属性: 1-参与对象类型主键组合',
  `is_title` smallint(6) NOT NULL DEFAULT '0' COMMENT '标题属性: 1-对象类型标题键',
  `delete_flag` smallint(6) NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人ID',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人ID',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_object_type_property` (`object_type_id`, `property_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体属性表';

CREATE TABLE `chat_data_ontology_relation_type` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `ontology_id` bigint(20) DEFAULT NULL COMMENT '所属本体ID（chat_data_ontology.id，逻辑关联无外键），NULL=未挂本体',
  `relation_type_name` varchar(128) NOT NULL COMMENT '关系类型API名，仅字母数字下划线，本体内唯一',
  `from_object_type_id` bigint(20) NOT NULL COMMENT '起始对象类型ID（chat_data_ontology_object_type.id）',
  `to_object_type_id` bigint(20) NOT NULL COMMENT '目标对象类型ID（chat_data_ontology_object_type.id）',
  `from_columns_json` text COMMENT '起始侧关联列JSON文本',
  `to_columns_json` text COMMENT '目标侧关联列JSON文本，必须引用对方标识属性',
  `multiplicity_type` varchar(16) NOT NULL DEFAULT 'many_to_one' COMMENT '基数: many_to_one/one_to_one',
  `from_display_name` varchar(128) NOT NULL DEFAULT '' COMMENT '正向方向展示名',
  `to_display_name` varchar(128) NOT NULL DEFAULT '' COMMENT '反向方向展示名',
  `from_verbalize` varchar(512) NOT NULL DEFAULT '' COMMENT '正向自然语言模式串',
  `to_verbalize` varchar(512) NOT NULL DEFAULT '' COMMENT '反向自然语言模式串',
  `description_text` varchar(1024) NOT NULL DEFAULT '' COMMENT '关系类型描述',
  `lifecycle_status` varchar(16) NOT NULL DEFAULT 'draft' COMMENT '生命周期随对象类型级联',
  `delete_flag` smallint(6) NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人ID',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人ID',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_ontology_relation_type` (`ontology_id`, `relation_type_name`),
  KEY `idx_relation_from` (`from_object_type_id`, `delete_flag`),
  KEY `idx_relation_to` (`to_object_type_id`, `delete_flag`),
  KEY `idx_relation_ontology_id` (`ontology_id`, `delete_flag`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体关系类型表';

CREATE TABLE `chat_data_ontology_action_type` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `action_type_name` varchar(128) NOT NULL COMMENT '动作类型API名，全局唯一',
  `display_name` varchar(128) NOT NULL DEFAULT '' COMMENT '展示名',
  `description_text` varchar(1024) NOT NULL DEFAULT '' COMMENT '描述',
  `object_type_id` bigint(20) NOT NULL COMMENT '目标对象类型ID（chat_data_ontology_object_type.id）',
  `parameter_schema_json` text COMMENT '参数定义JSON文本',
  `edit_schema_json` text COMMENT '编辑定义JSON文本',
  `submission_criteria_json` text COMMENT '提交条件JSON文本',
  `config_version` int(11) NOT NULL DEFAULT '1' COMMENT '定义版本，每次更新自增',
  `lifecycle_status` varchar(16) NOT NULL DEFAULT 'draft' COMMENT '生命周期: draft/experimental/certified',
  `delete_flag` smallint(6) NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人ID',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人ID',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '修改人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_action_type_name` (`action_type_name`),
  KEY `idx_action_type_object` (`object_type_id`, `delete_flag`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体 Action Type 定义表';

CREATE TABLE `chat_data_ontology_object_edit` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `object_type_id` bigint(20) NOT NULL COMMENT '对象类型ID',
  `object_key` varchar(512) NOT NULL COMMENT '对象主键值',
  `object_generation` int(11) NOT NULL DEFAULT '1' COMMENT '对象实例代际，重建后旧代际失效',
  `property_name` varchar(128) NOT NULL COMMENT '被覆盖属性API名',
  `property_value_json` text COMMENT '覆盖值JSON文本',
  `action_execution_id` bigint(20) NOT NULL DEFAULT '0' COMMENT '关联 Action 执行ID',
  `action_type_name` varchar(128) NOT NULL DEFAULT '' COMMENT '动作类型API名',
  `applied_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '覆盖生效时间',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '操作人ID',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '操作人名称',
  PRIMARY KEY (`id`),
  KEY `idx_object_edit_lookup` (`object_type_id`, `object_key`, `object_generation`, `property_name`),
  KEY `idx_object_edit_execution` (`action_execution_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体对象属性写覆盖层';

CREATE TABLE `chat_data_ontology_object_instance` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `object_type_id` bigint(20) NOT NULL COMMENT '对象类型ID',
  `object_key` varchar(512) NOT NULL COMMENT '对象身份',
  `generation` int(11) NOT NULL DEFAULT '1' COMMENT '实例代际，重建时 +1',
  `lifecycle_status` varchar(16) NOT NULL DEFAULT 'active' COMMENT '对象生命周期: active/deleted',
  `last_execution_id` bigint(20) NOT NULL DEFAULT '0' COMMENT '最近一次影响生命周期的执行ID',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '操作人ID',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '操作人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人ID',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_object_instance_key` (`object_type_id`, `object_key`),
  KEY `idx_object_instance_status` (`object_type_id`, `lifecycle_status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体对象实例可见性与代际';

CREATE TABLE `chat_data_ontology_action_object` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `object_type_id` bigint(20) NOT NULL COMMENT '对象类型ID（chat_data_ontology_object_type.id）',
  `object_key` varchar(512) NOT NULL COMMENT '对象标识值（标识属性值）',
  `title_value` varchar(512) NOT NULL DEFAULT '' COMMENT '标题属性值',
  `properties_json` text NOT NULL COMMENT '属性集JSON文本',
  `action_execution_id` bigint(20) NOT NULL DEFAULT '0' COMMENT '创建执行ID',
  `action_type_name` varchar(128) NOT NULL DEFAULT '' COMMENT '创建Action名',
  `delete_flag` bigint(20) NOT NULL DEFAULT '0' COMMENT '删除标识',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_action_object_key` (`object_type_id`, `object_key`, `delete_flag`),
  KEY `idx_action_object_type` (`object_type_id`, `delete_flag`),
  KEY `idx_action_object_execution` (`action_execution_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体动作对象存储（action_created 类型）';

CREATE TABLE `chat_data_ontology_action_execution` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `action_type_name` varchar(128) NOT NULL COMMENT '动作类型API名',
  `action_type_version` int(11) NOT NULL DEFAULT '0' COMMENT '执行时的定义版本',
  `object_type_id` bigint(20) NOT NULL COMMENT '目标对象类型ID',
  `object_key` varchar(512) NOT NULL COMMENT '对象主键值',
  `edited_object_keys` varchar(2048) NOT NULL DEFAULT '' COMMENT '被编辑对象主键JSON数组',
  `parameters_json` text COMMENT '执行参数JSON文本',
  `edits_json` text COMMENT '解析后的编辑JSON文本',
  `compiled_edits_json` text COMMENT '编译后的每对象一条编辑JSON',
  `baseline_json` text COMMENT '执行前基线快照',
  `conflict_check_level` varchar(16) NOT NULL DEFAULT 'object' COMMENT '冲突检测口径: object/property/off',
  `isolation_level` varchar(32) NOT NULL DEFAULT 'legacy_equivalent' COMMENT '隔离级别',
  `idempotency_key` varchar(64) NOT NULL DEFAULT '' COMMENT '幂等键',
  `execution_status` varchar(16) NOT NULL DEFAULT 'succeeded' COMMENT '执行状态',
  `error_message` varchar(1000) NOT NULL DEFAULT '' COMMENT '错误信息',
  `revert_of_execution_id` bigint(20) NOT NULL DEFAULT '0' COMMENT '本执行撤销的是哪条执行，0=非撤销',
  `reverted_by` varchar(100) NOT NULL DEFAULT '' COMMENT '撤销人ID',
  `reverted_at` datetime DEFAULT NULL COMMENT '撤销时间',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '操作人ID',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '操作人名称',
  PRIMARY KEY (`id`),
  KEY `idx_action_execution_type` (`action_type_name`, `create_time`),
  KEY `idx_action_execution_object` (`object_type_id`, `object_key`),
  UNIQUE KEY `uniq_action_execution_idem` (`action_type_name`, `idempotency_key`),
  KEY `idx_action_execution_revert` (`revert_of_execution_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本体 Action 执行审计表';

CREATE TABLE `chat_data_ontology_source_binding` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `object_type_id` bigint(20) NOT NULL COMMENT '对象类型ID',
  `datasource_group_id` varchar(128) NOT NULL COMMENT '数据源组ID',
  `physical_table` varchar(256) NOT NULL COMMENT '物理表或View名',
  `source_kind` varchar(16) NOT NULL DEFAULT 'table' COMMENT '来源类型: table/view',
  `column_mappings_json` text NOT NULL COMMENT '对象属性到物理列映射JSON',
  `delete_flag` smallint(6) NOT NULL DEFAULT '0' COMMENT '删除标识',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_source_binding_object` (`object_type_id`, `delete_flag`),
  UNIQUE KEY `uniq_source_binding_table` (`datasource_group_id`, `physical_table`, `delete_flag`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ChatData对象类型物理表/View绑定';
```

### 子智能体多轮会话快照

上线前执行：

```sql
CREATE TABLE `chat_data_subagent_session` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `session_id` varchar(64) NOT NULL COMMENT '子智能体会话ID（agent_session_id；当前等于首轮 task_id）',
  `conversation_id` varchar(255) NOT NULL COMMENT '父会话ID',
  `user_id` varchar(255) NOT NULL COMMENT '业务归属用户ID',
  `latest_task_id` varchar(64) NOT NULL COMMENT '最近一轮任务ID',
  `turn_count` int NOT NULL DEFAULT '1' COMMENT '已完成的对话轮次',
  `messages_json` mediumtext NOT NULL COMMENT '完整消息历史JSON（每次收口整体覆盖）',
  `session_status` varchar(16) NOT NULL DEFAULT 'open' COMMENT '会话状态: open-可追问, closed-已永久关闭',
  `closed_time` datetime DEFAULT NULL COMMENT '永久关闭时间',
  `delete_flag` tinyint NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(255) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(255) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_subagent_session_id` (`session_id`),
  KEY `idx_subagent_session_conv` (`conversation_id`, `user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='后台子智能体多轮会话快照';
```

关闭只阻断后续追问，不删除历史消息；关闭行仍按 `session_id` 可读。关闭是用户侧操作，
释放当前主对话的一个子智能体额度；主智能体没有关闭工具，只会在额度打满时提示用户处理。
新建会话默认 `open`，无需额外回填。

### 子智能体生命周期事件 outbox

统一承载审批、取消、终态以及后续用户直聊等需要同步给主智能体的通知；
状态变更与事件同事务写入，由调度器统一投递、重试和唤醒。上线前执行：

```sql
CREATE TABLE `chat_data_subagent_event` (
  `id` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `event_id` varchar(96) NOT NULL COMMENT '事件唯一ID（含任务与事件类型的确定性去重键）',
  `parent_run_id` varchar(64) NOT NULL DEFAULT '' COMMENT '派发该子智能体的父Run ID',
  `task_id` varchar(64) NOT NULL COMMENT '子智能体任务ID',
  `session_id` varchar(64) NOT NULL DEFAULT '' COMMENT '子智能体会话ID',
  `conversation_id` varchar(255) NOT NULL COMMENT '父会话ID',
  `user_id` varchar(255) NOT NULL COMMENT '业务归属用户ID',
  `event_type` varchar(32) NOT NULL COMMENT '事件类型: waiting_approval/terminal/resumed/user_message',
  `task_status` varchar(32) NOT NULL DEFAULT '' COMMENT '事件发生时的任务状态',
  `wake_policy` varchar(16) NOT NULL DEFAULT 'wake' COMMENT '投递策略: wake-可唤醒/attach-仅挂活跃Run/silent-仅审计',
  `event_content` mediumtext NOT NULL COMMENT '通知正文（内部隐藏消息）',
  `record_meta` text COMMENT '事件附加元数据JSON',
  `delivery_status` varchar(16) NOT NULL DEFAULT 'pending' COMMENT '投递状态: pending/delivered/failed/cancelled',
  `delivery_attempts` int NOT NULL DEFAULT '0' COMMENT '投递尝试次数',
  `last_error` varchar(500) NOT NULL DEFAULT '' COMMENT '最近一次投递错误',
  `delivered_time` datetime DEFAULT NULL COMMENT '投递成功时间',
  `delete_flag` tinyint NOT NULL DEFAULT '0' COMMENT '删除标识: 0-未删除, 1-已删除',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `create_by` varchar(255) NOT NULL DEFAULT '' COMMENT '创建人',
  `create_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '创建人名称',
  `update_by` varchar(255) NOT NULL DEFAULT '' COMMENT '更新人',
  `update_by_name` varchar(100) NOT NULL DEFAULT '' COMMENT '更新人名称',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_subagent_event_id` (`event_id`),
  KEY `idx_subagent_event_conv` (`conversation_id`, `user_id`, `delivery_status`),
  KEY `idx_subagent_event_task` (`task_id`, `event_type`, `delivery_status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='子智能体生命周期事件outbox';
```

## 运行期配置变更

以 `server/.env.example` 为对照，把以下变更同步到生产 `server/conf/.env-<环境>`（示例文件本身不参与运行）：

- 子智能体收敛为 explore / general：`CHAT_DATA_DEFAULT_PLAN_SUBAGENT_ENABLED` 已无对应实现，生产若残留可删除；新增 `CHAT_DATA_DEFAULT_GENERAL_SUBAGENT_ENABLED=false`（默认关闭，按需开启）。
- 新增 4 个后台任务控制项：`CHAT_DATA_SUBAGENT_TASK_TIMEOUT_SECONDS=1800`、`CHAT_DATA_SUBAGENT_TASK_LEASE_SECONDS=30`、`CHAT_DATA_SUBAGENT_TASK_MAX_ACTIVE=5`、`CHAT_DATA_SUBAGENT_MAX_PER_CONVERSATION=20`。`TASK_MAX_ACTIVE` 是**单个主对话内同时执行中的子智能体上限**，`MAX_PER_CONVERSATION` 是**单个主对话内当前可用子智能体总数上限**；已关闭会话不计入总数，用户可在管理面板关闭不再使用的终态子智能体释放额度。
- 旧名 `CHAT_DATA_SUBAGENT_MAX_SESSIONS_PER_CONVERSATION` 已统一为 `CHAT_DATA_SUBAGENT_MAX_PER_CONVERSATION`，旧名不再读取；生产配置若残留请直接删除。子智能体预算告警软约束 `CHAT_DATA_SUBAGENT_BUDGET_ALERT_TRIGGER_RATIO` 已无实现，残留配置同样可删除。

## 存量会话目录迁移

新版把查询结果和工具卸载文件统一收敛到会话的 `workspace/.system/`。存量会话需在切流或停写窗口执行一次迁移脚本，脚本只处理 `threads/<uid>/<date>/<conversation_id>/user-data`，不处理用户技能、插件和运行缓存。

先进入 `server/` 并设置 `CHAT_DATA_HOME`。该目录下必须存在 `threads/`，实际路径以现场部署为准：

```bash
cd /tools/apps/dataagent/server
export CHAT_DATA_HOME=/path/to/chat_data
```

第一步只做 dry-run，确认扫描到的会话数、待移动文件数和冲突数：

```bash
/tools/apps/dataagent/venv/bin/python scripts/migrate_workspace_system_layout.py
```

输出中 `moved` 是待移动文件数，`conflicts` 是目标已存在或源文件为符号链接而未处理的数量。默认不会修改任何文件。

第二步，确认 dry-run 结果后执行迁移：

```bash
/tools/apps/dataagent/venv/bin/python scripts/migrate_workspace_system_layout.py --chat-data-home /xxx/xx
/tools/apps/dataagent/venv/bin/python scripts/migrate_workspace_system_layout.py --chat-data-home /xxx/xx --apply 
```

迁移映射：

```text
outputs/query_result/   -> workspace/.system/tool-result/
outputs/.tool-offload/  -> workspace/.system/tool-result/
workspace/.system/query_result/  -> workspace/.system/tool-result/
workspace/.system/tool-offload/  -> workspace/.system/tool-result/
```

脚本幂等，目标文件已存在时不覆盖。若有冲突，先人工核对源目录与目标目录，处理后再执行一次；脚本会保留未清空的源目录现场。

注意：

- 固定的系统 semantic 目录已下线，不再物化、投影或同步；历史语义目录也不参与工作区读取。
- 历史消息中的旧 `result_path` 不会自动改写，升级后的历史结果卡片可能需要重新查询或由前端按 `result_id` 重新定位。
- 不使用 `CHAT_DATA_HOME` 时，也可通过 `--chat-data-home` 显式指定路径。

## 依赖升级（LangChain / LangGraph 全家桶）

本版本升级了 LangChain/LangGraph 全家桶并移除两个不再使用的包，版本唯一真值为 `server/requirements.txt`。相对 `master` 的变化：

| 包 | 原版本 | 新版本 |
| --- | --- | --- |
| `langchain` | 1.4.6 | 1.5.2 |
| `langchain-core` | 1.6.12 | 1.8.4 |
| `langgraph` | 1.2.16 | 1.2.24 |
| `langchain-openai` | 1.7.2 | 1.8.0 |
| `langgraph-checkpoint` | 4.3.0 | 4.3.2 |
| `langgraph-checkpoint-sqlite` | 3.0.3 | 3.1.3 |
| `tiktoken` | 0.12.0 | 0.14.0 |
| `langchain-experimental` | 0.4.1 | 移除 |
| `langgraph-checkpoint-postgres` | 3.0.5 | 移除 |

补丁版本要点：`langchain 1.5.2` 修复 warning filter 竞争并为合成 HITL tool 消息补 source metadata；`langchain-core 1.8.4` 标准化 finish reason 并同步 HITL tool 消息 metadata；`langgraph 1.2.24` 修复 `DeltaChannel` 遇到 `None` checkpoint 以及 `_messages_delta_reducer` 对 `REMOVE_ALL_MESSAGES` 的处理，与本项目 `DeltaChannel(snapshot_frequency=25)` + 压缩整体替换消息的用法直接相关。

`openai==3.51.0`、`httpx2==2.16.0`、`langgraph-checkpoint-mysql==3.0.0` 已在 `master` 钉版，本版本不变；开发环境中若仍为旧版，本次 `pip install` 会一并补齐。

在每个后端节点上执行（路径按 `server/dataagent.service` 中的生产部署示例，实际以现场 venv 为准）：

```bash
cd /tools/apps/dataagent/server
/tools/apps/dataagent/venv/bin/python -m pip install -r requirements.txt
```

> 必须在 `server/` 目录下执行：`requirements.txt` 中的 `wheels/*.whl` 是相对路径。现场部署目录不同时，同样要保证当前工作目录下能找到 `wheels/`。

`pip install -r` 不会卸载已从 requirements 中移除的包。确认无其他用途后可选清理：

```bash
/tools/apps/dataagent/venv/bin/python -m pip uninstall -y langchain-experimental langgraph-checkpoint-postgres
```

校验已安装版本（用 distribution 名，避免依赖模块名差异）：

```bash
/tools/apps/dataagent/venv/bin/python - <<'PY'
from importlib.metadata import version
for pkg in (
    "langchain", "langchain-core", "langgraph", "langchain-openai",
    "langgraph-checkpoint", "langgraph-checkpoint-mysql",
    "langgraph-checkpoint-sqlite", "openai", "httpx2", "tiktoken",
):
    print(pkg, version(pkg))
PY
```

**装完依赖必须完整重启服务，不能只热更代码**：只 `pip install` 而不重启会出现新旧包在 `sys.modules` 中混装，典型报错为 `ImportError: cannot import name 'materialize_input_tools'`。

```bash
sudo systemctl restart dataagent
sudo systemctl status dataagent
```

开发环境等价操作：在所用虚拟环境（如 conda `fxcjg`）中执行 `python -m pip install -r server/requirements.txt`，然后重启 `python server/main.py` / 5001 端口进程。

两点提示：

- pip 若输出 `fish-speech 0.1.0 requires pydantic==2.9.2, but you have pydantic 2.13.4` 之类的一致性警告，是环境中其他项目的旧账，与本发版无关；**不要为消除它降级 pydantic**，LangChain 1.x 需要较新的 pydantic 2.x。
- 本次未替换 `wheels/apache_ossie-*.whl`。若后续版本重新构建该 wheel，按 `requirements.txt` 中的注释用 `--force-reinstall --no-deps` 显式重装，普通 `pip install -r` 会因版本号未变而跳过。
