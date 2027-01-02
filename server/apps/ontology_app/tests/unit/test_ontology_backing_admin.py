"""Backing object 关系类型的 CRUD、引用保护、状态闭环与对象删除保护单测。"""

from __future__ import annotations

import asyncio
import importlib
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.ontology_app.services.ontology import (
    OntologyInvalidError,
    OntologyStateInvalidError,
    ontology_service,
)
from utils import session as dao_session
from utils.models import Base

ontology_service_module = importlib.import_module("apps.ontology_app.services.ontology.ontology_service")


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
    async def allow_certify(_self, object_type_name, **_kwargs):
        return None

    monkeypatch.setattr(ontology_service_module.OntologyService, "_require_certifiable", allow_certify)


def _object_payload(display_name="对象", properties=None, **overrides):
    payload = {
        "display_name": display_name,
        "properties": properties or [{"property_name": "id", "value_type": "Integer", "is_identifier": True}],
        "mappings": [],
        "confirm_destructive": False,
    }
    payload.update(overrides)
    return payload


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


def test_delete_backing_object_rejected_when_backing_referenced(harness, deps_ok):
    _create_backing_relation_scenario()
    with pytest.raises(OntologyStateInvalidError, match="对象支撑"):
        asyncio.run(ontology_service.delete_object_type_async("Visit"))
    assert asyncio.run(ontology_service.get_object_type_async("Visit")) is not None
    names = {row["relation_type_name"] for row in asyncio.run(ontology_service.list_relations_async())}
    assert "doctor_patients" in names

    # 先删除引用它的 backing 关系后，支撑对象类型可正常软删（其普通前置 FK 关系随之级联）
    asyncio.run(ontology_service.delete_relation_async("doctor_patients"))
    asyncio.run(ontology_service.delete_object_type_async("Visit"))
    assert asyncio.run(ontology_service.get_object_type_async("Visit")) is None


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


def test_backing_support_link_requires_single_column():
    base = {
        "relation_type_name": "visit_doctor",
        "relation_kind": "foreign_key",
        "multiplicity": "many_to_one",
        "from_object_type_id": 3,
        "to_object_type_id": 1,
    }
    link = {**base, "from_columns": ["a", "b"], "to_columns": ["id1", "id2"]}
    with pytest.raises(OntologyInvalidError, match="单列关联"):
        ontology_service._validate_backing_support_link(link, {"id": 3}, {"id": 1}, "左对象类型")
    empty = {**base, "from_columns": [], "to_columns": []}
    with pytest.raises(OntologyInvalidError, match="单列关联"):
        ontology_service._validate_backing_support_link(empty, {"id": 3}, {"id": 1}, "左对象类型")


def test_backing_support_downgrade_guard(harness, deps_ok):
    _create_backing_relation_scenario()
    for name in ("Doctor", "Patient", "Visit"):
        asyncio.run(ontology_service.set_object_type_status_async(name, "experimental", {}))
    asyncio.run(ontology_service.set_relation_status_async("visit_doctor", "experimental"))

    with pytest.raises(OntologyStateInvalidError, match="降级为 draft"):
        asyncio.run(ontology_service.set_relation_status_async("visit_doctor", "draft"))
    # 不影响被 backing 引用的前置关系正常升级
    asyncio.run(ontology_service.set_object_type_status_async("Visit", "certified", {}))
    asyncio.run(ontology_service.set_object_type_status_async("Doctor", "certified", {}))
    upgraded = asyncio.run(ontology_service.set_relation_status_async("visit_doctor", "certified"))
    assert upgraded["status"] == "certified"


def test_backing_relation_manual_upgrade_bound_includes_support_status(harness, deps_ok):
    from sqlalchemy import update

    from utils.models import ChatDataOntologyRelationType

    _create_backing_relation_scenario()
    for name in ("Doctor", "Patient", "Visit"):
        asyncio.run(ontology_service.set_object_type_status_async(name, "experimental", {}))

    # 直接通过 DAO 层 session_scope 更新（不经过状态机校验）构造前置关系为 draft 的数据
    from apps.ontology_app.daos import ontology_dao as dao_module

    async def _force():
        async with dao_module.session_scope() as session:
            await session.execute(
                update(ChatDataOntologyRelationType)
                .where(ChatDataOntologyRelationType.relation_type_name == "visit_patient")
                .values(lifecycle_status="draft")
            )

    asyncio.run(_force())
    with pytest.raises(OntologyStateInvalidError, match="前置关系"):
        asyncio.run(ontology_service.set_relation_status_async("doctor_patients", "experimental"))
