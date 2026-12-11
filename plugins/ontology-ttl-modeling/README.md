# 本体建模（TTL）插件

以「技能 + 产物文件」形态提供本体建模能力：用户在对话里描述业务域，智能体产出 OWL/Turtle
本体文件 `.ttl` 到会话产物区，右侧控制台可直接预览与下载，后续由后台导入生效。

## 内容

```text
ontology-ttl-modeling/
├── plugin.json
└── skills/ontology-ttl-modeling/
    ├── SKILL.md                       # 建模流程、建模规则、Turtle 语法硬约束
    ├── references/ttl-conventions.md  # 语法模板、基数/多对多/枚举写法、自检清单
    └── assets/example-orders.ttl      # 完整示例
```

本插件不声明 MCP server：建模只依赖对话输入与工作区文件，不读取数据库、不写本体库。

## 使用方式

1. 管理端安装并启用本插件，给目标用户授权；
2. 新建一个项目（如「本体建模」），在项目里勾选本插件；
3. 本体建模页打开 AI 助手，选择该项目，描述业务域即可产出 `.ttl`；
4. 产物在 `outputs/` 下，右侧控制台可预览、下载。

## 打包与安装

```bash
cd plugins
zip -r /tmp/ontology-ttl-modeling.zip ontology-ttl-modeling
curl -X POST -H "X-Service-Token: <token>" \
  -F "file=@/tmp/ontology-ttl-modeling.zip" \
  http://127.0.0.1:5001/api/chatdata/admin/plugins/install
```

安装后经 `PUT /admin/plugins/ontology-ttl-modeling/enabled` 启用；插件技能对新会话生效。

## 边界

- 只产出文件，不写本体库、不调用本体写接口；导入由后台完成。
- 不臆造业务字段：用户未提供标识键、关系基数或取值口径时先提问，不自行补齐。
- 关系多对多用关联对象类型表达，不直接建多对多对象属性。
