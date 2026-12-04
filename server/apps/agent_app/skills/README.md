# Agent Skills

通用技能加载。运行域技能统一为扁平 `/mnt/skills/<name>/...`（会话级只读快照）；
物理来源为代码包内的 `agent_app/skills/<name>/`（系统技能，随发版更新、只读真值）与
`CHAT_DATA_HOME/skills/user/<user_id>/<name>/`（用户技能，可写）。路径常量的单一事实源是
`utils/skill_paths.py`；系统技能不再复制到数据根，`CHAT_DATA_HOME/skills/system` 已废弃。

- `loader.py`：SKILL.md frontmatter 解析、元数据缓存与技能内容读取。
- 业务技能 CRUD、可见性、导入校验和运行时来源装配位于
  `apps.chat_data_app.services.skill_service`，通过 `SkillSourcePort` 注入 Agent。
- `skill-creator/`：**skill-creator 技能的种子资源（非运行时代码）**——会话内导入该技能时
  作为模板来源，其中文件以技能资源路径（`/mnt/skills/skill-creator/...`）
  被模型使用，Python 代码不直接 import。
- `dashboard-builder/`：通用看板构建技能。只负责卡片规划、图表、布局、批量校验和预览产物；
  指标口径与 DSL 由查询技能提供，不读取项目目录，不绑定项目或查询插件。
