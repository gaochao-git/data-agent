"""语义资产渲染：catalog 结构与失败口径。"""

import asyncio

import pytest
import yaml

from apps.chat_data_app.services.project_assets import asset_renderer
from utils.project_asset import ProjectAssetError
from utils.project_binding import DATASOURCE_GROUP_BINDING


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

    bundle = asyncio.run(adapter.render_assets(DATASOURCE_GROUP_BINDING, "ds_1"))

    assert bundle.directory_name == "监管数据组"
    assert "semantic/_semantic_catalog.yaml" in bundle.files


def test_adapter_rejects_missing_group(monkeypatch):
    _patch(monkeypatch, [{"id": "sc_1_abcd1234", "name": "模型A"}], group_name=None)
    adapter = asset_renderer.ChatDataProjectAssets()

    with pytest.raises(ProjectAssetError, match="数据源组不存在或缺少名称"):
        asyncio.run(adapter.render_assets(DATASOURCE_GROUP_BINDING, "ds_1"))


def test_adapter_declares_datasource_group_source():
    """来源声明：独占、不可变、资产落 semantic/，展示名供后台显示项目来源。"""
    (spec,) = asset_renderer.ChatDataProjectAssets().source_specs()

    assert spec.binding_key == DATASOURCE_GROUP_BINDING
    assert spec.label == "数据源组（语义查询）"
    assert spec.exclusive is True
    assert spec.immutable is True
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
