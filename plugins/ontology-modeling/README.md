# 业务本体建模插件

以「技能 + 产物文件」形态提供业务本体建模能力：用户在对话里描述业务域，智能体产出一个细粒度建模包
（`main.yaml` + `objects/*.yaml`）到会话产物区，右侧控制台可预览本体图谱与下载，后续由后台导入生效。

## 内容

```text
ontology-modeling/
├── plugin.json
└── skills/ontology-modeling/
    ├── SKILL.md                                    # 建模流程、主文件/对象文件契约、硬约束
    ├── references/modeling-bundle-conventions.md    # bundle 骨架、预览导入说明、自检清单
    └── assets/example-orders/                       # 完整示例 bundle（main.yaml + objects/）
```

插件只声明平台内置的本体建模 MCP（`/mcp/ontology-modeling`）里的建模包校验工具
`mcp_ontology_modeling_validate_bundle`：技能不执行本地脚本、不连数据库、不写本体库，
校验逻辑与后台导入共用同一份契约解析，避免两套规则漂移。
工具入参只有 `bundle_dir`（建模包目录的 `/mnt/user-data/outputs/...` 或
`/mnt/user-data/workspace/...` 虚拟路径），由 MCP 服务端按调用者会话读取 `main.yaml` 与对象文件，
文件正文不进参数。
该 server 独立于 `/mcp/ontology`（`ontology-query` 已占用该 id，MCP server id 全局唯一）。

## 交付形态

- 主文件 `main.yaml`：本体元数据、对象清单（`ref` 引用对象文件）、全部关系。
- 对象文件 `objects/<object>.yaml`：一个文件完整定义一个对象（基本信息、属性、标识键）。
- 建模文件只描述业务本体：数据源组、物理表与列映射在后台对象编辑中单独配置，不写进文件。
- 不产出 OWL/Turtle：平台导入与工作区图谱预览都只认 `chatdata.ontology-*` YAML。

## 使用方式

1. 管理端安装并启用本插件，给目标用户授权；
2. 新建一个项目（如「本体建模」），在项目里勾选本插件；
3. 本体建模页打开 AI 助手，选择该项目，描述业务域即可产出 bundle；
4. 草稿在 `workspace/<本体目录>_<YYYYMMDD>[_<HHmmss>]/` 编辑与校验，通过后把同一份
   `main.yaml` + `objects/*.yaml` 写一份到交付目录 `outputs/[<场景>/]<本体目录>_<YYYYMMDD>[_<HHmmss>]/`，
   右侧控制台可预览图谱、下载；`outputs/` 只放最终交付；
5. 把 bundle 目录打包成 zip，在后台本体建模页「导入业务本体建模文件」上传完成导入。

## 打包与安装

```bash
cd plugins
zip -r /tmp/ontology-modeling.zip ontology-modeling
curl -X POST -H "X-Service-Token: <token>" \
  -F "file=@/tmp/ontology-modeling.zip" \
  http://127.0.0.1:5001/api/chatdata/admin/plugins/install
```

安装后经 `PUT /admin/plugins/ontology-modeling/enabled` 启用；插件技能对新会话生效。

## 边界

- 只产出文件，不写本体库、不调用本体写接口；导入由后台完成。
- 不臆造业务字段：用户未提供标识键、关系基数或取值口径时先提问，不自行补齐。
- 关系多对多用关联对象类型表达，不直接建多对多对象属性。
