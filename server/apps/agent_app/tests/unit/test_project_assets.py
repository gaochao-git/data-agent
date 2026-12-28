"""来源型项目的资产物化与增量刷新。"""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.agent_app.agent_admin.daos.project_dao import ProjectDao
from apps.agent_app.agent_admin.schema import ProjectCreateRequest, ProjectUpdateRequest
from apps.agent_app.agent_admin.services import project_service
from utils.models import Base
from utils.project_asset import (
    ProjectAssetBundle,
    ProjectAssetError,
    ProjectSourceSpec,
    dump_binding_values,
    parse_binding_values,
)
from utils.storage_paths import project_dir

# 来源键与业务无关：内核只按端口声明执行通用约束，不认具体业务词汇。
SOURCE_KEY = "source_key"
SOURCE_VALUE = "src_1"
SOURCE_LABEL = "测试来源"
SOURCE_DIR_NAME = "监管数据组"
SEMANTIC_FILE = "semantic/模型A__abcd1234.yaml"
CATALOG_FILE = "semantic/_semantic_catalog.yaml"


@pytest.fixture()
def project_db(monkeypatch, tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)

    async def create_tables():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(create_tables())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def fake_get_session():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(project_service, "project_dao", ProjectDao(session_context=lambda: fake_get_session()))
    monkeypatch.setattr("utils.storage_paths.PROJECTS_DIR", tmp_path / "projects")
    yield
    asyncio.run(engine.dispose())


def _fake_source(
    monkeypatch,
    *,
    exclusive: bool = True,
    scope_dir: str = "semantic",
) -> ProjectSourceSpec:
    """声明一个与业务无关的来源；内核只按 exclusive 执行通用约束。"""
    spec = ProjectSourceSpec(
        binding_key=SOURCE_KEY,
        asset_scope_dir=scope_dir,
        label=SOURCE_LABEL,
        exclusive=exclusive,
    )
    monkeypatch.setattr(project_service, "project_source_specs", lambda: (spec,))
    return spec


def _fake_renderer(monkeypatch, snapshots, directory_name: str = SOURCE_DIR_NAME):
    """按调用顺序返回预置资产快照，记录调用次数。"""
    calls = {"count": 0}

    async def fake_render(binding_key, binding_value, *, user_id="", operator_name=""):
        index = min(calls["count"], len(snapshots) - 1)
        calls["count"] += 1
        return ProjectAssetBundle(directory_name=directory_name, files=dict(snapshots[index]))

    monkeypatch.setattr(project_service, "render_project_assets", fake_render)
    return calls


def _create_payload(**overrides):
    data = {
        "project_name": "监管语义项目",
        "description": "",
        "plugin_names": [],
        "bindings": {SOURCE_KEY: SOURCE_VALUE},
    }
    data.update(overrides)
    return ProjectCreateRequest(**data)


async def _create_asset_project(snapshot):
    return await project_service.create_project(_create_payload(), user_id="u1", user_name="用户一")


def _first_snapshot():
    return {SEMANTIC_FILE: "model: v1\n", CATALOG_FILE: "models:\n- file: 模型A\n"}


def test_binding_value_codec_roundtrip():
    """编解码契约：单值也存数组、顺序保留、重复值去重、空列表存空串。"""
    assert dump_binding_values(["src_1"]) == '["src_1"]'
    assert dump_binding_values(["src_1", "src_2", "src_1"]) == '["src_1", "src_2"]'
    assert dump_binding_values([]) == ""
    assert parse_binding_values('["src_1"]') == ["src_1"]
    assert parse_binding_values(dump_binding_values(["src_2", "src_1"])) == ["src_2", "src_1"]


def test_parse_binding_values_rejects_non_array_storage():
    """只认数组格式：空串、裸字符串、对象、坏 JSON 一律按未绑定处理，不做单值兼容。"""
    assert parse_binding_values("") == []
    assert parse_binding_values("src_1") == []
    assert parse_binding_values('{"src_1": true}') == []
    assert parse_binding_values("[") == []
    assert parse_binding_values('["src_1", "", "src_1"]') == ["src_1"]


def test_create_project_materializes_semantic_assets(project_db, monkeypatch):
    snapshot = _first_snapshot()
    _fake_source(monkeypatch)
    calls = _fake_renderer(monkeypatch, [snapshot])

    created = asyncio.run(_create_asset_project(snapshot))

    root = project_dir(created["project_directory"])
    assert created["project_directory"] == SOURCE_DIR_NAME
    assert (root / SEMANTIC_FILE).read_text(encoding="utf-8") == snapshot[SEMANTIC_FILE]
    assert created["bindings"] == {SOURCE_KEY: json.dumps([SOURCE_VALUE])}
    assert created["source_label"] == SOURCE_LABEL
    assert calls["count"] == 1


def test_create_project_rejects_second_project_for_same_source(project_db, monkeypatch):
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    asyncio.run(_create_asset_project(_first_snapshot()))

    with pytest.raises(project_service.ProjectValidationError, match="只允许一个项目"):
        asyncio.run(
            project_service.create_project(
                _create_payload(project_name="另一个项目"),
                user_id="u1",
                user_name="用户一",
            )
        )


def test_create_project_allows_repeated_binding_when_source_not_exclusive(project_db, monkeypatch):
    """来源声明非独占时，同一个值可以建多个项目。

    目录唯一是另一条独立约束：端口给两个项目不同的目录名才建得起来，
    非独占只放开「来源值唯一」这一条。
    """
    _fake_source(monkeypatch, exclusive=False)
    snapshots = [_first_snapshot(), _first_snapshot()]
    directory_names = [SOURCE_DIR_NAME, "第二个目录"]
    calls = {"count": 0}

    async def fake_render(binding_key, binding_value, *, user_id="", operator_name=""):
        index = min(calls["count"], len(snapshots) - 1)
        calls["count"] += 1
        return ProjectAssetBundle(directory_name=directory_names[index], files=dict(snapshots[index]))

    monkeypatch.setattr(project_service, "render_project_assets", fake_render)
    asyncio.run(_create_asset_project(_first_snapshot()))

    created = asyncio.run(
        project_service.create_project(
            _create_payload(project_name="另一个项目"),
            user_id="u1",
            user_name="用户一",
        )
    )

    assert created["bindings"] == {SOURCE_KEY: json.dumps([SOURCE_VALUE])}
    assert created["project_directory"] == "第二个目录"


def test_create_project_rejects_undeclared_source(project_db, monkeypatch):
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])

    with pytest.raises(project_service.ProjectValidationError, match="未声明的项目来源"):
        asyncio.run(
            project_service.create_project(
                _create_payload(bindings={"other_key": "x"}),
                user_id="u1",
                user_name="用户一",
            )
        )


def test_create_project_rejects_multiple_sources(project_db, monkeypatch):
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])

    with pytest.raises(project_service.ProjectValidationError, match="最多绑定一个来源"):
        asyncio.run(
            project_service.create_project(
                _create_payload(bindings={SOURCE_KEY: SOURCE_VALUE, "other_key": "x"}),
                user_id="u1",
                user_name="用户一",
            )
        )


def test_create_project_rejects_mixed_source(project_db, monkeypatch):
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    payload = _create_payload(project_files={"readme.md": "# hi"})

    with pytest.raises(project_service.ProjectValidationError, match="只能二选一"):
        asyncio.run(project_service.create_project(payload, user_id="u1", user_name="用户一"))


def _update_payload(created, **overrides):
    data = {
        "project_name": created["project_name"],
        "description": "",
        "plugin_names": [],
    }
    data.update(overrides)
    return ProjectUpdateRequest(**data)


def test_update_project_can_add_and_remove_binding_values(project_db, monkeypatch):
    """同一来源键内的值允许增删（如给项目增减数据源组），保存后由刷新物化资产。"""
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(
        project_service.create_project(
            _create_payload(bindings={SOURCE_KEY: ["src_1", "src_2"]}),
            user_id="u1",
            user_name="用户一",
        )
    )

    added = asyncio.run(
        project_service.update_project(
            created["project_id"],
            _update_payload(created, bindings={SOURCE_KEY: ["src_1", "src_2", "src_3"]}),
            user_id="u1",
            user_name="用户一",
        )
    )
    assert json.loads(added["bindings"][SOURCE_KEY]) == ["src_1", "src_2", "src_3"]

    removed = asyncio.run(
        project_service.update_project(
            created["project_id"],
            _update_payload(created, bindings={SOURCE_KEY: ["src_1"]}),
            user_id="u1",
            user_name="用户一",
        )
    )
    assert removed["bindings"] == {SOURCE_KEY: json.dumps(["src_1"])}


def test_update_project_rejects_binding_value_owned_by_other_project(project_db, monkeypatch):
    """新增值的独占校验排除自身，但已属于别的项目的来源值仍然拒绝。"""
    _fake_source(monkeypatch)
    directory_names = [SOURCE_DIR_NAME, "第二个目录"]
    calls = {"count": 0}

    async def fake_render(binding_key, binding_value, *, user_id="", operator_name=""):
        index = min(calls["count"], len(directory_names) - 1)
        calls["count"] += 1
        return ProjectAssetBundle(directory_name=directory_names[index], files=dict(_first_snapshot()))

    monkeypatch.setattr(project_service, "render_project_assets", fake_render)
    first = asyncio.run(
        project_service.create_project(
            _create_payload(bindings={SOURCE_KEY: ["src_1", "src_2"]}),
            user_id="u1",
            user_name="用户一",
        )
    )
    asyncio.run(
        project_service.create_project(
            _create_payload(project_name="另一个项目", bindings={SOURCE_KEY: "src_9"}),
            user_id="u1",
            user_name="用户一",
        )
    )

    with pytest.raises(project_service.ProjectValidationError, match="只允许一个项目"):
        asyncio.run(
            project_service.update_project(
                first["project_id"],
                _update_payload(first, bindings={SOURCE_KEY: ["src_1", "src_9"]}),
                user_id="u1",
                user_name="用户一",
            )
        )


def test_update_project_rejects_source_key_change(project_db, monkeypatch):
    """来源键（导入目录 ↔ 数据源组、或换成别的来源）创建后不可换。"""
    _fake_source(monkeypatch)
    declared_specs = project_service.project_source_specs()
    other_spec = ProjectSourceSpec(
        binding_key="other_key",
        asset_scope_dir="semantic",
        label="另一个来源",
        exclusive=True,
    )
    monkeypatch.setattr(project_service, "project_source_specs", lambda: (*declared_specs, other_spec))
    _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(_create_asset_project(_first_snapshot()))

    with pytest.raises(project_service.ProjectValidationError, match="创建后不可修改"):
        asyncio.run(
            project_service.update_project(
                created["project_id"],
                _update_payload(created, bindings={"other_key": "src_2"}),
                user_id="u1",
                user_name="用户一",
            )
        )


def test_create_project_accepts_multiple_binding_values(project_db, monkeypatch):
    """绑定值可以是一组（如多个数据源组）：统一存 JSON 数组字符串，单值也是数组。"""
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])

    created = asyncio.run(
        project_service.create_project(
            _create_payload(bindings={SOURCE_KEY: ["src_1", "src_2"]}),
            user_id="u1",
            user_name="用户一",
        )
    )

    assert json.loads(created["bindings"][SOURCE_KEY]) == ["src_1", "src_2"]


def test_create_project_rejects_binding_value_owned_by_other_project(project_db, monkeypatch):
    """创建时反例：多值里任意一个来源值已属于别的项目，整体拒绝。"""
    _fake_source(monkeypatch)
    directory_names = [SOURCE_DIR_NAME, "第二个目录"]
    calls = {"count": 0}

    async def fake_render(binding_key, binding_value, *, user_id="", operator_name=""):
        index = min(calls["count"], len(directory_names) - 1)
        calls["count"] += 1
        return ProjectAssetBundle(directory_name=directory_names[index], files=dict(_first_snapshot()))

    monkeypatch.setattr(project_service, "render_project_assets", fake_render)
    asyncio.run(_create_asset_project(_first_snapshot()))

    with pytest.raises(project_service.ProjectValidationError, match="只允许一个项目"):
        asyncio.run(
            project_service.create_project(
                _create_payload(project_name="第二个项目", bindings={SOURCE_KEY: ["src_2", SOURCE_VALUE]}),
                user_id="u1",
                user_name="用户一",
            )
        )


def test_create_project_treats_empty_binding_values_as_directory_project(project_db, monkeypatch):
    """创建时反例：空数组不构成绑定，按目录型项目处理且不物化资产。"""
    _fake_source(monkeypatch)
    calls = _fake_renderer(monkeypatch, [_first_snapshot()])

    created = asyncio.run(
        project_service.create_project(
            _create_payload(bindings={SOURCE_KEY: []}),
            user_id="u1",
            user_name="用户一",
        )
    )

    assert created["bindings"] == {}
    assert created["source_label"] == ""
    assert calls["count"] == 0


def test_update_project_treats_empty_binding_values_as_no_change(project_db, monkeypatch):
    """更新时反例：空数组等同省略绑定，保留原绑定且不触发资产同步。"""
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(_create_asset_project(_first_snapshot()))

    updated = asyncio.run(
        project_service.update_project(
            created["project_id"],
            ProjectUpdateRequest(
                project_name=created["project_name"],
                description="",
                plugin_names=[],
                bindings={SOURCE_KEY: []},
            ),
            user_id="u1",
            user_name="用户一",
        )
    )

    assert updated["bindings"] == {SOURCE_KEY: json.dumps([SOURCE_VALUE])}
    assert "asset_sync" not in updated


def test_create_project_falls_back_to_project_name_when_source_has_no_directory(project_db, monkeypatch):
    """多值来源无法用来源名定目录：端口返回空目录名时用项目名，与目录型项目一致。"""
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()], directory_name="")

    created = asyncio.run(
        project_service.create_project(
            _create_payload(bindings={SOURCE_KEY: ["src_1", "src_2"]}),
            user_id="u1",
            user_name="用户一",
        )
    )

    assert created["project_directory"] == "监管语义项目"


def test_create_project_rejects_overlapping_binding_values(project_db, monkeypatch):
    """独占约束按集合不相交判断：任何一个来源值已属于别的项目就拒绝。"""
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    asyncio.run(
        project_service.create_project(
            _create_payload(bindings={SOURCE_KEY: ["src_1", "src_2"]}),
            user_id="u1",
            user_name="用户一",
        )
    )

    with pytest.raises(project_service.ProjectValidationError, match="只允许一个项目"):
        asyncio.run(
            project_service.create_project(
                _create_payload(project_name="另一个项目", bindings={SOURCE_KEY: ["src_2", "src_3"]}),
                user_id="u1",
                user_name="用户一",
            )
        )


def test_update_project_keeps_binding_when_omitted(project_db, monkeypatch):
    """省略绑定键表示不改动：更新元信息不能把绑定写丢。"""
    _fake_source(monkeypatch)
    calls = _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(_create_asset_project(_first_snapshot()))
    renders_before = calls["count"]

    payload = ProjectUpdateRequest(
        project_name=created["project_name"],
        description="改个描述",
        plugin_names=[],
    )
    updated = asyncio.run(
        project_service.update_project(created["project_id"], payload, user_id="u1", user_name="用户一")
    )

    assert updated["bindings"] == {SOURCE_KEY: json.dumps([SOURCE_VALUE])}
    assert "asset_sync" not in updated
    assert calls["count"] == renders_before


def test_update_bindings_syncs_assets_in_same_response(project_db, monkeypatch):
    """绑定值增删在同一次更新里物化资产：响应带 asset_sync 计数，前端无需再调刷新接口。"""
    _fake_source(monkeypatch, exclusive=False)
    second = {**_first_snapshot(), "semantic/组B/_semantic_catalog.yaml": "models: []\n"}
    _fake_renderer(monkeypatch, [_first_snapshot(), second])
    created = asyncio.run(_create_asset_project(_first_snapshot()))

    updated = asyncio.run(
        project_service.update_project(
            created["project_id"],
            ProjectUpdateRequest(
                project_name=created["project_name"],
                description="",
                plugin_names=[],
                bindings={SOURCE_KEY: [SOURCE_VALUE, "src_2"]},
            ),
            user_id="u1",
            user_name="用户一",
        )
    )

    assert updated["bindings"] == {SOURCE_KEY: json.dumps([SOURCE_VALUE, "src_2"])}
    assert updated["asset_sync"] == {"added": 1, "changed": 0, "deleted": 0}


def test_update_bindings_same_values_skips_asset_sync(project_db, monkeypatch):
    """多选顺序变化不算改绑：不触发资产同步，避免无意义的零差异提示。"""
    _fake_source(monkeypatch, exclusive=False)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(
        project_service.create_project(
            _create_payload(bindings={SOURCE_KEY: [SOURCE_VALUE, "src_2"]}),
            user_id="u1",
            user_name="用户一",
        )
    )

    updated = asyncio.run(
        project_service.update_project(
            created["project_id"],
            ProjectUpdateRequest(
                project_name=created["project_name"],
                description="",
                plugin_names=[],
                bindings={SOURCE_KEY: ["src_2", SOURCE_VALUE]},
            ),
            user_id="u1",
            user_name="用户一",
        )
    )

    assert "asset_sync" not in updated


def test_update_bindings_keeps_config_when_asset_sync_fails(project_db, monkeypatch):
    """资产同步失败不回滚绑定：绑定照常保存，错误随响应返回供前端提示。"""
    _fake_source(monkeypatch, exclusive=False)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(_create_asset_project(_first_snapshot()))

    async def boom(*args, **kwargs):
        raise ProjectAssetError("组内没有启用的语义模型: src_2")

    monkeypatch.setattr(project_service, "render_project_assets", boom)

    updated = asyncio.run(
        project_service.update_project(
            created["project_id"],
            ProjectUpdateRequest(
                project_name=created["project_name"],
                description="",
                plugin_names=[],
                bindings={SOURCE_KEY: [SOURCE_VALUE, "src_2"]},
            ),
            user_id="u1",
            user_name="用户一",
        )
    )

    assert updated["bindings"] == {SOURCE_KEY: json.dumps([SOURCE_VALUE, "src_2"])}
    assert updated["asset_sync"]["error"] == "项目资产物化失败: 组内没有启用的语义模型: src_2"
    assert updated["asset_sync"]["added"] == 0


def test_recreate_source_project_with_same_name_after_delete(project_db, monkeypatch):
    """软删释放名称与目录：删除后能用同名重建来源型项目。"""
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(_create_asset_project(_first_snapshot()))

    asyncio.run(project_service.delete_project(created["project_id"], user_id="u1", user_name="用户一"))
    recreated = asyncio.run(_create_asset_project(_first_snapshot()))

    assert recreated["project_name"] == created["project_name"]
    assert recreated["project_id"] != created["project_id"]


def test_update_project_cannot_bind_directory_project(project_db, monkeypatch):
    """目录型项目不能补绑来源：绑定决定目录名、资产与运行期能力，创建后不可变更。"""
    _fake_source(monkeypatch)
    created = asyncio.run(
        project_service.create_project(
            _create_payload(project_name="目录项目", bindings={}),
            user_id="u1",
            user_name="用户一",
        )
    )

    payload = ProjectUpdateRequest(
        project_name=created["project_name"],
        description="",
        plugin_names=[],
        bindings={SOURCE_KEY: SOURCE_VALUE},
    )
    with pytest.raises(project_service.ProjectValidationError, match="目录型项目不能补绑来源"):
        asyncio.run(project_service.update_project(created["project_id"], payload, user_id="u1", user_name="用户一"))


def test_preview_asset_refresh_reports_diff_without_writing(project_db, monkeypatch):
    first = _first_snapshot()
    second = {
        SEMANTIC_FILE: "model: v2\n",
        "semantic/模型B__efgh5678.yaml": "model: new\n",
        CATALOG_FILE: first[CATALOG_FILE],
    }
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [first, second])
    created = asyncio.run(_create_asset_project(first))

    preview = asyncio.run(
        project_service.preview_project_asset_refresh(
            created["project_id"],
            user_name="用户一",
            allow_non_member=True,
        )
    )

    assert preview["counts"] == {"added": 1, "changed": 1, "deleted": 0}
    root = project_dir(created["project_directory"])
    assert (root / SEMANTIC_FILE).read_text(encoding="utf-8") == first[SEMANTIC_FILE]
    assert not (root / "semantic/模型B__efgh5678.yaml").exists()


def test_refresh_asset_requires_confirm_for_changed_file(project_db, monkeypatch):
    first = _first_snapshot()
    second = {SEMANTIC_FILE: "model: v2\n", CATALOG_FILE: first[CATALOG_FILE]}
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [first, second])
    created = asyncio.run(_create_asset_project(first))
    root = project_dir(created["project_directory"])
    # 人工改写平台文件后，同路径内容不一致一律需要显式确认才覆盖
    (root / SEMANTIC_FILE).write_text("model: human\n", encoding="utf-8")

    with pytest.raises(project_service.ProjectValidationError, match="确认覆盖"):
        asyncio.run(
            project_service.refresh_project_assets(
                created["project_id"],
                user_id="u1",
                user_name="用户一",
                allow_non_member=True,
            )
        )

    asyncio.run(
        project_service.refresh_project_assets(
            created["project_id"],
            overwrite_conflicts=True,
            user_id="u1",
            user_name="用户一",
            allow_non_member=True,
        )
    )
    assert (root / SEMANTIC_FILE).read_text(encoding="utf-8") == second[SEMANTIC_FILE]


def test_refresh_asset_requires_confirmation_then_applies(project_db, monkeypatch):
    first = _first_snapshot()
    second = {SEMANTIC_FILE: "model: v2\n", CATALOG_FILE: first[CATALOG_FILE]}
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [first, second])
    created = asyncio.run(_create_asset_project(first))
    root = project_dir(created["project_directory"])
    # 人工改写平台文件：既触发冲突，又让删除侧出现待确认项
    (root / SEMANTIC_FILE).write_text("model: human\n", encoding="utf-8")
    third = {CATALOG_FILE: first[CATALOG_FILE]}
    _fake_renderer(monkeypatch, [third])

    with pytest.raises(project_service.ProjectValidationError, match="确认删除"):
        asyncio.run(
            project_service.refresh_project_assets(
                created["project_id"],
                user_id="u1",
                user_name="用户一",
                allow_non_member=True,
            )
        )

    applied = asyncio.run(
        project_service.refresh_project_assets(
            created["project_id"],
            confirm_delete=True,
            user_id="u1",
            user_name="用户一",
            allow_non_member=True,
        )
    )
    assert applied["counts"]["deleted"] == 1
    assert not (root / SEMANTIC_FILE).exists()


def test_refresh_asset_rolls_back_on_write_failure(project_db, monkeypatch):
    first = _first_snapshot()
    second = {SEMANTIC_FILE: "model: v2\n", CATALOG_FILE: first[CATALOG_FILE]}
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [first, second])
    created = asyncio.run(_create_asset_project(first))
    root = project_dir(created["project_directory"])

    def failing_apply(project_directory, writes, deletes):
        raise OSError("disk full")

    monkeypatch.setattr(project_service, "_apply_asset_files_sync", failing_apply)
    with pytest.raises(OSError):
        asyncio.run(
            project_service.refresh_project_assets(
                created["project_id"],
                overwrite_conflicts=True,
                user_id="u1",
                user_name="用户一",
                allow_non_member=True,
            )
        )

    assert (root / SEMANTIC_FILE).read_text(encoding="utf-8") == first[SEMANTIC_FILE]
