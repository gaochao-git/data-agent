"""语义资产渲染：catalog 结构与失败口径。"""

import asyncio

import pytest
import yaml

from apps.chat_data_app.services.project_assets import asset_renderer
from apps.chat_data_app.services.project_bindings import DATASOURCE_GROUP_BINDING
from utils.project_asset import ProjectAssetError


class _FakeSemanticService:
    def __init__(self, configs):
        self._configs = configs

    async def get_runtime_bundle_async(self, datasource_id, user_id=""):
        return self._configs, {}


class _FakeConverter:
    def convert(self, config, *, source_type=""):
        return f"model: {config['name']}\n"


class _FakeDatasourceManager:
    def __init__(self, group_name: str | None = "监管数据组"):
        self._group_name = group_name

    async def get_datasource_meta_async(self, datasource_id):
        if self._group_name is None:
            return None
        return {"id": datasource_id, "group_name": self._group_name}

    async def get_all_datasources_async(self, include_tables: bool = True):
        return [
            {"id": "ds_1", "group_name": "监管数据组"},
            {"id": "ds_2", "group_name": "执法数据组"},
            {"id": "", "group_name": "脏数据组"},
        ]


def _patch(monkeypatch, configs, group_name: str | None = "监管数据组"):
    monkeypatch.setattr(asset_renderer, "get_semantic_config_service", lambda: _FakeSemanticService(configs))
    monkeypatch.setattr(asset_renderer, "get_datasource_manager", lambda: _FakeDatasourceManager(group_name))
    monkeypatch.setattr(asset_renderer, "ChatDataToOssieConverter", _FakeConverter)
    monkeypatch.setattr(
        asset_renderer.SemanticConfigService,
        "annotate_export_column_dicts",
        staticmethod(lambda config, column_dicts: dict(config)),
    )


def test_render_semantic_assets_writes_catalog_and_models(monkeypatch):
    _patch(
        monkeypatch,
        [
            {"id": "sc_1_abcd1234", "name": "模型A", "description": "口径A", "scene_id": "default"},
            {"id": "sc_2_efgh5678", "name": "停用模型", "enabled": False},
        ],
    )

    files = asyncio.run(asset_renderer.render_semantic_assets("ds_1"))

    model_path = "semantic/模型A__abcd1234.yaml"
    assert files[model_path] == "model: 模型A\n"
    assert all("停用模型" not in path for path in files)
    catalog = yaml.safe_load(files["semantic/_semantic_catalog.yaml"])
    assert catalog["datasource_group_id"] == "ds_1"
    assert catalog["models"] == [{"file": "模型A__abcd1234.yaml", "description": "口径A", "business_notes": ""}]


def test_render_semantic_assets_is_stable_across_renders(monkeypatch):
    """物化结果必须是语义模型的纯函数：两次渲染内容一致，刷新才不会被判成「内容不同」。"""
    _patch(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A", "description": "口径A"}])

    first = asyncio.run(asset_renderer.render_semantic_assets("ds_1"))
    second = asyncio.run(asset_renderer.render_semantic_assets("ds_1"))

    assert first == second


def test_render_semantic_assets_requires_enabled_models(monkeypatch):
    _patch(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A", "enabled": False}])

    with pytest.raises(ProjectAssetError, match="没有启用的语义模型"):
        asyncio.run(asset_renderer.render_semantic_assets("ds_1"))


def test_adapter_requires_datasource_group():
    adapter = asset_renderer.ChatDataProjectAssets()

    with pytest.raises(ProjectAssetError, match="未绑定数据源组"):
        asyncio.run(adapter.render_assets(DATASOURCE_GROUP_BINDING, ""))


def test_adapter_returns_rendered_files(monkeypatch):
    _patch(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A"}])
    adapter = asset_renderer.ChatDataProjectAssets()

    bundle = asyncio.run(adapter.render_assets(DATASOURCE_GROUP_BINDING, '["ds_1"]'))

    # 组可被多个项目共用，目录名不再由组名派生，交由内核回落成项目名
    assert bundle.directory_name == ""
    assert "semantic/_semantic_catalog.yaml" in bundle.files


def test_adapter_rejects_missing_group(monkeypatch):
    _patch(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A"}], group_name=None)
    adapter = asset_renderer.ChatDataProjectAssets()

    with pytest.raises(ProjectAssetError, match="数据源组不存在或缺少名称"):
        asyncio.run(adapter.render_assets(DATASOURCE_GROUP_BINDING, '["ds_1"]'))


def test_adapter_declares_datasource_group_source():
    """来源声明：非独占（同一组可被多个项目共用）、资产落 semantic/。"""
    (spec,) = asset_renderer.ChatDataProjectAssets().source_specs()

    assert spec.binding_key == DATASOURCE_GROUP_BINDING
    assert spec.label == "数据源组（语义查询）"
    assert spec.exclusive is False
    assert spec.asset_scope_dir == "semantic"


def test_adapter_rejects_undeclared_source(monkeypatch):
    _patch(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A"}])
    adapter = asset_renderer.ChatDataProjectAssets()

    with pytest.raises(ProjectAssetError, match="不支持的项目来源"):
        asyncio.run(adapter.render_assets("other_binding", "ds_1"))


def test_adapter_lists_source_candidates(monkeypatch):
    """候选只列有 ID 的数据源组；未声明的绑定键返回空。"""
    _patch(monkeypatch, [])
    adapter = asset_renderer.ChatDataProjectAssets()

    candidates = asyncio.run(adapter.list_source_candidates(DATASOURCE_GROUP_BINDING))
    unknown = asyncio.run(adapter.list_source_candidates("other_binding"))

    assert [(item.value, item.label) for item in candidates] == [
        ("ds_1", "监管数据组"),
        ("ds_2", "执法数据组"),
    ]
    assert unknown == ()


def test_render_semantic_assets_rejects_model_without_identity(monkeypatch):
    _patch(monkeypatch, [{"enabled": True}])

    with pytest.raises(ProjectAssetError, match="缺少名称与 ID"):
        asyncio.run(asset_renderer.render_semantic_assets("ds_1"))


class _MultiGroupManager:
    """多组渲染：按组 ID 返回不同（或相同）组名，用于验证目录隔离与撞名兜底。"""

    def __init__(self, group_names: dict[str, str]):
        self._group_names = group_names

    async def get_datasource_meta_async(self, datasource_id):
        name = self._group_names.get(datasource_id)
        return {"id": datasource_id, "group_name": name} if name else None


def _patch_multi_group(monkeypatch, configs, group_names: dict[str, str]):
    monkeypatch.setattr(asset_renderer, "get_semantic_config_service", lambda: _FakeSemanticService(configs))
    monkeypatch.setattr(asset_renderer, "get_datasource_manager", lambda: _MultiGroupManager(group_names))
    monkeypatch.setattr(asset_renderer, "ChatDataToOssieConverter", _FakeConverter)
    monkeypatch.setattr(
        asset_renderer.SemanticConfigService,
        "annotate_export_column_dicts",
        staticmethod(lambda config, column_dicts: dict(config)),
    )


def test_render_assets_for_groups_isolates_models_by_group(monkeypatch):
    """多组各自一个子目录：同名模型不会互相覆盖，根目录 catalog 记录组目录映射。"""
    _patch_multi_group(
        monkeypatch,
        [{"id": "sc_1_abcd1234", "name": "模型A"}],
        {"g1": "监管数据组", "g2": "执法数据组"},
    )

    files = asyncio.run(asset_renderer.render_semantic_assets_for_groups(["g1", "g2"]))

    assert files["semantic/监管数据组/模型A__abcd1234.yaml"] == "model: 模型A\n"
    assert files["semantic/执法数据组/模型A__abcd1234.yaml"] == "model: 模型A\n"
    assert "semantic/监管数据组/_semantic_catalog.yaml" in files
    catalog = yaml.safe_load(files["semantic/_semantic_catalog.yaml"])
    assert catalog["datasource_groups"] == [
        {"datasource_group_id": "g1", "group_name": "监管数据组", "directory": "监管数据组"},
        {"datasource_group_id": "g2", "group_name": "执法数据组", "directory": "执法数据组"},
    ]


def test_render_assets_for_groups_dedupes_same_group_name(monkeypatch):
    """组名重复时用组 ID 后缀区分目录，否则两组的模型会写进同一目录。"""
    _patch_multi_group(
        monkeypatch,
        [{"id": "sc_1_abcd1234", "name": "模型A"}],
        {"g1": "同名组", "g2": "同名组"},
    )

    files = asyncio.run(asset_renderer.render_semantic_assets_for_groups(["g1", "g2"]))

    assert "semantic/同名组/模型A__abcd1234.yaml" in files
    assert "semantic/同名组__g2/模型A__abcd1234.yaml" in files


def test_render_assets_for_single_group_keeps_flat_layout(monkeypatch):
    """单组必须保持历史平铺结构，否则已物化项目刷新会被判成整目录被改。"""
    _patch_multi_group(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A"}], {"g1": "监管数据组"})

    files = asyncio.run(asset_renderer.render_semantic_assets_for_groups(["g1"]))

    assert files == asyncio.run(asset_renderer.render_semantic_assets("g1"))


def test_adapter_multi_group_project_leaves_directory_to_caller(monkeypatch):
    """多组项目无法用组名定目录：端口返回空目录名，由内核回落成项目名。"""
    _patch_multi_group(
        monkeypatch,
        [{"id": "sc_1_abcd1234", "name": "模型A"}],
        {"g1": "监管数据组", "g2": "执法数据组"},
    )
    adapter = asset_renderer.ChatDataProjectAssets()

    bundle = asyncio.run(adapter.render_assets(DATASOURCE_GROUP_BINDING, '["g1", "g2"]'))

    assert bundle.directory_name == ""
    assert "semantic/_semantic_catalog.yaml" in bundle.files
    assert "semantic/监管数据组/模型A__abcd1234.yaml" in bundle.files


def test_render_assets_for_groups_requires_group(monkeypatch):
    _patch_multi_group(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A"}], {"g1": "监管数据组"})

    with pytest.raises(ProjectAssetError, match="未绑定数据源组"):
        asyncio.run(asset_renderer.render_semantic_assets_for_groups([]))


def test_render_assets_for_groups_rejects_missing_group(monkeypatch):
    """多组渲染反例：绑定里的组已被删除时必须报错，不能静默少渲染一个组。"""
    _patch_multi_group(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A"}], {"g1": "监管数据组"})

    with pytest.raises(ProjectAssetError, match="数据源组不存在或缺少名称"):
        asyncio.run(asset_renderer.render_semantic_assets_for_groups(["g1", "g2"]))


def test_render_assets_for_groups_rejects_unusable_group_name(monkeypatch):
    """组名清洗后为空（全是特殊字符）时无法建子目录，直接报错而不是写到语义根目录。"""
    _patch_multi_group(
        monkeypatch,
        [{"id": "sc_1_abcd1234", "name": "模型A"}],
        {"g1": "监管数据组", "??": "!!!"},
    )

    with pytest.raises(ProjectAssetError, match="缺少可用名称"):
        asyncio.run(asset_renderer.render_semantic_assets_for_groups(["g1", "??"]))


def test_render_assets_for_groups_rejects_duplicate_directory(monkeypatch):
    """同名组且 ID 后缀也相同（三个以上组）时无法区分目录，必须报错而不是互相覆盖。"""
    _patch_multi_group(
        monkeypatch,
        [{"id": "sc_1_abcd1234", "name": "模型A"}],
        {"a_x": "同名组", "b_x": "同名组", "c_x": "同名组"},
    )

    with pytest.raises(ProjectAssetError, match="目录名重复"):
        asyncio.run(asset_renderer.render_semantic_assets_for_groups(["a_x", "b_x", "c_x"]))
