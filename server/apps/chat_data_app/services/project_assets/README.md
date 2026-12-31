# project_assets

数据源组资产物化：把数据源组的语义模型渲染成智能体项目内只读文件。

## 职责

- 唯一入口 `ChatDataProjectAssets`（由 `server/bootstrap.py` 注册到 `utils.project_asset`
  端口，智能体后台只通过端口调用），对外三个方法：
  - `source_specs()` 声明本域支持的项目来源：数据源组（非独占，同一组可被多个项目共用；
    来源键创建后不可换是内核规则；资产落 `semantic/`）；
  - `list_source_candidates(binding_key)` 返回来源候选，供后台创建项目时选择；
  - `render_assets(binding_key, binding_value)` 按绑定渲染资产文件。
- 只物化语义模型：与数据源组绑定的项目走语义查询，项目文件供智能体检索语义目录与模型。
- 本体（ontology）不按数据源组归属，后续按项目制接入；本模块不读取本体数据。
- 数据库始终是查询执行侧唯一事实来源；项目文件只供智能体只读检索，不参与执行。

## 为什么独占由端口声明、不可变由内核保证

- `exclusive` 留在端口：这是**业务判断**——两个项目能不能共用同一个来源只有业务域知道，
  内核没资格替它决定。数据源组选的是非独占：同一组可被多个项目绑定，各自物化一份资产。
- 「来源键创建后不可变更」写进内核：这是**存储契约**——来源键决定资产归属与运行期能力，
  换键会破坏一致性；同一键内的来源值允许增删，增删后由更新项目接口在同一次调用里同步资产
  （响应回传 `asset_sync` 计数），不再二次调用刷新接口、也不弹确认框。

内核当前限制一个项目最多绑定一个来源键，但同一个键可以绑定多个值（如多个数据源组）；
单值保持平铺结构，多值按组目录隔离。绑定值统一编码成 JSON 数组字符串（单值也是数组，
如 `'["g1"]'`），编解码口径在 `utils.project_asset.parse_binding_values` /
`dump_binding_values`，两侧 app 不各写一份。

## 产物

```text
# 单组（历史结构，保持不变）
semantic/_semantic_catalog.yaml   模型目录（datasource_group_id + file/description/business_notes）
semantic/<模型名>__<id后缀>.yaml   单个模型 Ossie YAML（ChatDataToOssieConverter 产出）

# 多组
semantic/_semantic_catalog.yaml                 组清单（datasource_groups：组 ID/组名/子目录）
semantic/<组目录>/_semantic_catalog.yaml         该组模型目录
semantic/<组目录>/<模型名>__<id后缀>.yaml         该组模型（同名模型不会互相覆盖）
```

组可被多个项目共用，来源目录名不再由组名派生，端口统一返回空 `directory_name`，
由内核回落成项目名。

## 边界

- 只渲染数据源组内「启用」的语义模型；没有启用模型时抛 `ProjectAssetError`；
- 渲染失败转成项目校验错误，创建/刷新都不会落半套文件；
- 刷新有两条入口：绑定值增删时随更新项目接口自动同步（直接覆盖与清理，只返回计数）；
  其余场景由后台「刷新来源资产」手动触发，先预览差异再确认。两条入口都按 `semantic/` 目录内容
  比对差异，不落文件指纹与同步状态列；
- 不写入连接信息、账号密码与数据源成员。
