"""本体管理单测：对象类型/属性/关系类型 CRUD、校验器红线、治理门禁与状态机。

harness 与 test_setting_service 同模式：sqlite 内存库建全量表 + monkeypatch
session_scope/transaction_scope，DAO 走真实 ORM（service 事务作用域复用同一
sqlite 会话，多步写失败整体回滚）；全局枚举存在性打桩在 global_enum_service，
语义模型存在性/维度索引/所属组打桩在 semantic_config_dao。
"""

import asyncio
import importlib
import json
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.ontology_app.daos.ontology_dao import OntologyDao
from apps.ontology_app.services.ontology import (
    OntologyAlreadyExistsError,
    OntologyInvalidError,
    OntologyNameInvalidError,
    OntologyNotFoundError,
    OntologyStateInvalidError,
    ontology_service,
)
from utils import session as dao_session
from utils.models import Base

# 包 __init__ 导出的单例与模块同名，必须用 importlib 拿 service 模块本体（打桩用）
ontology_service_module = importlib.import_module("apps.ontology_app.services.ontology.ontology_service")


def _stub_enum_service(handler):
    return type("StubEnumService", (), {"get_enum_async": staticmethod(handler)})()


class _StubSemanticConfigDao:
    """语义模型 DAO 桩：存在性 + 维度索引（维度名→所属表）+ 所属数据源组。"""

    def __init__(
        self,
        existing_ids: set[str] | None = None,
        dimension_index: dict[str, dict[str, str]] | None = None,
        group_ids: dict[str, str] | None = None,
    ):
        self._existing_ids = existing_ids
        self._dimension_index = dimension_index or {}
        self._group_ids = group_ids or {}

    async def filter_existing_config_ids_async(self, config_ids):
        if self._existing_ids is None:
            return set(config_ids)
        return set(config_ids) & self._existing_ids

    async def get_config_dimensions_async(self, config_ids):
        return {config_id: self._dimension_index.get(config_id, {}) for config_id in config_ids}

    async def get_config_group_ids_async(self, config_ids):
        return {config_id: self._group_ids[config_id] for config_id in config_ids if config_id in self._group_ids}


VALID_PROPERTY = {
    "property_name": "order_id",
    "display_name": "订单ID",
    "value_type": "String",
    "is_identifier": True,
}

# 语义模型映射（层级 = 组 → 模型 → 维度映射，不触碰物理表）
SEMANTIC_MAPPING = {
    "semantic_config_id": "cfg-1",
    "column_mappings": {"order_id": "订单编号"},
}

# 维度索引桩：cfg-1/cfg-2 的维度跨 orders/users 两张表（跨表拒绝用例依赖），cfg-user 挂 users 表
DIMENSION_INDEX = {
    "cfg-1": {"订单编号": "orders", "用户编号": "users"},
    "cfg-2": {"订单编号": "orders"},
    "cfg-user": {"用户编号": "users"},
}


def _object_payload(**overrides):
    payload = {
        "display_name": "订单",
        "properties": [{**VALID_PROPERTY}],
        "mappings": [],
        "confirm_destructive": False,
    }
    payload.update(overrides)
    return payload


@pytest.fixture()
def harness(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def create_tables():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(create_tables())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def test_session_scope():
        active_session = dao_session._ORM_SESSION.get()
        if active_session is not None:
            yield active_session
            return
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    @asynccontextmanager
    async def test_transaction_scope():
        """service 事务作用域：把环境会话注入 ContextVar，DAO 复用同一 sqlite 会话。"""
        active_session = dao_session._ORM_SESSION.get()
        if active_session is not None:
            yield active_session
            return
        async with session_factory() as session:
            token = dao_session._ORM_SESSION.set(session)
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            finally:
                dao_session._ORM_SESSION.reset(token)

    monkeypatch.setattr("apps.ontology_app.daos.ontology_dao.session_scope", test_session_scope)
    monkeypatch.setattr(ontology_service_module, "transaction_scope", test_transaction_scope)
    yield {"session_factory": session_factory}


@pytest.fixture()
def deps_ok(monkeypatch):
    """外部存在性校验放行（全局枚举 + 映射的语义模型与维度），专项用例单独收紧。"""

    async def fake_get_enum(enum_name, business_domain=""):
        return {"business_domain": business_domain, "enum_name": enum_name}

    monkeypatch.setattr(ontology_service_module.global_enum_service, "get_enum_async", fake_get_enum)

    async def allow_certify(_self, object_type_name, **_kwargs):
        return None

    monkeypatch.setattr(ontology_service_module.OntologyService, "_require_certifiable", allow_certify)


def test_object_create_requires_identifier(harness, deps_ok):
    with pytest.raises(OntologyInvalidError, match="标识属性"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "Order",
                _object_payload(properties=[{**VALID_PROPERTY, "is_identifier": False}]),
            )
        )


def test_object_create_rejects_bad_api_name(harness, deps_ok):
    with pytest.raises(OntologyNameInvalidError):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "bad name!",
                _object_payload(properties=[{**VALID_PROPERTY, "property_name": "ok_id", "is_identifier": True}]),
            )
        )


def test_object_create_and_get(harness, deps_ok):
    saved = asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    assert saved["display_name"] == "订单"
    assert saved["status"] == "draft"
    detail = asyncio.run(ontology_service.get_object_type_async("Order"))
    assert detail["object_type_name"] == "Order"
    assert detail["properties"][0]["property_name"] == "order_id"
    assert detail["properties"][0]["is_identifier"] is True


def test_object_detail_exposes_source_binding_metadata(harness, deps_ok, monkeypatch):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    table = {
        "datasource_group_id": "group_a",
        "physical_table": "orders",
        "source_kind": "view",
        "columns": [{"name": "order_id", "type": "varchar"}],
        "column_types": {"order_id": "varchar"},
        "member_datasource_ids": ["member_1", "member_2"],
        "member_count": 2,
    }

    async def fake_get_table(_group_id, _table_name):
        return table

    monkeypatch.setattr(
        ontology_service_module,
        "get_group_table_async",
        fake_get_table,
    )

    asyncio.run(
        ontology_service.set_source_binding_async(
            "Order",
            {
                "datasource_group_id": "group_a",
                "physical_table": "orders",
                "source_kind": "view",
                "column_mappings": {"order_id": "order_id"},
            },
        )
    )
    detail = asyncio.run(ontology_service.get_object_type_async("Order"))

    assert detail["source_binding"]["datasource_group_id"] == "group_a"
    assert detail["source_binding"]["physical_table"] == "orders"
    assert detail["source_binding"]["source_kind"] == "view"
    assert detail["source_binding"]["member_count"] == 2


def test_object_create_rejects_duplicate_without_overwrite(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    with pytest.raises(OntologyAlreadyExistsError, match="已存在"):
        asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))


def test_certified_freeze_blocks_key_and_property_change(harness, deps_ok):
    mapping = dict(SEMANTIC_MAPPING)
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order",
            _object_payload(
                properties=[dict(VALID_PROPERTY), {"property_name": "amount", "value_type": "Decimal"}],
                mappings=[dict(mapping)],
            ),
        )
    )
    asyncio.run(ontology_service.set_object_type_status_async("Order", "certified", {}))
    # 主键组合变更：certified 直接拒绝
    with pytest.raises(OntologyStateInvalidError, match="冻结"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "Order",
                _object_payload(
                    mappings=[dict(mapping)],
                    properties=[
                        {**VALID_PROPERTY, "is_identifier": False},
                        {"property_name": "user_id", "value_type": "String", "is_identifier": True},
                    ],
                ),
                allow_overwrite=True,
            )
        )
    # 删除既有属性：certified 直接拒绝（删除非标识属性 amount）
    with pytest.raises(OntologyStateInvalidError, match="禁止删除属性"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "Order",
                _object_payload(mappings=[dict(mapping)], properties=[dict(VALID_PROPERTY)]),
                allow_overwrite=True,
            )
        )


def test_status_deprecation_rules_and_finality(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("Payment", _object_payload()))
    with pytest.raises(OntologyNotFoundError, match="替代对象类型不存在"):
        asyncio.run(
            ontology_service.set_object_type_status_async(
                "Order", "deprecated", {"successor_object_type_name": "Ghost"}
            )
        )
    asyncio.run(
        ontology_service.set_object_type_status_async("Order", "deprecated", {"successor_object_type_name": "Payment"})
    )
    with pytest.raises(OntologyStateInvalidError, match="不可逆"):
        asyncio.run(ontology_service.set_object_type_status_async("Order", "draft", {}))
    with pytest.raises(OntologyStateInvalidError, match="禁止编辑"):
        asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(), allow_overwrite=True))


def test_certified_downgrade_requires_confirm(harness, deps_ok):
    """certified 降级（experimental/draft）解除冻结保护，必须 confirm_destructive 显式确认。"""
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    asyncio.run(ontology_service.set_object_type_status_async("Order", "certified", {}))
    with pytest.raises(OntologyStateInvalidError, match="confirm_destructive"):
        asyncio.run(ontology_service.set_object_type_status_async("Order", "draft", {}))
    with pytest.raises(OntologyStateInvalidError, match="confirm_destructive"):
        asyncio.run(ontology_service.set_object_type_status_async("Order", "experimental", {}))
    downgraded = asyncio.run(
        ontology_service.set_object_type_status_async("Order", "draft", {"confirm_destructive": True})
    )
    assert downgraded["status"] == "draft"


def test_relation_column_must_reference_target_identifier(harness, deps_ok):
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order",
            _object_payload(properties=[dict(VALID_PROPERTY), {"property_name": "user_name", "value_type": "String"}]),
        )
    )
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload(properties=[dict(VALID_PROPERTY)])))
    with pytest.raises(OntologyInvalidError, match="标识属性"):
        asyncio.run(
            ontology_service.upsert_relation_async(
                "order_belongs_user",
                {
                    "from_object_type_name": "Order",
                    "to_object_type_name": "User",
                    "from_columns": ["user_name"],
                    "to_columns": ["user_name"],
                },
            )
        )
    saved = asyncio.run(
        ontology_service.upsert_relation_async(
            "order_belongs_user",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["user_name"],
                "to_columns": ["order_id"],
                "from_verbalize": "{from} 归属于 {to}",
            },
        )
    )
    assert saved["status"] == "draft"
    relation_types = asyncio.run(ontology_service.list_relations_async(from_object_type_name="Order"))
    assert relation_types[0]["from_object_type_name"] == "Order"
    assert relation_types[0]["to_object_type_name"] == "User"


def test_relation_multiplicity_closed_vocabulary(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    with pytest.raises(OntologyInvalidError, match="基数"):
        asyncio.run(
            ontology_service.upsert_relation_async(
                "r1",
                {
                    "from_object_type_name": "Order",
                    "to_object_type_name": "Order",
                    "multiplicity": "many_to_many",
                    "from_columns": ["order_id"],
                    "to_columns": ["order_id"],
                },
            )
        )


def test_relation_structural_change_requires_confirm(harness, deps_ok):
    for name, prop in (("Order", dict(VALID_PROPERTY)), ("User", dict(VALID_PROPERTY))):
        asyncio.run(ontology_service.upsert_object_type_async(name, _object_payload(properties=[prop])))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    with pytest.raises(OntologyStateInvalidError, match="破坏性变更"):
        asyncio.run(
            ontology_service.upsert_relation_async(
                "r1",
                {
                    "from_object_type_name": "User",
                    "to_object_type_name": "Order",
                    "from_columns": ["order_id"],
                    "to_columns": ["order_id"],
                },
                allow_overwrite=True,
            )
        )
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "User",
                "to_object_type_name": "Order",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
                "confirm_destructive": True,
            },
            allow_overwrite=True,
        )
    )


def test_object_downgrade_cascades_relations(harness, deps_ok):
    order_mapping = dict(SEMANTIC_MAPPING)
    user_mapping = {
        "semantic_config_id": "cfg-user",
        "column_mappings": {"order_id": "用户编号"},
    }
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[order_mapping])
        )
    )
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "User", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[user_mapping])
        )
    )
    asyncio.run(ontology_service.set_object_type_status_async("Order", "certified", {}))
    asyncio.run(ontology_service.set_object_type_status_async("User", "certified", {}))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    relation_types = asyncio.run(ontology_service.list_relations_async())
    assert relation_types[0]["status"] == "certified"
    # Order 降级 → 关系类型自动降级（升级手动）；certified 降级需显式确认
    asyncio.run(ontology_service.set_object_type_status_async("Order", "experimental", {"confirm_destructive": True}))
    relation_types = asyncio.run(ontology_service.list_relations_async())
    assert relation_types[0]["status"] == "experimental"


def test_relation_status_manual_migration(harness, deps_ok):
    """关系类型状态手动迁移：上限=两侧对象类型较低者；级联只降不升，升级走手动入口。"""
    order_mapping = dict(SEMANTIC_MAPPING)
    user_mapping = {"semantic_config_id": "cfg-user", "column_mappings": {"order_id": "用户编号"}}
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[order_mapping])
        )
    )
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "User", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[user_mapping])
        )
    )
    asyncio.run(ontology_service.set_object_type_status_async("Order", "certified", {}))
    # User 升 experimental → 关系类型创建时 derived = 两侧较低者 = experimental
    asyncio.run(ontology_service.set_object_type_status_async("User", "experimental", {}))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    # 超过上限（certified > experimental）：拒绝
    with pytest.raises(OntologyStateInvalidError, match="上限"):
        asyncio.run(ontology_service.set_relation_status_async("r1", "certified"))
    # 同状态迁移：幂等返回
    same = asyncio.run(ontology_service.set_relation_status_async("r1", "experimental"))
    assert same["status"] == "experimental"
    # User 降级 draft → 关系类型自动级联降级
    asyncio.run(ontology_service.set_object_type_status_async("User", "draft", {}))
    assert asyncio.run(ontology_service.list_relations_async())[0]["status"] == "draft"
    # 对象类型仍是 draft：关系类型升 experimental 超上限，拒绝
    with pytest.raises(OntologyStateInvalidError, match="上限"):
        asyncio.run(ontology_service.set_relation_status_async("r1", "experimental"))
    # User 升回 experimental（级联不升关系类型）→ 手动升级放行
    asyncio.run(ontology_service.set_object_type_status_async("User", "experimental", {}))
    assert asyncio.run(ontology_service.list_relations_async())[0]["status"] == "draft"
    upgraded = asyncio.run(ontology_service.set_relation_status_async("r1", "experimental"))
    assert upgraded["status"] == "experimental"


def test_relation_status_deprecated_final_and_guard(harness, deps_ok):
    """deprecated 仅随对象类型级联：手动迁移 deprecated 关系类型被拒；废弃对象类型的关系类型同样拒绝手动迁移。"""
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload(properties=[dict(VALID_PROPERTY)])))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    asyncio.run(
        ontology_service.set_object_type_status_async("Order", "deprecated", {"successor_object_type_name": "User"})
    )
    relation_types = asyncio.run(ontology_service.list_relations_async())
    assert relation_types[0]["status"] == "deprecated"
    with pytest.raises(OntologyStateInvalidError, match="终态"):
        asyncio.run(ontology_service.set_relation_status_async("r1", "draft"))
    with pytest.raises(OntologyStateInvalidError, match="deprecated"):
        asyncio.run(ontology_service.set_relation_status_async("r1", "deprecated"))


def test_enum_ref_must_exist(harness, monkeypatch):
    async def missing_enum(enum_name, business_domain=""):
        return None

    monkeypatch.setattr(ontology_service_module.global_enum_service, "get_enum_async", missing_enum)
    with pytest.raises(OntologyInvalidError, match="全局枚举不存在"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "Order",
                _object_payload(
                    properties=[
                        {**VALID_PROPERTY, "value_type": "enum", "enum_ref": "order_status"},
                    ]
                ),
            )
        )


def test_delete_object_cascades_and_certified_blocked(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload(properties=[dict(VALID_PROPERTY)])))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    mapping = dict(SEMANTIC_MAPPING)
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Cert", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[dict(mapping)])
        )
    )
    asyncio.run(ontology_service.set_object_type_status_async("Cert", "certified", {}))
    with pytest.raises(OntologyStateInvalidError, match="certified 对象类型禁止删除"):
        asyncio.run(ontology_service.delete_object_type_async("Cert"))
    asyncio.run(ontology_service.delete_object_type_async("Order"))
    assert asyncio.run(ontology_service.get_object_type_async("Order")) is None
    assert asyncio.run(ontology_service.list_relations_async(from_object_type_name="Order")) == []
    # 复活模式：同名重建复用原行
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    detail = asyncio.run(ontology_service.get_object_type_async("Order"))
    assert detail["status"] == "draft"
    assert json.dumps(detail["properties"], ensure_ascii=False)


def test_relation_from_columns_must_reference_defined_property(harness, deps_ok):
    """起始侧关联列必须引用 from 对象类型已定义的属性（外键侧不要求是标识属性）。"""
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order",
            _object_payload(properties=[dict(VALID_PROPERTY), {"property_name": "user_name", "value_type": "String"}]),
        )
    )
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload(properties=[dict(VALID_PROPERTY)])))
    with pytest.raises(OntologyInvalidError, match="已定义的属性"):
        asyncio.run(
            ontology_service.upsert_relation_async(
                "r1",
                {
                    "from_object_type_name": "Order",
                    "to_object_type_name": "User",
                    "from_columns": ["ghost_col"],
                    "to_columns": ["order_id"],
                },
            )
        )
    # 引用已定义的非标识属性：放行
    saved = asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["user_name"],
                "to_columns": ["order_id"],
            },
        )
    )
    assert saved["relation_type_name"] == "r1"


def test_property_identifier_rejects_decimal(harness, deps_ok):
    """PK 红线（对齐 Palantir）：浮点/小数类型不可做标识属性，非标识 Decimal 正常放行。"""
    with pytest.raises(OntologyInvalidError, match="不可做主键"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "Order",
                _object_payload(properties=[{**VALID_PROPERTY, "property_name": "amount", "value_type": "Decimal"}]),
            )
        )
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order",
            _object_payload(
                properties=[
                    dict(VALID_PROPERTY),
                    {
                        "property_name": "amount",
                        "display_name": "金额",
                        "value_type": "Decimal",
                        "is_identifier": False,
                    },
                ]
            ),
        )
    )
    saved = asyncio.run(ontology_service.get_object_type_async("Order"))
    assert {item["property_name"] for item in saved["properties"]} == {"order_id", "amount"}


def test_injection_bundle_excludes_non_active_relations(harness, deps_ok):
    """AI 目录只注入 certified/experimental 关系类型：draft 手动降级后不进目录（deprecated 随对象类型级联同验证）。"""
    from apps.ontology_app.daos.ontology_dao import OntologyDao

    order_mapping = dict(SEMANTIC_MAPPING)
    user_mapping = {"semantic_config_id": "cfg-user", "column_mappings": {"order_id": "用户编号"}}
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[order_mapping])
        )
    )
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "User", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[user_mapping])
        )
    )
    asyncio.run(ontology_service.set_object_type_status_async("Order", "certified", {}))
    asyncio.run(ontology_service.set_object_type_status_async("User", "certified", {}))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    # certified 关系类型注入
    bundle = asyncio.run(OntologyDao().load_injection_bundle_async(["cfg-1", "cfg-user"]))
    assert [item["relation_type_name"] for item in bundle["relation_types"]] == ["r1"]
    # 手动降级 draft → 不注入（对象类型仍 certified，排除只可能来自关系类型状态过滤）
    asyncio.run(ontology_service.set_relation_status_async("r1", "draft"))
    bundle = asyncio.run(OntologyDao().load_injection_bundle_async(["cfg-1", "cfg-user"]))
    assert bundle["relation_types"] == []
    # 手动升回 experimental → 恢复注入
    asyncio.run(ontology_service.set_relation_status_async("r1", "experimental"))
    bundle = asyncio.run(OntologyDao().load_injection_bundle_async(["cfg-1", "cfg-user"]))
    assert len(bundle["relation_types"]) == 1
    # Order 对象类型废弃 → 级联 deprecated，对象类型与关系类型双双退出目录
    asyncio.run(
        ontology_service.set_object_type_status_async("Order", "deprecated", {"successor_object_type_name": "User"})
    )
    bundle = asyncio.run(OntologyDao().load_injection_bundle_async(["cfg-1", "cfg-user"]))
    # Order 退出目录；User 仍 certified 合法保留
    assert [item["object_type_name"] for item in bundle["object_types"]] == ["User"]
    assert bundle["relation_types"] == []


def test_list_source_bindings_for_consistency(harness):
    """一致性巡检批量取活跃物理来源绑定；空入参与软删行不返回。"""
    from apps.ontology_app.daos.ontology_dao import OntologyDao
    from utils.models import ChatDataOntologySourceBinding

    async def seed():
        async with harness["session_factory"]() as session:
            session.add(
                ChatDataOntologySourceBinding(
                    object_type_id=1,
                    datasource_group_id="group-1",
                    physical_table="orders",
                    source_kind="table",
                    column_mappings_json=json.dumps({"order_id": "order_id"}, ensure_ascii=False),
                    delete_flag=0,
                )
            )
            session.add(
                ChatDataOntologySourceBinding(
                    object_type_id=2,
                    datasource_group_id="group-2",
                    physical_table="users",
                    source_kind="view",
                    column_mappings_json=json.dumps({"order_id": "order_id"}, ensure_ascii=False),
                    delete_flag=1,
                )
            )
            await session.commit()

    asyncio.run(seed())
    assert asyncio.run(OntologyDao().list_source_bindings_async([])) == []
    assert asyncio.run(OntologyDao().list_source_bindings_async([0])) == []
    bindings = asyncio.run(OntologyDao().list_source_bindings_async([1, 2, 3]))
    assert bindings == [
        {
            "object_type_id": 1,
            "datasource_group_id": "group-1",
            "physical_table": "orders",
            "source_kind": "table",
            "column_mappings": {"order_id": "order_id"},
        }
    ]


# ---------- 派生属性 P0：保留语义 / 只读 / 依赖保护 ----------


def _customer_properties(*extra: dict) -> list[dict]:
    return [
        {
            "property_name": "customer_id",
            "display_name": "客户ID",
            "value_type": "String",
            "is_identifier": True,
            "is_title": True,
        },
        {"property_name": "customer_name", "display_name": "客户名", "value_type": "String"},
        *extra,
    ]


def _order_count_property() -> dict:
    return {
        "property_name": "order_count",
        "display_name": "订单数",
        "value_type": "Integer",
        "derivation": {
            "kind": "aggregate",
            "relation_type_name": "order_belongs_to_customer",
            "operator": "count",
            "target_property": "",
        },
    }


def _seed_legacy_derivation(object_type_name: str, property_item: dict) -> dict:
    """只在测试 setup 中模拟历史派生行，绕过已封闭的 service 新建入口。"""

    async def seed() -> dict:
        dao = OntologyDao()
        object_type = await dao.get_object_type_row_async(object_type_name)
        assert object_type is not None
        properties = await dao.list_properties_async(int(object_type["id"]))
        properties = [item for item in properties if item["property_name"] != property_item.get("property_name")]
        properties.append(property_item)
        saved = await dao.replace_properties_async(int(object_type["id"]), properties, allow_delete=True)
        return next(item for item in saved if item["property_name"] == property_item.get("property_name"))

    return asyncio.run(seed())


def _setup_order_customer() -> None:
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(properties=[dict(VALID_PROPERTY)])))
    asyncio.run(
        ontology_service.upsert_object_type_async("Customer", _object_payload(properties=_customer_properties()))
    )
    asyncio.run(
        ontology_service.upsert_relation_async(
            "order_belongs_to_customer",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "Customer",
                "from_columns": ["order_id"],
                "to_columns": ["customer_id"],
            },
        )
    )


def test_derivation_omitted_keeps_definition_and_explicit_null_clears(harness, deps_ok):
    """前端未传 derivation 时保留既有定义；显式 null 才清除（防编辑保存清空数据）。"""
    _setup_order_customer()
    _seed_legacy_derivation("Customer", _order_count_property())
    saved = asyncio.run(ontology_service.get_object_type_async("Customer"))
    order_count = next(item for item in saved["properties"] if item["property_name"] == "order_count")
    assert order_count["value_type"] == "Integer"
    assert order_count["derivation"]["kind"] == "aggregate"

    # 旧前端/第三方调用不传 derivation：不能再把定义写成 NULL
    without_derivation = [
        {
            "property_name": item["property_name"],
            "display_name": item["display_name"],
            "value_type": item["value_type"],
            "is_identifier": bool(item.get("is_identifier")),
            "is_title": bool(item.get("is_title")),
        }
        for item in saved["properties"]
    ]
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Customer", _object_payload(properties=without_derivation), allow_overwrite=True
        )
    )
    kept = asyncio.run(ontology_service.get_object_type_async("Customer"))
    kept_prop = next(item for item in kept["properties"] if item["property_name"] == "order_count")
    assert kept_prop["derivation"]["operator"] == "count"
    assert kept_prop["value_type"] == "Integer"

    # 显式 null 才视为清除派生定义
    cleared = [dict(item) for item in without_derivation]
    next(item for item in cleared if item["property_name"] == "order_count")["derivation"] = None
    asyncio.run(
        ontology_service.upsert_object_type_async("Customer", _object_payload(properties=cleared), allow_overwrite=True)
    )
    final = asyncio.run(ontology_service.get_object_type_async("Customer"))
    final_prop = next(item for item in final["properties"] if item["property_name"] == "order_count")
    assert final_prop["derivation"] is None


def test_relation_columns_reject_derived_property(harness, deps_ok):
    _setup_order_customer()
    _seed_legacy_derivation("Customer", _order_count_property())
    with pytest.raises(OntologyInvalidError, match="派生属性"):
        asyncio.run(
            ontology_service.upsert_relation_async(
                "customer_orders",
                {
                    "from_object_type_name": "Customer",
                    "to_object_type_name": "Order",
                    "from_columns": ["order_count"],
                    "to_columns": ["order_id"],
                },
            )
        )


def test_delete_relation_referenced_by_derivation_is_rejected(harness, deps_ok):
    _setup_order_customer()
    _seed_legacy_derivation("Customer", _order_count_property())
    with pytest.raises(OntologyStateInvalidError, match="派生属性"):
        asyncio.run(ontology_service.delete_relation_async("order_belongs_to_customer"))


def test_removing_derivation_target_property_is_rejected(harness, deps_ok):
    _setup_order_customer()
    select_property = {
        "property_name": "customer_name_copy",
        "display_name": "客户名（选取）",
        "value_type": "String",
        "derivation": {
            "kind": "select",
            "relation_type_name": "order_belongs_to_customer",
            "operator": "",
            "target_property": "customer_name",
        },
    }
    _seed_legacy_derivation("Order", select_property)
    with pytest.raises(OntologyInvalidError, match="悬空派生属性"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "Customer",
                _object_payload(
                    properties=[
                        {
                            "property_name": "customer_id",
                            "display_name": "客户ID",
                            "value_type": "String",
                            "is_identifier": True,
                            "is_title": True,
                        }
                    ]
                ),
                allow_overwrite=True,
            )
        )


def test_relation_downgrade_to_draft_rejected_when_referenced(harness, deps_ok):
    _setup_order_customer()
    _seed_legacy_derivation("Customer", _order_count_property())
    asyncio.run(ontology_service.set_object_type_status_async("Order", "experimental", {}))
    asyncio.run(ontology_service.set_object_type_status_async("Customer", "experimental", {}))
    asyncio.run(ontology_service.set_relation_status_async("order_belongs_to_customer", "experimental"))
    with pytest.raises(OntologyStateInvalidError, match="派生属性"):
        asyncio.run(ontology_service.set_relation_status_async("order_belongs_to_customer", "draft"))


def test_object_type_delete_rejected_when_relation_referenced(harness, deps_ok):
    _setup_order_customer()
    _seed_legacy_derivation("Customer", _order_count_property())
    with pytest.raises(OntologyStateInvalidError, match="随对象类型删除"):
        asyncio.run(ontology_service.delete_object_type_async("Order"))


def test_derived_property_cannot_keep_source_binding_mapping(monkeypatch):
    class _BindingDao:
        async def get_source_binding_async(self, _object_type_id):
            return {"column_mappings": {"order_count": "order_count"}}

    monkeypatch.setattr(ontology_service, "_dao", _BindingDao())
    with pytest.raises(OntologyInvalidError, match="物理列映射"):
        asyncio.run(
            ontology_service._ensure_derived_not_physically_mapped(
                {"id": 1},
                True,
                [{"property_name": "order_count", "derivation": {"kind": "aggregate"}}],
            )
        )


# ---------- 本体（纯语义容器，不绑数据源组） ----------


def _ontology_payload(**overrides):
    payload = {"display_name": "电商交易", "description": "交易域"}
    payload.update(overrides)
    return payload


def test_ontology_crud_lifecycle(harness, deps_ok):
    # 创建
    saved = asyncio.run(ontology_service.upsert_ontology_async("ecommerce_trade", _ontology_payload()))
    assert saved["display_name"] == "电商交易"
    # 重复创建未带 allow_overwrite 拒绝（同一 API 名已被占用，走 40068）
    with pytest.raises(OntologyAlreadyExistsError, match="本体已存在"):
        asyncio.run(ontology_service.upsert_ontology_async("ecommerce_trade", _ontology_payload()))
    # 编辑（allow_overwrite）改展示名
    saved = asyncio.run(
        ontology_service.upsert_ontology_async(
            "ecommerce_trade", _ontology_payload(display_name="跨境电商"), allow_overwrite=True
        )
    )
    assert saved["display_name"] == "跨境电商"
    # 列表
    ontologies = asyncio.run(ontology_service.list_ontologies_async())
    assert [item["ontology_name"] for item in ontologies] == ["ecommerce_trade"]
    # 删除
    asyncio.run(ontology_service.delete_ontology_async("ecommerce_trade"))
    assert asyncio.run(ontology_service.list_ontologies_async()) == []
    # 再删报不存在
    with pytest.raises(OntologyNotFoundError):
        asyncio.run(ontology_service.delete_ontology_async("ecommerce_trade"))


def test_ontology_list_builds_mcp_server_url(harness, deps_ok, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_MCP_SERVER_BASE_URL", "http://127.0.0.1:5001/")
    asyncio.run(ontology_service.upsert_ontology_async("mcp_demo", _ontology_payload()))
    rows = asyncio.run(ontology_service.list_ontologies_async())
    assert rows[0]["mcp_server_url"] == "http://127.0.0.1:5001/ontology/mcp_demo/mcp"

    monkeypatch.delenv("ONTOLOGY_MCP_SERVER_BASE_URL", raising=False)
    rows = asyncio.run(ontology_service.list_ontologies_async())
    assert rows[0]["mcp_server_url"] == ""


def test_ontology_delete_blocked_when_objects_attached(harness, deps_ok):
    ontology = asyncio.run(ontology_service.upsert_ontology_async("ecommerce_trade", _ontology_payload()))
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order", _object_payload(ontology_id=int(ontology["id"])), allow_overwrite=False
        )
    )
    with pytest.raises(OntologyStateInvalidError, match="1 个对象类型"):
        asyncio.run(ontology_service.delete_ontology_async("ecommerce_trade"))


def test_object_ontology_id_validation(harness, deps_ok):
    # 本体不存在拒绝
    with pytest.raises(OntologyInvalidError, match="本体不存在"):
        asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=999)))
    # 合法本体挂接成功，详情回读 ontology_id
    ontology = asyncio.run(ontology_service.upsert_ontology_async("ecommerce_trade", _ontology_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=int(ontology["id"]))))
    detail = asyncio.run(ontology_service.get_object_type_async("Order"))
    assert detail["ontology_id"] == int(ontology["id"])
    # 未分域（ontology_id=None）合法
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Misc",
            _object_payload(
                properties=[{**VALID_PROPERTY, "property_name": "misc_id"}],
            ),
        )
    )


def test_object_ontology_reassign(harness, deps_ok):
    """拖拽换本体窄写路径：改归属不动对象类型名/属性，移出本体=ontology_id 置空。"""
    ontology_a = asyncio.run(ontology_service.upsert_ontology_async("ontology_a", _ontology_payload()))
    ontology_b = asyncio.run(
        ontology_service.upsert_ontology_async("ontology_b", _ontology_payload(display_name="供应链"))
    )
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=int(ontology_a["id"]))))

    # 换到 ontology_b
    updated = asyncio.run(ontology_service.set_object_type_ontology_async("Order", int(ontology_b["id"])))
    assert updated["ontology_id"] == int(ontology_b["id"])
    detail = asyncio.run(ontology_service.get_object_type_async("Order"))
    assert detail["ontology_id"] == int(ontology_b["id"])
    # 属性不受影响（窄写只动 ontology_id）
    assert [p["property_name"] for p in detail["properties"]] == ["order_id"]

    # 移出本体（null）
    updated = asyncio.run(ontology_service.set_object_type_ontology_async("Order", None))
    assert updated["ontology_id"] is None

    # 目标本体不存在拒绝
    with pytest.raises(OntologyNotFoundError, match="目标本体不存在"):
        asyncio.run(ontology_service.set_object_type_ontology_async("Order", 999))

    # 对象类型不存在拒绝
    with pytest.raises(OntologyNotFoundError, match="对象类型不存在"):
        asyncio.run(ontology_service.set_object_type_ontology_async("Ghost", None))


# ---------- source binding 与对象类型生命周期同步（2026-12-12 补） ----------


def _install_source_table(monkeypatch) -> None:
    """数据源元数据桩：group-1/orders 是可绑定物理表（列满足 order_id 映射）。"""

    async def _get_table(group_id: str, table_name: str):
        if (group_id, table_name) != ("group-1", "orders"):
            return None
        return {
            "datasource_group_id": group_id,
            "physical_table": table_name,
            "source_kind": "table",
            "columns": [{"name": "order_id", "type": "varchar"}],
            "column_types": {"order_id": "varchar"},
            "member_datasource_ids": ["m1"],
            "member_count": 1,
        }

    monkeypatch.setattr(ontology_service_module, "get_group_table_async", _get_table)


def _binding_payload() -> dict:
    return {
        "datasource_group_id": "group-1",
        "physical_table": "orders",
        "source_kind": "table",
        "column_mappings": {"order_id": "order_id"},
    }


def _binding_rows(harness) -> list[tuple[int, int]]:
    """读库取全部绑定行 (ontology_id, delete_flag)，用于校验同步结果而不依赖服务层读接口。"""
    from sqlalchemy import select

    from utils.models import ChatDataOntologySourceBinding

    async def fetch():
        async with harness["session_factory"]() as session:
            rows = (await session.execute(select(ChatDataOntologySourceBinding))).scalars().all()
            return [(int(row.ontology_id or 0), int(row.delete_flag or 0)) for row in rows]

    return asyncio.run(fetch())


def test_delete_object_type_soft_deletes_source_binding(harness, deps_ok, monkeypatch):
    """删除对象类型必须级联软删绑定，否则已删对象继续占用本体内该物理表的名额。"""
    _install_source_table(monkeypatch)
    ontology = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    oid = int(ontology["id"])
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=oid)))
    asyncio.run(ontology_service.set_source_binding_async("Order", _binding_payload(), ontology_id=oid))
    assert _binding_rows(harness) == [(oid, 0)]

    asyncio.run(ontology_service.delete_object_type_async("Order", ontology_id=oid))

    assert _binding_rows(harness) == [(oid, 1)]


def test_recreate_then_delete_object_type_keeps_single_binding_row(harness, deps_ok, monkeypatch):
    """删除→同名重建→重新绑表→再删除：绑定只有一行，第二次级联软删不能撞唯一键。"""
    _install_source_table(monkeypatch)
    ontology = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    oid = int(ontology["id"])
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=oid)))
    asyncio.run(ontology_service.set_source_binding_async("Order", _binding_payload(), ontology_id=oid))
    asyncio.run(ontology_service.delete_object_type_async("Order", ontology_id=oid))
    assert _binding_rows(harness) == [(oid, 1)]

    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=oid)))
    asyncio.run(ontology_service.set_source_binding_async("Order", _binding_payload(), ontology_id=oid))
    assert _binding_rows(harness) == [(oid, 0)]

    asyncio.run(ontology_service.delete_object_type_async("Order", ontology_id=oid))
    assert _binding_rows(harness) == [(oid, 1)]


def test_move_object_type_syncs_source_binding_ontology(harness, deps_ok, monkeypatch):
    """换本体后绑定归属同步到新本体：唯一键 (ontology_id, group, table, delete_flag) 跟着走。"""
    _install_source_table(monkeypatch)
    ontology_a = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    ontology_b = asyncio.run(ontology_service.upsert_ontology_async("ob", _ontology_payload(display_name="本体B")))
    a_id, b_id = int(ontology_a["id"]), int(ontology_b["id"])
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=a_id)))
    asyncio.run(ontology_service.set_source_binding_async("Order", _binding_payload(), ontology_id=a_id))
    assert _binding_rows(harness) == [(a_id, 0)]

    asyncio.run(ontology_service.set_object_type_ontology_async("Order", b_id, source_ontology_id=a_id))

    assert _binding_rows(harness) == [(b_id, 0)]


def test_ontology_datasource_groups_are_derived_from_active_object_bindings(harness, deps_ok, monkeypatch):
    """本体涉及组由活跃对象类型的 source binding 反推，不维护本体级关联表。"""
    tables = {
        ("group-1", "orders"): "table",
        ("group-1", "payments"): "table",
        ("group-2", "payments"): "table",
        ("group-3", "orders"): "table",
    }

    async def _get_table(group_id: str, table_name: str):
        kind = tables.get((group_id, table_name))
        if kind is None:
            return None
        return {
            "datasource_group_id": group_id,
            "physical_table": table_name,
            "source_kind": kind,
            "columns": [{"name": "order_id", "type": "varchar"}],
            "column_types": {"order_id": "varchar"},
            "member_datasource_ids": ["m1"],
            "member_count": 1,
        }

    monkeypatch.setattr(ontology_service_module, "get_group_table_async", _get_table)
    ontology_a = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    ontology_b = asyncio.run(ontology_service.upsert_ontology_async("ob", _ontology_payload(display_name="本体B")))
    a_id, b_id = int(ontology_a["id"]), int(ontology_b["id"])
    for name, ontology_id, group_id, table in (
        ("Order", a_id, "group-1", "orders"),
        ("Payment", a_id, "group-1", "payments"),
        ("Order", b_id, "group-3", "orders"),
    ):
        asyncio.run(ontology_service.upsert_object_type_async(name, _object_payload(ontology_id=ontology_id)))
        asyncio.run(
            ontology_service.set_source_binding_async(
                name,
                {
                    "datasource_group_id": group_id,
                    "physical_table": table,
                    "source_kind": "table",
                    "column_mappings": {"order_id": "order_id"},
                },
                ontology_id=ontology_id,
            )
        )
    asyncio.run(ontology_service.set_object_type_status_async("Order", "experimental", {}, ontology_id=a_id))
    asyncio.run(ontology_service.set_object_type_status_async("Order", "experimental", {}, ontology_id=b_id))

    assert asyncio.run(ontology_service.list_ontology_datasource_group_ids_async("oa")) == ["group-1"]
    assert asyncio.run(ontology_service.list_ontology_datasource_group_ids_async("oa", active_only=False)) == [
        "group-1"
    ]
    assert asyncio.run(ontology_service.list_ontology_datasource_group_ids_async("ob")) == ["group-3"]
    with pytest.raises(OntologyNotFoundError, match="本体不存在"):
        asyncio.run(ontology_service.list_ontology_datasource_group_ids_async("missing"))
    binding = asyncio.run(ontology_service.get_object_type_async("Order", ontology_id=b_id))["source_binding"]
    assert binding["physical_table"] == "orders"


def test_ontology_rejects_second_datasource_group(harness, deps_ok, monkeypatch):
    """同一本体下所有对象类型只能使用一个数据源组。"""

    async def _get_table(group_id: str, table_name: str):
        if (group_id, table_name) not in {("group-1", "orders"), ("group-2", "payments")}:
            return None
        return {
            "datasource_group_id": group_id,
            "physical_table": table_name,
            "source_kind": "table",
            "columns": [{"name": "order_id", "type": "varchar"}],
            "column_types": {"order_id": "varchar"},
            "member_datasource_ids": ["m1"],
            "member_count": 1,
        }

    monkeypatch.setattr(ontology_service_module, "get_group_table_async", _get_table)
    ontology = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    ontology_id = int(ontology["id"])
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=ontology_id)))
    asyncio.run(ontology_service.set_source_binding_async("Order", _binding_payload(), ontology_id=ontology_id))
    asyncio.run(ontology_service.upsert_object_type_async("Payment", _object_payload(ontology_id=ontology_id)))

    with pytest.raises(OntologyInvalidError, match="同一本体只能使用一个数据源组"):
        asyncio.run(
            ontology_service.set_source_binding_async(
                "Payment",
                {
                    "datasource_group_id": "group-2",
                    "physical_table": "payments",
                    "source_kind": "table",
                    "column_mappings": {"order_id": "order_id"},
                },
                ontology_id=ontology_id,
            )
        )

    payment_binding = asyncio.run(ontology_service.get_object_type_async("Payment", ontology_id=ontology_id))
    assert payment_binding is not None
    assert not payment_binding.get("source_binding")


def test_move_object_type_to_ontology_with_other_group_rejected(harness, deps_ok, monkeypatch):
    """换本体时目标本体已有数据源组，迁入对象必须使用同一数据源组。"""

    async def _get_table(group_id: str, table_name: str):
        if (group_id, table_name) not in {("group-1", "orders"), ("group-2", "customers")}:
            return None
        return {
            "datasource_group_id": group_id,
            "physical_table": table_name,
            "source_kind": "table",
            "columns": [{"name": "order_id", "type": "varchar"}],
            "column_types": {"order_id": "varchar"},
            "member_datasource_ids": ["m1"],
            "member_count": 1,
        }

    monkeypatch.setattr(ontology_service_module, "get_group_table_async", _get_table)
    ontology_a = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    ontology_b = asyncio.run(ontology_service.upsert_ontology_async("ob", _ontology_payload(display_name="本体B")))
    a_id, b_id = int(ontology_a["id"]), int(ontology_b["id"])
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=a_id)))
    asyncio.run(ontology_service.set_source_binding_async("Order", _binding_payload(), ontology_id=a_id))
    asyncio.run(ontology_service.upsert_object_type_async("Customer", _object_payload(ontology_id=b_id)))
    asyncio.run(
        ontology_service.set_source_binding_async(
            "Customer",
            {
                "datasource_group_id": "group-2",
                "physical_table": "customers",
                "source_kind": "table",
                "column_mappings": {"order_id": "order_id"},
            },
            ontology_id=b_id,
        )
    )

    with pytest.raises(OntologyStateInvalidError, match="同一本体只能使用一个数据源组"):
        asyncio.run(ontology_service.set_object_type_ontology_async("Order", b_id, source_ontology_id=a_id))

    assert asyncio.run(ontology_service.get_object_type_async("Order", ontology_id=a_id))["ontology_id"] == a_id


def test_move_object_type_rejected_when_target_ontology_table_taken(harness, deps_ok, monkeypatch):
    """目标本体内该表已被别的对象绑定：换本体必须显式拒绝且不落库，不靠唯一键抛 500。"""
    _install_source_table(monkeypatch)
    ontology_a = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    ontology_b = asyncio.run(ontology_service.upsert_ontology_async("ob", _ontology_payload(display_name="本体B")))
    a_id, b_id = int(ontology_a["id"]), int(ontology_b["id"])
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=a_id)))
    asyncio.run(ontology_service.set_source_binding_async("Order", _binding_payload(), ontology_id=a_id))
    asyncio.run(ontology_service.upsert_object_type_async("Customer", _object_payload(ontology_id=b_id)))
    asyncio.run(ontology_service.set_source_binding_async("Customer", _binding_payload(), ontology_id=b_id))

    with pytest.raises(OntologyStateInvalidError, match="已被 Customer 绑定"):
        asyncio.run(ontology_service.set_object_type_ontology_async("Order", b_id, source_ontology_id=a_id))

    # 整体回滚：对象类型仍在 A，绑定归属也未改动
    assert asyncio.run(ontology_service.get_object_type_async("Order", ontology_id=a_id))["ontology_id"] == a_id
    assert _binding_rows(harness) == sorted([(a_id, 0), (b_id, 0)])


def test_table_freed_after_move_allows_new_binding_in_source_ontology(harness, deps_ok, monkeypatch):
    """对象换到 B 后，A 内另一个对象可以绑定同一张物理表（A 的名额已释放）。"""
    _install_source_table(monkeypatch)
    ontology_a = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    ontology_b = asyncio.run(ontology_service.upsert_ontology_async("ob", _ontology_payload(display_name="本体B")))
    a_id, b_id = int(ontology_a["id"]), int(ontology_b["id"])
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=a_id)))
    asyncio.run(ontology_service.set_source_binding_async("Order", _binding_payload(), ontology_id=a_id))

    asyncio.run(ontology_service.set_object_type_ontology_async("Order", b_id, source_ontology_id=a_id))
    asyncio.run(ontology_service.upsert_object_type_async("Refund", _object_payload(ontology_id=a_id)))
    saved = asyncio.run(ontology_service.set_source_binding_async("Refund", _binding_payload(), ontology_id=a_id))

    assert saved["physical_table"] == "orders"
    assert sorted(_binding_rows(harness)) == sorted([(a_id, 0), (b_id, 0)])


def test_relation_and_move_scope_isolated_between_ontologies(harness, deps_ok):
    """同名对象/关系分属不同本体时互不影响：删除、状态、换本体都必须按本体定位。"""
    ontology_a = asyncio.run(ontology_service.upsert_ontology_async("oa", _ontology_payload()))
    ontology_b = asyncio.run(ontology_service.upsert_ontology_async("ob", _ontology_payload(display_name="本体B")))
    ontology_c = asyncio.run(ontology_service.upsert_ontology_async("oc", _ontology_payload(display_name="本体C")))
    a_id, b_id, c_id = int(ontology_a["id"]), int(ontology_b["id"]), int(ontology_c["id"])
    for oid in (a_id, b_id):
        asyncio.run(ontology_service.upsert_object_type_async("Customer", _object_payload(ontology_id=oid)))
        asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload(ontology_id=oid)))
    relation_payload = {
        "from_object_type_name": "Order",
        "to_object_type_name": "Customer",
        "from_columns": ["order_id"],
        "to_columns": ["order_id"],
    }
    for oid in (a_id, b_id):
        saved = asyncio.run(
            ontology_service.upsert_relation_async(
                "order_customer", {**relation_payload, "ontology_id": oid}, allow_overwrite=True
            )
        )
        assert saved["ontology_id"] == oid

    # 删除 B 的关系不能碰到 A 的同名关系
    asyncio.run(ontology_service.delete_relation_async("order_customer", ontology_id=b_id))
    assert len(asyncio.run(ontology_service.list_relations_async(ontology_id=a_id))) == 1
    assert asyncio.run(ontology_service.list_relations_async(ontology_id=b_id)) == []

    # 重建 B 后，未指定本体且同名多义时必须报错，不能静默取第一行
    asyncio.run(
        ontology_service.upsert_relation_async(
            "order_customer", {**relation_payload, "ontology_id": b_id}, allow_overwrite=True
        )
    )
    with pytest.raises(OntologyInvalidError, match="多个本体下同名"):
        asyncio.run(ontology_service.delete_relation_async("order_customer"))
    with pytest.raises(OntologyInvalidError, match="多个本体下同名"):
        asyncio.run(ontology_service.set_relation_status_async("order_customer", "draft"))

    # 对象参与活跃关系时禁止换本体；同名对象未带源本体时拒绝操作
    with pytest.raises(OntologyStateInvalidError, match="活跃关系类型"):
        asyncio.run(ontology_service.set_object_type_ontology_async("Customer", c_id, source_ontology_id=a_id))
    with pytest.raises(OntologyInvalidError, match="多个本体下同名"):
        asyncio.run(ontology_service.set_object_type_ontology_async("Customer", c_id))


# ---------- 事务原子性 ----------


def test_object_upsert_returns_full_detail(harness, deps_ok):
    """写接口返回真实详情（id/属性/映射），不再返回合成局部视图。"""
    saved = asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    assert isinstance(saved["id"], int)
    assert saved["status"] == "draft"
    assert [item["property_name"] for item in saved["properties"]] == ["order_id"]
    assert not saved.get("mappings")


def test_relation_upsert_returns_readback_without_json_keys(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload()))
    saved = asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    assert saved["relation_type_name"] == "r1"
    assert saved["from_columns"] == ["order_id"]
    assert saved["to_columns"] == ["order_id"]
    assert saved["from_object_type_name"] == "Order"
    assert saved["to_object_type_name"] == "User"
    assert "from_columns_json" not in saved
    assert "to_columns_json" not in saved


def test_object_revival_after_experimental_resets_to_draft(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    asyncio.run(ontology_service.set_object_type_status_async("Order", "experimental", {}))
    asyncio.run(ontology_service.delete_object_type_async("Order"))
    revived = asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    assert revived["status"] == "draft"
    assert asyncio.run(ontology_service.get_object_type_async("Order"))["status"] == "draft"


def test_object_revival_after_deprecation_resets_zombie_fields(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    deprecated = asyncio.run(
        ontology_service.set_object_type_status_async(
            "Order",
            "deprecated",
            {"successor_object_type_name": "User"},
        )
    )
    assert deprecated["successor_object_type_name"] == "User"
    asyncio.run(ontology_service.delete_object_type_async("Order"))
    # 同名重建 = 新对象类型：废弃状态与替代对象类型全部重置，不能复辟成不可编辑僵尸
    revived = asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    assert revived["status"] == "draft"
    assert revived["successor_object_type_name"] == ""
    # 复活后可正常编辑（不是废弃终态）
    edited = asyncio.run(
        ontology_service.upsert_object_type_async("Order", _object_payload(display_name="订单新"), allow_overwrite=True)
    )
    assert edited["display_name"] == "订单新"


def test_relation_revival_derives_status_from_endpoints(harness, deps_ok):
    """关系类型软删后同名重建：按当前两端对象类型派生状态，不沿用旧状态/不要求覆盖。"""
    order_mapping = dict(SEMANTIC_MAPPING)
    user_mapping = {"semantic_config_id": "cfg-user", "column_mappings": {"order_id": "用户编号"}}
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[order_mapping])
        )
    )
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "User", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[user_mapping])
        )
    )
    asyncio.run(ontology_service.set_object_type_status_async("Order", "certified", {}))
    asyncio.run(ontology_service.set_object_type_status_async("User", "certified", {}))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    asyncio.run(ontology_service.delete_relation_async("r1"))
    # 一端降级后重建关系类型：状态必须是两侧较低者（不能保留旧 certified）
    asyncio.run(ontology_service.set_object_type_status_async("Order", "experimental", {"confirm_destructive": True}))
    revived = asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    assert revived["status"] == "experimental"


def test_relation_structural_edit_downgrades_status(harness, deps_ok):
    """活跃关系类型改连到低状态对象类型：状态降级为 min(旧, 派生)，不能高于任一端。"""
    order_mapping = dict(SEMANTIC_MAPPING)
    user_mapping = {"semantic_config_id": "cfg-user", "column_mappings": {"order_id": "用户编号"}}
    other_mapping = {"semantic_config_id": "cfg-2", "column_mappings": {"order_id": "订单编号"}}
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[order_mapping])
        )
    )
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "User", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[user_mapping])
        )
    )
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Other", _object_payload(properties=[dict(VALID_PROPERTY)], mappings=[other_mapping])
        )
    )
    for name in ("Order", "User"):
        asyncio.run(ontology_service.set_object_type_status_async(name, "certified", {}))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )
    # Other 仍是 draft：改连到 Other（结构变更）→ 关系类型状态降级为 draft
    saved = asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "Other",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
                "confirm_destructive": True,
            },
            allow_overwrite=True,
        )
    )
    assert saved["status"] == "draft"


def test_ontology_recreate_after_delete_without_overwrite(harness, deps_ok):
    asyncio.run(ontology_service.upsert_ontology_async("ecommerce_trade", _ontology_payload()))
    asyncio.run(ontology_service.delete_ontology_async("ecommerce_trade"))
    revived = asyncio.run(
        ontology_service.upsert_ontology_async("ecommerce_trade", _ontology_payload(display_name="复活的交易"))
    )
    assert revived["display_name"] == "复活的交易"
    assert revived["delete_flag"] == 0


def test_relation_duplicate_without_overwrite_raises_already_exists(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload()))
    payload = {
        "from_object_type_name": "Order",
        "to_object_type_name": "User",
        "from_columns": ["order_id"],
        "to_columns": ["order_id"],
    }
    asyncio.run(ontology_service.upsert_relation_async("r1", payload))
    with pytest.raises(OntologyAlreadyExistsError, match="已存在"):
        asyncio.run(ontology_service.upsert_relation_async("r1", payload))


# ---------- certified 门禁 ----------


def _relation_payload(from_name="Order", to_name="User", from_columns=None, to_columns=None):
    return {
        "from_object_type_name": from_name,
        "to_object_type_name": to_name,
        "from_columns": from_columns or ["order_id"],
        "to_columns": to_columns or ["order_id"],
    }


def test_edit_blocked_when_from_columns_property_removed(harness, deps_ok):
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order",
            _object_payload(properties=[dict(VALID_PROPERTY), {"property_name": "user_name", "value_type": "String"}]),
        )
    )
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload()))
    asyncio.run(ontology_service.upsert_relation_async("r1", _relation_payload(from_columns=["user_name"])))
    with pytest.raises(OntologyInvalidError, match="关系类型 r1"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "Order", _object_payload(properties=[dict(VALID_PROPERTY)]), allow_overwrite=True
            )
        )


def test_edit_blocked_when_identifier_change_breaks_to_columns(harness, deps_ok):
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload()))
    asyncio.run(ontology_service.upsert_relation_async("r1", _relation_payload()))
    with pytest.raises(OntologyInvalidError, match="不再是标识属性"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "User",
                _object_payload(
                    properties=[
                        {"property_name": "order_id", "value_type": "String", "is_identifier": False},
                        {"property_name": "user_id", "value_type": "String", "is_identifier": True},
                    ]
                ),
                allow_overwrite=True,
            )
        )


# ---------- 其他 P2 ----------


def test_deprecate_object_type_without_reason(harness, deps_ok):
    """废弃不再要求废弃原因/删除期限：只给替代对象类型即可落库为终态 deprecated。"""
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload()))
    asyncio.run(ontology_service.upsert_object_type_async("Order", _object_payload()))
    saved = asyncio.run(
        ontology_service.set_object_type_status_async("Order", "deprecated", {"successor_object_type_name": "User"})
    )
    assert saved["status"] == "deprecated"
    assert saved["successor_object_type_name"] == "User"
    with pytest.raises(OntologyStateInvalidError, match="不可逆"):
        asyncio.run(ontology_service.set_object_type_status_async("Order", "draft", {}))


def test_ontology_name_length_limit(harness, deps_ok):
    with pytest.raises(OntologyNameInvalidError, match="长度 1-64"):
        asyncio.run(ontology_service.upsert_ontology_async("d" * 65, _ontology_payload()))


# ---------- 多源属性单源 / one_to_one from 侧唯一性（2026-10-17 补） ----------


def test_one_to_one_from_columns_require_identifier(harness, deps_ok):  # noqa: F811
    """one_to_one 起始侧关联列必须引用 from 对象类型标识属性（保证两侧唯一）。"""
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "FromObj",
            {
                "display_name": "起始对象类型",
                "properties": [
                    {"property_name": "id", "value_type": "String", "is_identifier": True},
                    {"property_name": "name", "value_type": "String"},
                ],
                "mappings": [],
            },
        )
    )
    asyncio.run(ontology_service.upsert_object_type_async("ToObj", _object_payload(display_name="目标对象类型")))
    base = {"from_object_type_name": "FromObj", "to_object_type_name": "ToObj", "multiplicity": "one_to_one"}
    with pytest.raises(OntologyInvalidError, match="标识属性"):
        asyncio.run(
            ontology_service.upsert_relation_async(
                "one_one_bad", {**base, "from_columns": ["name"], "to_columns": ["order_id"]}
            )
        )
    saved = asyncio.run(
        ontology_service.upsert_relation_async(
            "one_one_ok", {**base, "from_columns": ["id"], "to_columns": ["order_id"]}
        )
    )
    assert saved["multiplicity"] == "one_to_one"


# ---------- 派生属性（对齐 Palantir derived property，2026-10-24） ----------


def _derived_relation_fixture():
    """Order(from, 带 amount) --r1--> User(to)：聚合挂在 User，选取挂在 Order。"""
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "Order",
            _object_payload(properties=[dict(VALID_PROPERTY), {"property_name": "amount", "value_type": "Decimal"}]),
        )
    )
    asyncio.run(ontology_service.upsert_object_type_async("User", _object_payload(display_name="用户")))
    asyncio.run(
        ontology_service.upsert_relation_async(
            "r1",
            {
                "from_object_type_name": "Order",
                "to_object_type_name": "User",
                "from_columns": ["order_id"],
                "to_columns": ["order_id"],
            },
        )
    )


def test_expression_derivation_saves_with_declared_type_and_legacy_relation_reads(harness, deps_ok):
    """新表达式派生可保存；历史关系型派生仍可读取并保留声明类型。"""
    _derived_relation_fixture()
    user_props = [
        dict(VALID_PROPERTY),
        {
            "property_name": "order_id_display",
            "display_name": "订单ID展示",
            "value_type": "String",
            "derivation": {
                "kind": "expression",
                "expression": "CONCAT(order_id, '-order')",
            },
        },
    ]
    saved_user = asyncio.run(
        ontology_service.upsert_object_type_async(
            "User", _object_payload(properties=user_props, display_name="用户"), allow_overwrite=True
        )
    )
    user_by_name = {item["property_name"]: item for item in saved_user["properties"]}
    assert user_by_name["order_id_display"]["value_type"] == "String"
    assert user_by_name["order_id_display"]["derivation"]["kind"] == "expression"

    _seed_legacy_derivation(
        "User",
        {
            "property_name": "order_count",
            "display_name": "订单数",
            "value_type": "Integer",
            "derivation": {"kind": "aggregate", "relation_type_name": "r1", "operator": "count"},
        },
    )
    historical = asyncio.run(ontology_service.get_object_type_async("User"))
    historical_by_name = {item["property_name"]: item for item in historical["properties"]}
    assert historical_by_name["order_count"]["value_type"] == "Integer"
    assert historical_by_name["order_count"]["derivation"]["operator"] == "count"


def test_derived_property_rejections(harness, deps_ok, monkeypatch):
    """派生属性红线：旧关系型仅只读，新表达式结构违规仍由校验器拦截。"""
    with pytest.raises(OntologyInvalidError, match="已停止新增和修改"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "LegacyAggregate",
                _object_payload(
                    properties=[
                        dict(VALID_PROPERTY),
                        {
                            "property_name": "order_count",
                            "derivation": {"kind": "aggregate", "relation_type_name": "r1", "operator": "count"},
                        },
                    ]
                ),
            )
        )
    with pytest.raises(OntologyInvalidError, match="已停止新增和修改"):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "LegacySelect",
                _object_payload(
                    properties=[
                        dict(VALID_PROPERTY),
                        {
                            "property_name": "customer_key",
                            "derivation": {"kind": "select", "relation_type_name": "r1", "target_property": "order_id"},
                        },
                    ]
                ),
            )
        )
    _derived_relation_fixture()

    def _edit_order(properties):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "Order", _object_payload(properties=properties), allow_overwrite=True
            )
        )

    def _edit_user(properties):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                "User", _object_payload(properties=properties, display_name="用户"), allow_overwrite=True
            )
        )

    # 历史关系型定义在既有对象上新增仍拒绝，不进入方向/目标关系校验。
    with pytest.raises(OntologyInvalidError, match="已停止新增和修改"):
        _edit_user(
            [
                dict(VALID_PROPERTY),
                {
                    "property_name": "order_count",
                    "derivation": {"kind": "aggregate", "relation_type_name": "r1", "operator": "count"},
                },
            ]
        )

    # 表达式派生结构红线（validator 层）：禁标识/标题、不能引用其他派生属性。
    with pytest.raises(OntologyInvalidError, match="标识或标题"):
        _edit_user(
            [
                dict(VALID_PROPERTY),
                {
                    "property_name": "as_key",
                    "is_identifier": True,
                    "derivation": {"kind": "expression", "expression": "UPPER(order_id)"},
                },
            ]
        )
    with pytest.raises(OntologyInvalidError, match="未定义或不可计算的字段"):
        _edit_user(
            [
                dict(VALID_PROPERTY),
                {
                    "property_name": "base_expression",
                    "value_type": "String",
                    "derivation": {"kind": "expression", "expression": "UPPER(order_id)"},
                },
                {
                    "property_name": "derived_expression",
                    "value_type": "String",
                    "derivation": {
                        "kind": "expression",
                        "expression": "UPPER(base_expression)",
                    },
                },
            ]
        )
    # 表达式派生不映射物理列：先保存成功，再尝试绑定物理列。
    asyncio.run(
        ontology_service.upsert_object_type_async(
            "User",
            _object_payload(
                properties=[
                    dict(VALID_PROPERTY),
                    {
                        "property_name": "order_count",
                        "value_type": "String",
                        "derivation": {"kind": "expression", "expression": "UPPER(order_id)"},
                    },
                ],
                display_name="用户",
            ),
            allow_overwrite=True,
        )
    )

    async def _get_table(_group_id, _table_name):
        return {
            "datasource_group_id": "group-1",
            "physical_table": "orders",
            "source_kind": "table",
            "columns": [{"name": "order_id", "type": "varchar"}, {"name": "amount", "type": "decimal"}],
            "column_types": {"order_id": "varchar", "amount": "decimal"},
            "member_datasource_ids": ["m1"],
            "member_count": 1,
        }

    monkeypatch.setattr(
        ontology_service_module,
        "get_group_table_async",
        _get_table,
    )
    with pytest.raises(OntologyInvalidError, match="不映射物理列"):
        asyncio.run(
            ontology_service.set_source_binding_async(
                "User",
                {
                    "datasource_group_id": "group-1",
                    "physical_table": "orders",
                    "source_kind": "table",
                    "column_mappings": {"order_id": "order_id", "order_count": "amount"},
                },
            )
        )


def _create_backing_relation_scenario():
    """医生 / 患者 / 门诊三个对象 + 两条前置关系，构造一条 Backing object 关系。"""
    identifier = {
        "property_name": "id",
        "display_name": "ID",
        "value_type": "Integer",
        "is_identifier": True,
        "is_title": True,
    }
    for name, display_name, extra in (
        ("Doctor", "医生", []),
        ("Patient", "患者", []),
        (
            "Visit",
            "就诊",
            [
                {"property_name": "doctor_id", "display_name": "医生ID", "value_type": "Integer"},
                {"property_name": "patient_id", "display_name": "患者ID", "value_type": "Integer"},
            ],
        ),
    ):
        asyncio.run(
            ontology_service.upsert_object_type_async(
                name,
                _object_payload(display_name=display_name, properties=[dict(identifier), *extra]),
            )
        )
    asyncio.run(
        ontology_service.upsert_relation_async(
            "visit_doctor",
            {
                "from_object_type_name": "Visit",
                "to_object_type_name": "Doctor",
                "from_columns": ["doctor_id"],
                "to_columns": ["id"],
            },
        )
    )
    asyncio.run(
        ontology_service.upsert_relation_async(
            "visit_patient",
            {
                "from_object_type_name": "Visit",
                "to_object_type_name": "Patient",
                "from_columns": ["patient_id"],
                "to_columns": ["id"],
            },
        )
    )
    return asyncio.run(
        ontology_service.upsert_relation_async(
            "doctor_patients",
            {
                "relation_kind": "backing_object",
                "from_object_type_name": "Doctor",
                "to_object_type_name": "Patient",
                "backing_object_type_name": "Visit",
                "left_to_backing_link_type_name": "visit_doctor",
                "backing_to_right_link_type_name": "visit_patient",
                "multiplicity": "many_to_many",
                "from_display_name": "接诊患者",
                "to_display_name": "接诊医生",
                "description": "医生通过就诊记录接诊患者",
            },
        )
    )


def test_backing_relation_crud_and_support_link_guards(harness, deps_ok):
    saved = _create_backing_relation_scenario()
    assert saved["relation_type_name"] == "doctor_patients"
    assert saved["relation_kind"] == "backing_object"
    assert saved["from_object_type_name"] == "Doctor"
    assert saved["to_object_type_name"] == "Patient"
    assert saved["backing_object_type_name"] == "Visit"
    assert saved["left_to_backing_link_type_name"] == "visit_doctor"
    assert saved["backing_to_right_link_type_name"] == "visit_patient"
    assert saved["from_columns"] == []
    assert saved["to_columns"] == []
    assert saved["multiplicity"] == "many_to_many"

    listed = asyncio.run(ontology_service.list_relations_async(keyword="doctor_patients"))
    assert len(listed) == 1
    assert listed[0]["backing_object_type_name"] == "Visit"
    assert listed[0]["left_to_backing_link_type_name"] == "visit_doctor"

    edited = asyncio.run(
        ontology_service.upsert_relation_async(
            "doctor_patients",
            {
                "relation_kind": "backing_object",
                "from_object_type_name": "Doctor",
                "to_object_type_name": "Patient",
                "backing_object_type_name": "Visit",
                "left_to_backing_link_type_name": "visit_doctor",
                "backing_to_right_link_type_name": "visit_patient",
                "multiplicity": "many_to_many",
                "from_display_name": "接诊患者",
                "to_display_name": "接诊医生",
                "description": "编辑后的描述",
            },
            allow_overwrite=True,
        )
    )
    assert edited["description"] == "编辑后的描述"
    assert edited["backing_object_type_name"] == "Visit"

    with pytest.raises(OntologyStateInvalidError, match="前置关系"):
        asyncio.run(ontology_service.delete_relation_async("visit_doctor"))

    with pytest.raises(OntologyInvalidError, match="三个不同对象类型"):
        asyncio.run(
            ontology_service.upsert_relation_async(
                "doctor_patients",
                {
                    "relation_kind": "backing_object",
                    "from_object_type_name": "Doctor",
                    "to_object_type_name": "Patient",
                    "backing_object_type_name": "Doctor",
                    "left_to_backing_link_type_name": "visit_doctor",
                    "backing_to_right_link_type_name": "visit_patient",
                    "multiplicity": "many_to_many",
                    "confirm_destructive": True,
                },
                allow_overwrite=True,
            )
        )

    asyncio.run(ontology_service.delete_relation_async("doctor_patients"))
    assert asyncio.run(ontology_service.list_relations_async(keyword="doctor_patients")) == []
    # 主关系删除后，之前被引用的前置关系可以正常删除。
    asyncio.run(ontology_service.delete_relation_async("visit_doctor"))


def test_delete_backing_object_cascades_backing_relation(harness, deps_ok):
    _create_backing_relation_scenario()
    asyncio.run(ontology_service.delete_object_type_async("Visit"))
    names = {row["relation_type_name"] for row in asyncio.run(ontology_service.list_relations_async())}
    assert "doctor_patients" not in names


def test_backing_relation_structural_edit_requires_confirm(harness, deps_ok):
    _create_backing_relation_scenario()
    asyncio.run(
        ontology_service.upsert_relation_async(
            "visit_doctor_alt",
            {
                "from_object_type_name": "Visit",
                "to_object_type_name": "Doctor",
                "from_columns": ["patient_id"],
                "to_columns": ["id"],
            },
        )
    )
    payload = {
        "relation_kind": "backing_object",
        "from_object_type_name": "Doctor",
        "to_object_type_name": "Patient",
        "backing_object_type_name": "Visit",
        "left_to_backing_link_type_name": "visit_doctor_alt",
        "backing_to_right_link_type_name": "visit_patient",
        "multiplicity": "many_to_many",
    }
    with pytest.raises(OntologyStateInvalidError, match="破坏性变更"):
        asyncio.run(ontology_service.upsert_relation_async("doctor_patients", payload, allow_overwrite=True))
    edited = asyncio.run(
        ontology_service.upsert_relation_async(
            "doctor_patients",
            {**payload, "confirm_destructive": True},
            allow_overwrite=True,
        )
    )
    assert edited["left_to_backing_link_type_name"] == "visit_doctor_alt"

    with pytest.raises(OntologyStateInvalidError, match="前置关系"):
        asyncio.run(
            ontology_service.upsert_relation_async(
                "visit_doctor_alt",
                {
                    "from_object_type_name": "Visit",
                    "to_object_type_name": "Doctor",
                    "from_columns": ["doctor_id"],
                    "to_columns": ["id"],
                    "confirm_destructive": True,
                },
                allow_overwrite=True,
            )
        )
