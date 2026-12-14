"""来源型项目的资产物化与增量刷新。"""

import asyncio
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.agent_app.agent_admin.daos.project_dao import ProjectDao
from apps.agent_app.agent_admin.schema import ProjectCreateRequest, ProjectUpdateRequest
from apps.agent_app.agent_admin.services import project_service
from utils.models import Base
from utils.project_asset import ProjectAssetBundle, ProjectSourceSpec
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


def test_create_project_materializes_semantic_assets(project_db, monkeypatch):
    snapshot = _first_snapshot()
    _fake_source(monkeypatch)
    calls = _fake_renderer(monkeypatch, [snapshot])

    created = asyncio.run(_create_asset_project(snapshot))

    root = project_dir(created["project_directory"])
    assert created["project_directory"] == SOURCE_DIR_NAME
    assert (root / SEMANTIC_FILE).read_text(encoding="utf-8") == snapshot[SEMANTIC_FILE]
    assert created["bindings"] == {SOURCE_KEY: SOURCE_VALUE}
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

    assert created["bindings"] == {SOURCE_KEY: SOURCE_VALUE}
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


def test_update_project_cannot_change_source_binding(project_db, monkeypatch):
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(_create_asset_project(_first_snapshot()))

    payload = ProjectUpdateRequest(
        project_name=created["project_name"],
        description="",
        plugin_names=[],
        bindings={SOURCE_KEY: "src_2"},
    )
    with pytest.raises(project_service.ProjectValidationError, match="创建后不可修改"):
        asyncio.run(project_service.update_project(created["project_id"], payload, user_id="u1", user_name="用户一"))


def test_update_project_keeps_binding_when_omitted(project_db, monkeypatch):
    """省略绑定键表示不改动：更新元信息不能把绑定写丢。"""
    _fake_source(monkeypatch)
    _fake_renderer(monkeypatch, [_first_snapshot()])
    created = asyncio.run(_create_asset_project(_first_snapshot()))

    payload = ProjectUpdateRequest(
        project_name=created["project_name"],
        description="改个描述",
        plugin_names=[],
    )
    updated = asyncio.run(
        project_service.update_project(created["project_id"], payload, user_id="u1", user_name="用户一")
    )

    assert updated["bindings"] == {SOURCE_KEY: SOURCE_VALUE}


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
    with pytest.raises(project_service.ProjectValidationError, match="创建后不可修改"):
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
