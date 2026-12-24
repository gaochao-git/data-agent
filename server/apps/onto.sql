-- 本体表改名 + 文本字段长度收缩（存量库迁移，2026-12-24）
--
-- 仅存量库执行；新环境请直接按 next_version.md 的 CREATE TABLE 建表，不要执行本文件。
-- 建议先备份并在停写窗口执行。本文件中的 DDL 不可重复执行：若表名已经是 chat_data_onto*
-- 或列宽已经是 255，就跳过对应语句。

-- 1) 5 张本体表改名（如果已经改名，跳过）
RENAME TABLE
  `chat_data_ontology` TO `chat_data_onto`,
  `chat_data_ontology_object_type` TO `chat_data_onto_object_type`,
  `chat_data_ontology_property` TO `chat_data_onto_property`,
  `chat_data_ontology_relation_type` TO `chat_data_onto_relation_type`,
  `chat_data_ontology_source_binding` TO `chat_data_onto_source_binding`;

-- 2) 10 个文本列收缩为 varchar(255)（如果已经改过，跳过）
ALTER TABLE `chat_data_project`
  MODIFY COLUMN `project_description` varchar(255) NOT NULL DEFAULT '' COMMENT '项目说明';

ALTER TABLE `chat_data_onto`
  MODIFY COLUMN `description_text` varchar(255) NOT NULL DEFAULT '' COMMENT '本体描述';

ALTER TABLE `chat_data_onto_object_type`
  MODIFY COLUMN `description_text` varchar(255) NOT NULL DEFAULT '' COMMENT '对象类型描述';

ALTER TABLE `chat_data_onto_property`
  MODIFY COLUMN `description_text` varchar(255) NOT NULL DEFAULT '' COMMENT '属性描述',
  MODIFY COLUMN `enum_ref` varchar(255) NOT NULL DEFAULT '' COMMENT '全局枚举引用，value_type=enum 时非空';

ALTER TABLE `chat_data_onto_relation_type`
  MODIFY COLUMN `from_verbalize` varchar(255) NOT NULL DEFAULT '' COMMENT '正向自然语言模式串',
  MODIFY COLUMN `to_verbalize` varchar(255) NOT NULL DEFAULT '' COMMENT '反向自然语言模式串',
  MODIFY COLUMN `description_text` varchar(255) NOT NULL DEFAULT '' COMMENT '关系类型描述';

ALTER TABLE `chat_data_onto_source_binding`
  MODIFY COLUMN `physical_table` varchar(255) NOT NULL COMMENT '物理表或View名';

ALTER TABLE `chat_data_subagent_event`
  MODIFY COLUMN `last_error` varchar(255) NOT NULL DEFAULT '' COMMENT '最近一次投递错误';
