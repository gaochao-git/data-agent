# project_assets

数据源组资产物化：把数据源组的语义模型渲染成智能体项目内只读文件。

## 职责

- 唯一入口 `ChatDataProjectAssets`（由 `server/bootstrap.py` 注册到 `utils.project_asset`
  端口，智能体后台只通过端口调用），对外三个方法：
  - `source_specs()` 声明本域支持的项目来源：数据源组（独占、创建后不可换、资产落 `semantic/`）；
  - `list_source_candidates(binding_key)` 返回来源候选，供后台创建项目时选择；
  - `render_assets(binding_key, binding_value)` 按绑定渲染资产文件。
- 只物化语义模型：与数据源组绑定的项目走语义查询，项目文件供智能体检索语义目录与模型。
- 本体（ontology）不按数据源组归属，后续按项目制接入；本模块不读取本体数据。
- 数据库始终是查询执行侧唯一事实来源；项目文件只供智能体只读检索，不参与执行。

## 产物

```text
semantic/_semantic_catalog.yaml   模型目录（file/description/business_notes）
semantic/<模型名>__<id后缀>.yaml   单个模型 Ossie YAML（ChatDataToOssieConverter 产出）
```

## 边界

- 只渲染数据源组内「启用」的语义模型；没有启用模型时抛 `ProjectAssetError`；
- 渲染失败转成项目校验错误，创建/刷新都不会落半套文件；
- 刷新由后台手动触发，按 `semantic/` 目录内容比对差异，不落文件指纹与同步状态列；
- 不写入连接信息、账号密码与数据源成员。
