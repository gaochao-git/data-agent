"""本体 DAO：对象类型/属性/关系类型/数据源绑定的读写。

对象类型/属性/关系类型为三等实体（对齐 Palantir Object/Property/Link Type）。删除均为
软删：对象类型与关系类型同名重建走复活复用原行（翻回 delete_flag=0 并更新内容），属性
按 (object_type_id, property_name) 复活。对象取数直接绑定数据源组物理表/View，
本体不再持有 semantic_config 映射。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, or_, select, update

from utils.logger import get_logger
from utils.models import (
    ChatDataOntology,
    ChatDataOntologyObjectType,
    ChatDataOntologyProperty,
    ChatDataOntologyRelationType,
    ChatDataOntologySourceBinding,
)
from utils.session import session_scope

logger = get_logger(__name__)


def _ontology_scope_clause(column: Any, ontology_id: Any) -> Any:
    """本体作用域条件：None=未挂本体（IS NULL），其余按等值，避免「不传就跨本体」的退路。"""
    return column.is_(None) if ontology_id is None else column == int(ontology_id)


def _format_datetime(value: Any) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _parse_json(value: Any, expect_type: type) -> Any:
    """解析 JSON 文本，失败返回 expect_type 默认值（不静默：记录 warning）。"""
    if isinstance(value, expect_type):
        return value
    text = str(value or "").strip()
    if not text:
        return expect_type()
    try:
        parsed = json.loads(text)
    except Exception:
        logger.warning("本体 JSON 字段解析失败，按空值处理: %s", text[:120])
        return expect_type()
    return parsed if isinstance(parsed, expect_type) else expect_type()


# 写入路径键翻译：service/validator 与 API 契约使用对外键名（description/status/multiplicity），
# DB 列按「除 id 外必须 ≥2 个单词下划线」红线命名为 description_text/lifecycle_status/multiplicity_type。
# 该翻译只作用于 ORM 行字段（setattr/构造器/values），视图 dict 的对外键名不变。
_ROW_FIELD_ALIASES = {
    "description": "description_text",
    "status": "lifecycle_status",
    "multiplicity": "multiplicity_type",
}


def _to_row_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """API 键名 → ORM 行字段键名（其余键原样透传）。"""
    return {_ROW_FIELD_ALIASES.get(key, key): value for key, value in payload.items()}


def _object_type_row_to_dict(row: ChatDataOntologyObjectType, *, include_audit: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": int(row.id),
        "object_type_name": _text(row.object_type_name),
        "display_name": _text(row.display_name),
        "description": _text(row.description_text),
        "status": _text(row.lifecycle_status),
        "ontology_id": int(row.ontology_id) if row.ontology_id else None,
        "successor_object_type_name": _text(row.successor_object_type_name),
        "delete_flag": int(row.delete_flag or 0),
    }
    if include_audit:
        data.update(
            {
                "create_time": _format_datetime(row.create_time),
                "update_time": _format_datetime(row.update_time),
                "create_by": _text(row.create_by),
                "create_by_name": _text(row.create_by_name),
                "update_by": _text(row.update_by),
                "update_by_name": _text(row.update_by_name),
            }
        )
    return data


def _property_row_to_dict(row: ChatDataOntologyProperty) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "object_type_id": int(row.object_type_id),
        "property_name": _text(row.property_name),
        "display_name": _text(row.display_name),
        "description": _text(row.description_text),
        "value_type": _text(row.value_type),
        "enum_ref": _text(row.enum_ref),
        "render_hints": _parse_json(row.render_hints_json, dict),
        "derivation": _parse_json(row.derivation_json, dict) or None,
        "is_identifier": bool(row.is_identifier),
        "is_title": bool(row.is_title),
    }


def _relation_row_to_dict(row: ChatDataOntologyRelationType) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "ontology_id": int(row.ontology_id) if row.ontology_id is not None else None,
        "relation_type_name": _text(row.relation_type_name),
        "from_object_type_id": int(row.from_object_type_id),
        "to_object_type_id": int(row.to_object_type_id),
        "relation_kind": _text(row.relation_kind) or "foreign_key",
        "backing_object_type_id": int(row.backing_object_type_id) if row.backing_object_type_id is not None else None,
        "left_to_backing_link_type_id": (
            int(row.left_to_backing_link_type_id) if row.left_to_backing_link_type_id is not None else None
        ),
        "backing_to_right_link_type_id": (
            int(row.backing_to_right_link_type_id) if row.backing_to_right_link_type_id is not None else None
        ),
        "from_columns": _parse_json(row.from_columns_json, list),
        "to_columns": _parse_json(row.to_columns_json, list),
        "multiplicity": _text(row.multiplicity_type),
        "from_display_name": _text(row.from_display_name),
        "to_display_name": _text(row.to_display_name),
        "from_verbalize": _text(row.from_verbalize),
        "to_verbalize": _text(row.to_verbalize),
        "description": _text(row.description_text),
        "status": _text(row.lifecycle_status),
        "delete_flag": int(row.delete_flag or 0),
        "create_time": _format_datetime(row.create_time),
        "update_time": _format_datetime(row.update_time),
        "update_by": _text(row.update_by),
        "update_by_name": _text(row.update_by_name),
    }


class OntologyDao:
    """本体/对象类型/属性/关系类型/数据源绑定访问对象。"""

    # ---------- 本体 ----------

    def _ontology_row_to_dict(self, row: ChatDataOntology) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "ontology_name": _text(row.ontology_name),
            "display_name": _text(row.display_name),
            "description": _text(row.description_text),
            "delete_flag": int(row.delete_flag or 0),
            "create_time": _format_datetime(row.create_time),
            "update_time": _format_datetime(row.update_time),
            "update_by": _text(row.update_by),
            "update_by_name": _text(row.update_by_name),
        }

    async def list_ontologies_async(self) -> list[dict[str, Any]]:
        """列出本体（delete_flag=0），按本体名字典序。"""
        async with session_scope() as session:
            stmt = (
                select(ChatDataOntology)
                .where(ChatDataOntology.delete_flag == 0)
                .order_by(ChatDataOntology.ontology_name.asc())
            )
            rows = (await session.execute(stmt)).scalars().all()
        return [self._ontology_row_to_dict(row) for row in rows]

    async def get_ontology_row_async(
        self, ontology_name: str, *, include_deleted: bool = False
    ) -> dict[str, Any] | None:
        """按 ontology_name 读取本体行；include_deleted=True 时含软删行（复活判断用）。"""
        name = _text(ontology_name)
        if not name:
            return None
        async with session_scope() as session:
            stmt = select(ChatDataOntology).where(ChatDataOntology.ontology_name == name)
            if not include_deleted:
                stmt = stmt.where(ChatDataOntology.delete_flag == 0)
            row = (await session.execute(stmt)).scalars().first()
        return self._ontology_row_to_dict(row) if row is not None else None

    async def get_ontology_row_by_id_async(self, ontology_id: int) -> dict[str, Any] | None:
        """按 id 读取活跃本体行。"""
        async with session_scope() as session:
            row = (
                (
                    await session.execute(
                        select(ChatDataOntology).where(
                            ChatDataOntology.id == int(ontology_id),
                            ChatDataOntology.delete_flag == 0,
                        )
                    )
                )
                .scalars()
                .first()
            )
        return self._ontology_row_to_dict(row) if row is not None else None

    async def upsert_ontology_async(
        self,
        ontology_name: str,
        payload: dict[str, Any],
        *,
        allow_overwrite: bool,
        create_by: str = "",
        create_by_name: str = "",
        update_by: str = "",
        update_by_name: str = "",
    ) -> dict[str, Any] | None:
        """按 ontology_name upsert 本体：无行插入 / 软删行复活 / 活跃行需 allow_overwrite。"""
        name = _text(ontology_name)
        async with session_scope() as session:
            row = (
                (await session.execute(select(ChatDataOntology).where(ChatDataOntology.ontology_name == name)))
                .scalars()
                .first()
            )
            if row is None:
                row = ChatDataOntology(
                    ontology_name=name,
                    delete_flag=0,
                    create_by=create_by or "",
                    create_by_name=create_by_name or "",
                    update_by=update_by or "",
                    update_by_name=update_by_name or "",
                    **_to_row_fields(payload),
                )
                session.add(row)
            else:
                if int(row.delete_flag or 0) == 1:
                    row.delete_flag = 0
                elif not allow_overwrite:
                    return None
                for field, value in _to_row_fields(payload).items():
                    setattr(row, field, value)
                row.update_by = update_by or ""
                row.update_by_name = update_by_name or ""
        return {"ontology_name": name, **payload}

    async def soft_delete_ontology_async(
        self, ontology_name: str, *, update_by: str = "", update_by_name: str = ""
    ) -> bool:
        """软删本体；本体不存在或已删返回 False。挂有对象类型时由 service 层先拦。"""
        name = _text(ontology_name)
        async with session_scope() as session:
            row = (
                (
                    await session.execute(
                        select(ChatDataOntology).where(
                            ChatDataOntology.ontology_name == name,
                            ChatDataOntology.delete_flag == 0,
                        )
                    )
                )
                .scalars()
                .first()
            )
            if row is None:
                return False
            row.delete_flag = 1
            row.update_by = update_by or ""
            row.update_by_name = update_by_name or ""
        return True

    async def count_objects_by_ontology_ids_async(self, ontology_ids: list[int]) -> dict[int, int]:
        """统计各本体挂靠的活跃对象类型数（本体删除门禁用）。"""
        counts: dict[int, int] = {}
        if not ontology_ids:
            return counts
        async with session_scope() as session:
            stmt = (
                select(ChatDataOntologyObjectType.ontology_id, func.count(ChatDataOntologyObjectType.id))
                .where(
                    ChatDataOntologyObjectType.delete_flag == 0,
                    ChatDataOntologyObjectType.ontology_id.in_(ontology_ids),
                )
                .group_by(ChatDataOntologyObjectType.ontology_id)
            )
            rows = (await session.execute(stmt)).all()
        for ontology_id, count in rows:
            if ontology_id is not None:
                counts[int(ontology_id)] = int(count)
        return counts

    # ---------- 对象类型 ----------

    async def list_object_types_async(
        self, keyword: str = "", status: str = "", ontology_id: int | None = None
    ) -> list[dict[str, Any]]:
        """列出对象类型（delete_flag=0），keyword 按名称/展示名/描述模糊过滤。"""
        async with session_scope() as session:
            stmt = select(ChatDataOntologyObjectType).where(ChatDataOntologyObjectType.delete_flag == 0)
            keyword_text = _text(keyword)
            if keyword_text:
                like = f"%{keyword_text}%"
                stmt = stmt.where(
                    (ChatDataOntologyObjectType.object_type_name.like(like))
                    | (ChatDataOntologyObjectType.display_name.like(like))
                    | (ChatDataOntologyObjectType.description_text.like(like))
                )
            if _text(status):
                stmt = stmt.where(ChatDataOntologyObjectType.lifecycle_status == _text(status))
            if ontology_id is not None:
                stmt = stmt.where(ChatDataOntologyObjectType.ontology_id == int(ontology_id))
            stmt = stmt.order_by(ChatDataOntologyObjectType.object_type_name.asc())
            rows = (await session.execute(stmt)).scalars().all()
        return [_object_type_row_to_dict(row) for row in rows]

    async def get_object_type_row_async(
        self,
        object_type_name: str,
        *,
        ontology_id: int | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        """按 object_type_name 读取对象类型行；`ontology_id` 给出时限定在本体内解析。

        对象类型名只在本体内唯一，跨本体可以同名；不传 ontology_id 是历史兼容口径
        （取第一行），需要消歧的调用方必须显式传 ontology_id 或用
        :meth:`list_object_type_rows_by_name_async` 自行判断。
        """
        name = _text(object_type_name)
        if not name:
            return None
        async with session_scope() as session:
            stmt = select(ChatDataOntologyObjectType).where(ChatDataOntologyObjectType.object_type_name == name)
            if ontology_id is not None:
                stmt = stmt.where(ChatDataOntologyObjectType.ontology_id == int(ontology_id))
            if not include_deleted:
                stmt = stmt.where(ChatDataOntologyObjectType.delete_flag == 0)
            stmt = stmt.order_by(ChatDataOntologyObjectType.id.asc())
            row = (await session.execute(stmt)).scalars().first()
        return _object_type_row_to_dict(row) if row is not None else None

    async def get_object_type_row_scoped_async(
        self, object_type_name: str, ontology_id: int | None
    ) -> dict[str, Any] | None:
        """按 (本体, 对象类型名) 精确读取活跃行；ontology_id=None 表示未挂本体的对象（IS NULL）。"""
        name = _text(object_type_name)
        if not name:
            return None
        stmt = select(ChatDataOntologyObjectType).where(
            ChatDataOntologyObjectType.object_type_name == name,
            ChatDataOntologyObjectType.delete_flag == 0,
        )
        if ontology_id is None:
            stmt = stmt.where(ChatDataOntologyObjectType.ontology_id.is_(None))
        else:
            stmt = stmt.where(ChatDataOntologyObjectType.ontology_id == int(ontology_id))
        async with session_scope() as session:
            row = (await session.execute(stmt.order_by(ChatDataOntologyObjectType.id.asc()))).scalars().first()
        return _object_type_row_to_dict(row) if row is not None else None

    async def list_object_type_rows_by_name_async(
        self, object_type_name: str, *, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        """按名字列出全部候选对象类型（跨本体同名时返回多行，用于消歧）。"""
        name = _text(object_type_name)
        if not name:
            return []
        async with session_scope() as session:
            stmt = select(ChatDataOntologyObjectType).where(ChatDataOntologyObjectType.object_type_name == name)
            if not include_deleted:
                stmt = stmt.where(ChatDataOntologyObjectType.delete_flag == 0)
            stmt = stmt.order_by(ChatDataOntologyObjectType.id.asc())
            rows = (await session.execute(stmt)).scalars().all()
        return [_object_type_row_to_dict(row) for row in rows]

    async def get_object_type_row_by_id_async(self, object_type_id: int) -> dict[str, Any] | None:
        """按主键读取活跃对象类型行（跨本体同名时已由调用方消歧后的精确入口）。"""
        async with session_scope() as session:
            row = (
                (
                    await session.execute(
                        select(ChatDataOntologyObjectType).where(
                            ChatDataOntologyObjectType.id == int(object_type_id),
                            ChatDataOntologyObjectType.delete_flag == 0,
                        )
                    )
                )
                .scalars()
                .first()
            )
        return _object_type_row_to_dict(row) if row is not None else None

    async def upsert_object_type_async(
        self,
        object_type_name: str,
        payload: dict[str, Any],
        *,
        allow_overwrite: bool,
        ontology_id: int | None = None,
        create_by: str = "",
        create_by_name: str = "",
        update_by: str = "",
        update_by_name: str = "",
    ) -> dict[str, Any] | None:
        """按 (本体, object_type_name) 部分量 upsert 对象类型（仅状态机等窄写路径使用）。

        - 无行（含从未创建）→ 插入新行；
        - 软删行 → 复活复用原行，不算覆盖；
        - 活跃行 → 仅 allow_overwrite=True 时更新内容，否则返回 None。
        完整编辑（对象类型+属性原子提交）走 upsert_object_type_full_async。
        """
        name = _text(object_type_name)
        async with session_scope() as session:
            stmt = select(ChatDataOntologyObjectType).where(ChatDataOntologyObjectType.object_type_name == name)
            if ontology_id is not None:
                stmt = stmt.where(ChatDataOntologyObjectType.ontology_id == int(ontology_id))
            row = (await session.execute(stmt.order_by(ChatDataOntologyObjectType.id.asc()))).scalars().first()
            if row is None:
                session.add(
                    ChatDataOntologyObjectType(
                        object_type_name=name,
                        delete_flag=0,
                        create_by=create_by or "",
                        create_by_name=create_by_name or "",
                        update_by=update_by or "",
                        update_by_name=update_by_name or "",
                        **_to_row_fields(payload),
                    )
                )
                return {"object_type_name": name, **payload}
            if int(row.delete_flag or 0) == 1:
                row.delete_flag = 0
            elif not allow_overwrite:
                return None
            for field, value in _to_row_fields(payload).items():
                setattr(row, field, value)
            row.update_by = update_by or ""
            row.update_by_name = update_by_name or ""
        return {"object_type_name": name, **payload}

    async def upsert_object_type_full_async(
        self,
        object_type_name: str,
        row_payload: dict[str, Any],
        properties: list[dict[str, Any]],
        *,
        allow_property_delete: bool,
        create_by: str = "",
        create_by_name: str = "",
        update_by: str = "",
        update_by_name: str = "",
    ) -> dict[str, Any] | None:
        """完整编辑对象类型：对象类型行 + 属性集同事务原子提交。

        - 无行 → 插入；软删行 → 复活；活跃行 → 覆盖（service 层已完成
          allow_overwrite 门禁，此处恒覆盖）；
        - 属性按 property_name 对齐 upsert（allow_property_delete 控制缺失属性软删）。
        """
        name = _text(object_type_name)
        incoming = {str(item.get("property_name") or "").strip(): item for item in properties}
        async with session_scope() as session:
            row = await self._load_or_create_object_type_row(
                session, name, row_payload, create_by, create_by_name, update_by, update_by_name
            )
            await session.flush()
            object_type_id = int(row.id)
            rows_by_name = await self._load_property_rows(session, object_type_id)
            self._upsert_property_rows(
                session, object_type_id, incoming, rows_by_name, create_by, create_by_name, update_by, update_by_name
            )
            if allow_property_delete:
                self._soft_delete_missing_properties(rows_by_name, incoming, update_by, update_by_name)
        return {"object_type_name": name, **row_payload}

    async def _load_or_create_object_type_row(
        self,
        session: Any,
        name: str,
        row_payload: dict[str, Any],
        create_by: str,
        create_by_name: str,
        update_by: str,
        update_by_name: str,
    ) -> ChatDataOntologyObjectType:
        """读取对象类型行（含软删）；无行插入、软删行翻回复活、活跃行覆盖内容。

        对象类型名只在本体内唯一：payload 带 ontology_id 时按 (本体, 名字) 定位，
        不带时沿用历史兼容口径（只按名字取第一行）。
        """
        stmt = select(ChatDataOntologyObjectType).where(ChatDataOntologyObjectType.object_type_name == name)
        scoped_ontology_id = row_payload.get("ontology_id")
        if scoped_ontology_id is not None:
            stmt = stmt.where(ChatDataOntologyObjectType.ontology_id == int(scoped_ontology_id))
        row = (await session.execute(stmt.order_by(ChatDataOntologyObjectType.id.asc()))).scalars().first()
        if row is None:
            row = ChatDataOntologyObjectType(
                object_type_name=name,
                delete_flag=0,
                create_by=create_by or "",
                create_by_name=create_by_name or "",
                update_by=update_by or "",
                update_by_name=update_by_name or "",
                **_to_row_fields(row_payload),
            )
            session.add(row)
            return row
        row.delete_flag = 0
        for field, value in _to_row_fields(row_payload).items():
            setattr(row, field, value)
        row.update_by = update_by or ""
        row.update_by_name = update_by_name or ""
        # 只改属性集时对象行字段未变，ORM 不会自动 bump update_time；显式 touch 保证详情时间刷新。
        row.update_time = func.now()
        return row

    async def _load_property_rows(self, session: Any, object_type_id: int) -> dict[str, ChatDataOntologyProperty]:
        """按属性名索引对象类型全部属性行（含软删行，供复活对齐）。"""
        rows = (
            (
                await session.execute(
                    select(ChatDataOntologyProperty).where(ChatDataOntologyProperty.object_type_id == object_type_id)
                )
            )
            .scalars()
            .all()
        )
        return {_text(item.property_name): item for item in rows}

    async def soft_delete_object_type_async(
        self,
        object_type_name: str,
        update_by: str = "",
        update_by_name: str = "",
        *,
        ontology_id: int | None,
    ) -> None:
        """按 (本体, 对象类型名) 软删；ontology_id=None 表示未挂本体的对象（IS NULL）。

        ontology_id 必填：历史「不传=按名字删掉所有本体的同名对象」退路会让跨本体同名
        对象互相误删，调用方必须先用精确行定位好归属本体。
        """
        name = _text(object_type_name)
        if not name:
            return
        stmt = update(ChatDataOntologyObjectType).where(
            ChatDataOntologyObjectType.object_type_name == name,
            ChatDataOntologyObjectType.delete_flag == 0,
        )
        if ontology_id is None:
            stmt = stmt.where(ChatDataOntologyObjectType.ontology_id.is_(None))
        else:
            stmt = stmt.where(ChatDataOntologyObjectType.ontology_id == int(ontology_id))
        async with session_scope() as session:
            await session.execute(
                stmt.values(delete_flag=1, update_by=update_by or "", update_by_name=update_by_name or "")
            )

    async def get_objects_by_ids_async(self, object_type_ids: list[int]) -> dict[int, dict[str, Any]]:
        """按 ID 批量读对象类型（仅活跃行），校验器与关系类型行补对象类型名用。"""
        ids = {int(oid) for oid in object_type_ids if oid}
        if not ids:
            return {}
        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyObjectType).where(
                            ChatDataOntologyObjectType.id.in_(ids), ChatDataOntologyObjectType.delete_flag == 0
                        )
                    )
                )
                .scalars()
                .all()
            )
        return {int(row.id): _object_type_row_to_dict(row, include_audit=False) for row in rows}

    async def list_object_type_names_async(self) -> set[str]:
        """全部活跃对象类型 API 名集合（successor 存在性校验用）。"""
        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyObjectType.object_type_name).where(
                            ChatDataOntologyObjectType.delete_flag == 0
                        )
                    )
                )
                .scalars()
                .all()
            )
        return {_text(row) for row in rows}

    async def load_injection_bundle_async(self, semantic_config_ids: list[str] | None = None) -> dict[str, Any]:
        """装载 AI 可见本体目录：对象类型已不再绑定语义模型，注入按全量活跃对象类型加载。

        semantic_config_ids 仅为兼容旧调用保留，不再参与筛选；对象取数由物理表/View source binding 决定。
        """
        async with session_scope() as session:
            object_type_rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyObjectType).where(
                            ChatDataOntologyObjectType.delete_flag == 0,
                            ChatDataOntologyObjectType.lifecycle_status.in_(("certified", "experimental")),
                        )
                    )
                )
                .scalars()
                .all()
            )
            kept_ids = {int(row.id) for row in object_type_rows}
            if not kept_ids:
                return {"object_types": [], "properties": [], "relation_types": [], "mappings": []}
            property_rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyProperty).where(
                            ChatDataOntologyProperty.object_type_id.in_(kept_ids),
                            ChatDataOntologyProperty.delete_flag == 0,
                        )
                    )
                )
                .scalars()
                .all()
            )
            relation_rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyRelationType).where(
                            ChatDataOntologyRelationType.delete_flag == 0,
                            ChatDataOntologyRelationType.lifecycle_status.in_(("certified", "experimental")),
                            ChatDataOntologyRelationType.from_object_type_id.in_(kept_ids),
                            ChatDataOntologyRelationType.to_object_type_id.in_(kept_ids),
                        )
                    )
                )
                .scalars()
                .all()
            )
        return {
            "object_types": [_object_type_row_to_dict(row, include_audit=False) for row in object_type_rows],
            "properties": [_property_row_to_dict(row) for row in property_rows],
            "relation_types": [_relation_row_to_dict(row) for row in relation_rows],
            "mappings": [],
        }

    # ---------- 属性 ----------

    async def list_properties_async(self, object_type_id: int) -> list[dict[str, Any]]:
        """列出对象类型下全部活跃属性（按属性名排序）。"""
        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyProperty)
                        .where(
                            ChatDataOntologyProperty.object_type_id == int(object_type_id),
                            ChatDataOntologyProperty.delete_flag == 0,
                        )
                        .order_by(ChatDataOntologyProperty.property_name.asc())
                    )
                )
                .scalars()
                .all()
            )
        return [_property_row_to_dict(row) for row in rows]

    async def replace_properties_async(
        self,
        object_type_id: int,
        items: list[dict[str, Any]],
        *,
        allow_delete: bool,
        create_by: str = "",
        create_by_name: str = "",
        update_by: str = "",
        update_by_name: str = "",
    ) -> list[dict[str, Any]]:
        """全量替换对象类型属性集：items 为标准化属性字典（service 层校验后）。

        以 property_name 对齐既有行：存在则更新，软删/不存在则插入（软删行复活）；
        既有行不在 items 中时，allow_delete=True 才软删（certified 冻结属性时
        service 层传 False 并自行拦截）。
        """
        incoming = {str(item.get("property_name") or "").strip(): item for item in items}
        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyProperty).where(
                            ChatDataOntologyProperty.object_type_id == int(object_type_id),
                        )
                    )
                )
                .scalars()
                .all()
            )
            rows_by_name = {_text(row.property_name): row for row in rows}
            self._upsert_property_rows(
                session, object_type_id, incoming, rows_by_name, create_by, create_by_name, update_by, update_by_name
            )
            if allow_delete:
                self._soft_delete_missing_properties(rows_by_name, incoming, update_by, update_by_name)
            fresh = (
                (
                    await session.execute(
                        select(ChatDataOntologyProperty)
                        .where(
                            ChatDataOntologyProperty.object_type_id == int(object_type_id),
                            ChatDataOntologyProperty.delete_flag == 0,
                        )
                        .order_by(ChatDataOntologyProperty.property_name.asc())
                    )
                )
                .scalars()
                .all()
            )
            result = [_property_row_to_dict(row) for row in fresh]
        return result

    def _upsert_property_rows(
        self,
        session: Any,
        object_type_id: int,
        incoming: dict[str, dict[str, Any]],
        rows_by_name: dict[str, ChatDataOntologyProperty],
        create_by: str,
        create_by_name: str,
        update_by: str,
        update_by_name: str,
    ) -> None:
        """按 property_name 对齐 upsert 属性行（软删行复活复用）。"""
        for name, item in incoming.items():
            row = rows_by_name.get(name)
            if row is None:
                session.add(
                    ChatDataOntologyProperty(
                        object_type_id=int(object_type_id),
                        property_name=name,
                        delete_flag=0,
                        create_by=create_by or "",
                        create_by_name=create_by_name or "",
                        update_by=update_by or "",
                        update_by_name=update_by_name or "",
                        **self._property_payload(item),
                    )
                )
                continue
            if int(row.delete_flag or 0) == 1:
                row.delete_flag = 0
            for field, value in self._property_payload(item).items():
                setattr(row, field, value)
            row.update_by = update_by or ""
            row.update_by_name = update_by_name or ""

    def _soft_delete_missing_properties(
        self,
        rows_by_name: dict[str, ChatDataOntologyProperty],
        incoming: dict[str, dict[str, Any]],
        update_by: str,
        update_by_name: str,
    ) -> None:
        """软删本轮未提交的既有属性（certified 场景由 service 层拦截）。"""
        for name, row in rows_by_name.items():
            if name not in incoming and int(row.delete_flag or 0) == 0:
                row.delete_flag = 1
                row.update_by = update_by or ""
                row.update_by_name = update_by_name or ""

    # ---------- 关系类型 ----------

    async def list_relations_async(
        self,
        keyword: str = "",
        from_object_type_id: int | None = None,
        to_object_type_id: int | None = None,
        ontology_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """列出关系类型（delete_flag=0），keyword 按名称/描述/方向展示名模糊过滤。"""
        async with session_scope() as session:
            stmt = select(ChatDataOntologyRelationType).where(ChatDataOntologyRelationType.delete_flag == 0)
            keyword_text = _text(keyword)
            if keyword_text:
                like = f"%{keyword_text}%"
                stmt = stmt.where(
                    (ChatDataOntologyRelationType.relation_type_name.like(like))
                    | (ChatDataOntologyRelationType.description_text.like(like))
                    | (ChatDataOntologyRelationType.from_display_name.like(like))
                    | (ChatDataOntologyRelationType.to_display_name.like(like))
                )
            if from_object_type_id is not None:
                stmt = stmt.where(ChatDataOntologyRelationType.from_object_type_id == int(from_object_type_id))
            if to_object_type_id is not None:
                stmt = stmt.where(ChatDataOntologyRelationType.to_object_type_id == int(to_object_type_id))
            if ontology_id is not None:
                stmt = stmt.where(ChatDataOntologyRelationType.ontology_id == int(ontology_id))
            stmt = stmt.order_by(ChatDataOntologyRelationType.relation_type_name.asc())
            rows = (await session.execute(stmt)).scalars().all()
        return [_relation_row_to_dict(row) for row in rows]

    async def get_relation_row_async(
        self,
        relation_type_name: str,
        *,
        ontology_id: int | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        """按 relation_type_name 读取关系类型行；`ontology_id` 给出时限定在本体内解析。

        不传 ontology_id 是历史兼容口径（取第一行），需要消歧的调用方必须显式传
        ontology_id 或用 :meth:`list_relation_rows_by_name_async` 自行判断。
        """
        name = _text(relation_type_name)
        if not name:
            return None
        async with session_scope() as session:
            stmt = select(ChatDataOntologyRelationType).where(ChatDataOntologyRelationType.relation_type_name == name)
            if ontology_id is not None:
                stmt = stmt.where(ChatDataOntologyRelationType.ontology_id == int(ontology_id))
            if not include_deleted:
                stmt = stmt.where(ChatDataOntologyRelationType.delete_flag == 0)
            stmt = stmt.order_by(ChatDataOntologyRelationType.id.asc())
            row = (await session.execute(stmt)).scalars().first()
        return _relation_row_to_dict(row) if row is not None else None

    async def get_relation_row_scoped_async(
        self,
        relation_type_name: str,
        ontology_id: int | None,
        *,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        """按 (本体, 关系类型名) 精确读取；ontology_id=None 表示未挂本体的关系（IS NULL）。"""
        name = _text(relation_type_name)
        if not name:
            return None
        stmt = select(ChatDataOntologyRelationType).where(ChatDataOntologyRelationType.relation_type_name == name)
        if ontology_id is None:
            stmt = stmt.where(ChatDataOntologyRelationType.ontology_id.is_(None))
        else:
            stmt = stmt.where(ChatDataOntologyRelationType.ontology_id == int(ontology_id))
        if not include_deleted:
            stmt = stmt.where(ChatDataOntologyRelationType.delete_flag == 0)
        async with session_scope() as session:
            row = (await session.execute(stmt.order_by(ChatDataOntologyRelationType.id.asc()))).scalars().first()
        return _relation_row_to_dict(row) if row is not None else None

    async def list_relation_rows_by_name_async(
        self, relation_type_name: str, *, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        """按名字列出全部候选关系类型（跨本体同名时返回多行，用于消歧）。"""
        name = _text(relation_type_name)
        if not name:
            return []
        stmt = select(ChatDataOntologyRelationType).where(ChatDataOntologyRelationType.relation_type_name == name)
        if not include_deleted:
            stmt = stmt.where(ChatDataOntologyRelationType.delete_flag == 0)
        async with session_scope() as session:
            rows = (await session.execute(stmt.order_by(ChatDataOntologyRelationType.id.asc()))).scalars().all()
        return [_relation_row_to_dict(row) for row in rows]

    async def list_relation_rows_by_ids_async(self, relation_ids: list[int]) -> list[dict[str, Any]]:
        """按关系类型主键批量读取活跃行（关系名称回填与引用校验用）。"""
        ids = {int(relation_id) for relation_id in relation_ids if relation_id}
        if not ids:
            return []
        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyRelationType).where(
                            ChatDataOntologyRelationType.id.in_(ids),
                            ChatDataOntologyRelationType.delete_flag == 0,
                        )
                    )
                )
                .scalars()
                .all()
            )
        return [_relation_row_to_dict(row) for row in rows]

    async def list_backing_relations_referencing_link_async(self, link_type_id: int) -> list[dict[str, Any]]:
        """读取把指定关系类型作为前置关联的活跃 Backing object 关系。"""
        lid = int(link_type_id)
        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyRelationType).where(
                            ChatDataOntologyRelationType.delete_flag == 0,
                            ChatDataOntologyRelationType.relation_kind == "backing_object",
                            or_(
                                ChatDataOntologyRelationType.left_to_backing_link_type_id == lid,
                                ChatDataOntologyRelationType.backing_to_right_link_type_id == lid,
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )
        return [_relation_row_to_dict(row) for row in rows]

    async def upsert_relation_async(
        self,
        relation_type_name: str,
        payload: dict[str, Any],
        *,
        allow_overwrite: bool,
        create_by: str = "",
        create_by_name: str = "",
        update_by: str = "",
        update_by_name: str = "",
    ) -> dict[str, Any] | None:
        """按 (本体, relation_type_name) upsert 关系类型（软删行复活复用，语义同对象类型 upsert）。"""
        name = _text(relation_type_name)
        async with session_scope() as session:
            stmt = select(ChatDataOntologyRelationType).where(
                ChatDataOntologyRelationType.relation_type_name == name,
                _ontology_scope_clause(ChatDataOntologyRelationType.ontology_id, payload.get("ontology_id")),
            )
            row = (await session.execute(stmt.order_by(ChatDataOntologyRelationType.id.asc()))).scalars().first()
            if row is None:
                session.add(
                    ChatDataOntologyRelationType(
                        relation_type_name=name,
                        delete_flag=0,
                        create_by=create_by or "",
                        create_by_name=create_by_name or "",
                        update_by=update_by or "",
                        update_by_name=update_by_name or "",
                        **_to_row_fields(payload),
                    )
                )
            else:
                if int(row.delete_flag or 0) == 1:
                    row.delete_flag = 0
                elif not allow_overwrite:
                    return None
                for field, value in _to_row_fields(payload).items():
                    setattr(row, field, value)
                row.update_by = update_by or ""
                row.update_by_name = update_by_name or ""
        return self._build_relation_view(name, payload)

    async def soft_delete_relation_by_id_async(
        self, relation_id: int, update_by: str = "", update_by_name: str = ""
    ) -> None:
        """按主键软删单条关系类型（调用方已完成 (本体, 名字) 消歧，避免按名误删跨本体同名行）。"""
        async with session_scope() as session:
            await session.execute(
                update(ChatDataOntologyRelationType)
                .where(
                    ChatDataOntologyRelationType.id == int(relation_id),
                    ChatDataOntologyRelationType.delete_flag == 0,
                )
                .values(delete_flag=1, update_by=update_by or "", update_by_name=update_by_name or "")
            )

    async def list_relations_for_object_type_async(self, object_type_id: int) -> list[dict[str, Any]]:
        """对象类型作为 from、to 或对象支撑参与的全部活跃关系类型（级联与悬空检查用）。"""
        oid = int(object_type_id)
        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyRelationType).where(
                            or_(
                                ChatDataOntologyRelationType.from_object_type_id == oid,
                                ChatDataOntologyRelationType.to_object_type_id == oid,
                                ChatDataOntologyRelationType.backing_object_type_id == oid,
                            ),
                            ChatDataOntologyRelationType.delete_flag == 0,
                        )
                    )
                )
                .scalars()
                .all()
            )
        return [_relation_row_to_dict(row) for row in rows]

    async def set_relations_status_async(
        self, relation_ids: list[int], status: str, update_by: str = "", update_by_name: str = ""
    ) -> None:
        """批量设置关系类型状态（对象类型状态级联同步）。"""
        ids = {int(rid) for rid in relation_ids if rid}
        if not ids:
            return
        async with session_scope() as session:
            await session.execute(
                update(ChatDataOntologyRelationType)
                .where(ChatDataOntologyRelationType.id.in_(ids), ChatDataOntologyRelationType.delete_flag == 0)
                .values(lifecycle_status=_text(status), update_by=update_by or "", update_by_name=update_by_name or "")
            )

    # ---------- 视图构造 ----------

    def _build_relation_view(self, relation_type_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "relation_type_name": relation_type_name,
            **payload,
            "from_columns": _parse_json(payload.get("from_columns_json"), list),
            "to_columns": _parse_json(payload.get("to_columns_json"), list),
        }

    def _property_payload(self, item: dict[str, Any]) -> dict[str, Any]:
        """属性行内容字段（不含 object_type_id/property_name/审计字段；键=ORM 行字段名）。"""
        derivation = item.get("derivation")
        return {
            "display_name": _text(item.get("display_name")),
            "description_text": _text(item.get("description")),
            "value_type": _text(item.get("value_type")) or "String",
            "enum_ref": _text(item.get("enum_ref")),
            "render_hints_json": json.dumps(_parse_json(item.get("render_hints_json"), dict), ensure_ascii=False),
            "derivation_json": (
                json.dumps(derivation, ensure_ascii=False) if isinstance(derivation, dict) and derivation else None
            ),
            "is_identifier": 1 if item.get("is_identifier") else 0,
            "is_title": 1 if item.get("is_title") else 0,
        }

    async def list_derivation_properties_async(self) -> list[dict[str, Any]]:
        """列出全部活跃派生属性定义（依赖保护用：关系/目标属性被引用时拒绝删除或降级）。"""
        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatDataOntologyProperty).where(
                            ChatDataOntologyProperty.delete_flag == 0,
                            ChatDataOntologyProperty.derivation_json.isnot(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
        return [
            {
                "object_type_id": int(row.object_type_id),
                "property_name": _text(row.property_name),
                "derivation": _parse_json(row.derivation_json, dict) or None,
            }
            for row in rows
            if _text(row.property_name)
        ]

    async def get_source_binding_async(self, object_type_id: int) -> dict[str, Any] | None:
        async with session_scope() as session:
            stmt = select(ChatDataOntologySourceBinding).where(
                ChatDataOntologySourceBinding.object_type_id == object_type_id,
                ChatDataOntologySourceBinding.delete_flag == 0,
            )
            row = (await session.execute(stmt)).scalars().first()
            if row is None:
                return None
            return {
                "datasource_group_id": _text(row.datasource_group_id),
                "physical_table": _text(row.physical_table),
                "source_kind": _text(row.source_kind),
                "column_mappings": _parse_json(row.column_mappings_json, dict),
            }

    async def list_source_bindings_async(self, object_type_ids: list[int]) -> list[dict[str, Any]]:
        """批量取对象类型活跃物理源绑定。"""
        ids = [int(object_type_id) for object_type_id in object_type_ids if int(object_type_id or 0) > 0]
        if not ids:
            return []
        async with session_scope() as session:
            stmt = select(ChatDataOntologySourceBinding).where(
                ChatDataOntologySourceBinding.object_type_id.in_(ids),
                ChatDataOntologySourceBinding.delete_flag == 0,
            )
            rows = (await session.execute(stmt)).scalars().all()
        return [
            {
                "object_type_id": int(row.object_type_id),
                "datasource_group_id": _text(row.datasource_group_id),
                "physical_table": _text(row.physical_table),
                "source_kind": _text(row.source_kind),
                "column_mappings": _parse_json(row.column_mappings_json, dict),
            }
            for row in rows
        ]

    async def list_datasource_group_ids_by_ontology_async(
        self,
        ontology_id: int,
        *,
        active_only: bool = True,
        exclude_object_type_id: int = 0,
    ) -> list[str]:
        """按本体从对象类型物理源绑定反推数据源组，不维护本体级组关联表。"""
        normalized_id = int(ontology_id or 0)
        if normalized_id <= 0:
            return []
        stmt = (
            select(ChatDataOntologySourceBinding.datasource_group_id)
            .join(
                ChatDataOntologyObjectType,
                ChatDataOntologyObjectType.id == ChatDataOntologySourceBinding.object_type_id,
            )
            .where(
                ChatDataOntologyObjectType.ontology_id == normalized_id,
                ChatDataOntologyObjectType.delete_flag == 0,
                ChatDataOntologySourceBinding.delete_flag == 0,
            )
            .distinct()
        )
        if int(exclude_object_type_id or 0) > 0:
            stmt = stmt.where(ChatDataOntologyObjectType.id != int(exclude_object_type_id))
        if active_only:
            stmt = stmt.where(ChatDataOntologyObjectType.lifecycle_status.in_(("certified", "experimental")))
        async with session_scope() as session:
            rows = (await session.execute(stmt)).scalars().all()
        return sorted({_text(group_id) for group_id in rows if _text(group_id)})

    async def list_source_binding_conflicts_async(
        self,
        datasource_group_id: str,
        physical_table: str,
        *,
        ontology_id: int | None = None,
        exclude_object_type_id: int = 0,
    ) -> list[dict[str, Any]]:
        """同一本体内该数据源组物理表已被哪些活跃对象类型绑定。

        本体之间完全隔离：不同本体可各自绑定同一张表，因此必须按 ontology_id 过滤；
        ontology_id=None 表示未挂本体的对象范围（IS NULL）。
        """
        async with session_scope() as session:
            stmt = (
                select(
                    ChatDataOntologySourceBinding.object_type_id,
                    ChatDataOntologyObjectType.object_type_name,
                )
                .join(
                    ChatDataOntologyObjectType,
                    ChatDataOntologyObjectType.id == ChatDataOntologySourceBinding.object_type_id,
                )
                .where(
                    ChatDataOntologySourceBinding.datasource_group_id == _text(datasource_group_id),
                    ChatDataOntologySourceBinding.physical_table == _text(physical_table),
                    ChatDataOntologySourceBinding.delete_flag == 0,
                    ChatDataOntologyObjectType.delete_flag == 0,
                )
            )
            if ontology_id is None:
                stmt = stmt.where(ChatDataOntologyObjectType.ontology_id.is_(None))
            else:
                stmt = stmt.where(ChatDataOntologyObjectType.ontology_id == int(ontology_id))
            if int(exclude_object_type_id or 0) > 0:
                stmt = stmt.where(ChatDataOntologySourceBinding.object_type_id != int(exclude_object_type_id))
            rows = (await session.execute(stmt)).all()
        return [{"object_type_id": int(row[0]), "object_type_name": _text(row[1])} for row in rows]

    async def upsert_source_binding_async(
        self,
        object_type_id: int,
        *,
        ontology_id: int | None,
        datasource_group_id: str,
        physical_table: str,
        source_kind: str,
        column_mappings: dict[str, str],
        operator: str,
        operator_name: str,
    ) -> dict[str, Any]:
        async with session_scope() as session:
            # 一对象一行：软删行也要查出来复活，否则同名重建后会插出第二行，
            # 下次删除级联置 delete_flag=1 时撞 uniq_source_binding_object。
            stmt = select(ChatDataOntologySourceBinding).where(
                ChatDataOntologySourceBinding.object_type_id == object_type_id,
            )
            row = (await session.execute(stmt)).scalars().first()
            if row is None:
                row = ChatDataOntologySourceBinding(
                    object_type_id=object_type_id,
                    ontology_id=ontology_id,
                    datasource_group_id=datasource_group_id,
                    physical_table=physical_table,
                    source_kind=source_kind,
                    column_mappings_json=json.dumps(column_mappings, ensure_ascii=False),
                    delete_flag=0,
                    create_by=operator,
                    create_by_name=operator_name,
                    update_by=operator,
                    update_by_name=operator_name,
                )
            else:
                row.ontology_id = ontology_id
                row.datasource_group_id = datasource_group_id
                row.physical_table = physical_table
                row.source_kind = source_kind
                row.column_mappings_json = json.dumps(column_mappings, ensure_ascii=False)
                # 软删行复活：一对象一行，不能新插第二行
                row.delete_flag = 0
                row.update_by = operator
                row.update_by_name = operator_name
            session.add(row)
            await session.flush()
            return {
                "datasource_group_id": _text(row.datasource_group_id),
                "physical_table": _text(row.physical_table),
                "source_kind": _text(row.source_kind),
                "column_mappings": column_mappings,
            }

    async def soft_delete_source_binding_by_object_type_async(
        self, object_type_id: int, update_by: str = "", update_by_name: str = ""
    ) -> None:
        """把该对象类型的活跃绑定置 delete_flag=1（删除对象类型时级联释放物理表占用）。"""
        if int(object_type_id or 0) <= 0:
            return
        async with session_scope() as session:
            await session.execute(
                update(ChatDataOntologySourceBinding)
                .where(
                    ChatDataOntologySourceBinding.object_type_id == int(object_type_id),
                    ChatDataOntologySourceBinding.delete_flag == 0,
                )
                .values(delete_flag=1, update_by=update_by or "", update_by_name=update_by_name or "")
            )

    async def update_source_binding_ontology_async(
        self, object_type_id: int, ontology_id: int | None, update_by: str = "", update_by_name: str = ""
    ) -> None:
        """同步该对象类型活跃绑定的归属本体（换本体后「一源一对象类型」唯一键跟着走）。"""
        if int(object_type_id or 0) <= 0:
            return
        async with session_scope() as session:
            await session.execute(
                update(ChatDataOntologySourceBinding)
                .where(
                    ChatDataOntologySourceBinding.object_type_id == int(object_type_id),
                    ChatDataOntologySourceBinding.delete_flag == 0,
                )
                .values(
                    ontology_id=ontology_id,
                    update_by=update_by or "",
                    update_by_name=update_by_name or "",
                )
            )
