"""把 ER / architecture / workflow view 转成 Archify JSON，并调用 vendored renderer 生成独立 HTML。

Archify 是独立的第三方渲染器（见 ``vendor/archify``）；这里只是在服务端通过 Node CLI
生成 HTML，前端在 sandbox iframe 中展示，不会把模型输出直接插入主文档 DOM。
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from utils.logger import get_logger

logger = get_logger(__name__)

_VENDOR_ARCHIFY = Path(__file__).resolve().parent.parent / "vendor" / "archify"
_ARCHIFY_LABELS = {"er": "Archify ERD", "architecture": "Archify 架构图", "workflow": "Archify 工作流图"}
_RENDERERS = {
    "er": _VENDOR_ARCHIFY / "renderers" / "erd" / "render-erd.mjs",
    "architecture": _VENDOR_ARCHIFY / "renderers" / "architecture" / "render-architecture.mjs",
    "workflow": _VENDOR_ARCHIFY / "renderers" / "workflow" / "render-workflow.mjs",
}
ARCHIFY_NATIVE_FIELDS: dict[str, tuple[str, ...]] = {
    "architecture": ("components", "boundaries", "connections"),
    "workflow": ("lanes", "phases", "mainPath", "nodes", "edges"),
}
_CARDINALITY = {
    "many_to_one": ("many", "one"),
    "one_to_many": ("one", "many"),
    "one_to_one": ("one", "one"),
    "many_to_many": ("many", "many"),
    "references": ("many", "one"),
}
_MAX_ARCHIFY_HTML_CHARS = 8 * 1024 * 1024


class ArchifyErdError(Exception):
    """Archify 视图渲染失败或输入不可用。"""


def _as_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return [str(value)] if value not in (None, "") else []
    return [str(item) for item in value if item not in (None, "")]


def _fk_pairs(edge: dict[str, Any]) -> list[tuple[str, str]]:
    """返回 (FK 列所在侧, 被引用侧) 的列名对：[(source_col, target_col)]。"""
    relation = str(edge.get("relation") or "").lower()
    source_cols = _as_list(edge.get("source_columns"))
    target_cols = _as_list(edge.get("target_columns"))
    if not source_cols or not target_cols:
        return []
    if relation == "one_to_many":
        return [(target, source) for source, target in zip(target_cols, source_cols, strict=False)]
    if relation in ("many_to_one", "one_to_one", "references"):
        return list(zip(source_cols, target_cols, strict=False))
    return []


def _build_fk_refs(entities: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[tuple[str, str], str]:
    """建立 col_key -> "archify_entity_id.archify_column_name" 的 FK 引用。"""
    entity_ids: dict[str, str] = {}
    columns: dict[str, set[str]] = {}
    for index, entity in enumerate(entities):
        source_id = str(entity.get("id") or "")
        entity_ids[source_id] = f"e{index + 1}"
        columns[source_id] = {
            str(column.get("name") or "") for column in entity.get("columns", []) if column.get("name")
        }

    refs: dict[tuple[str, str], str] = {}
    for edge in edges:
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        for source_col, target_col in _fk_pairs(edge):
            if source_col not in columns.get(source, set()) or target_col not in columns.get(target, set()):
                continue
            refs[(source, source_col)] = f"{entity_ids[target]}.{target_col}"
    return refs


def _attribute(column: dict[str, Any], reference: str) -> dict[str, Any]:
    attribute: dict[str, Any] = {"name": str(column.get("name") or "")}
    if column.get("type"):
        attribute["type"] = str(column["type"])
    key: list[str] = []
    if column.get("primary_key"):
        key.append("pk")
    if reference:
        key.append("fk")
    if key:
        attribute["key"] = key[0] if len(key) == 1 else key
    if reference:
        attribute["references"] = reference
    return attribute


def _nullable_columns(nodes: list[dict[str, Any]]) -> dict[tuple[str, str], bool]:
    values: dict[tuple[str, str], bool] = {}
    for node in nodes:
        node_id = str(node.get("id") or "")
        for column in node.get("columns") or []:
            if isinstance(column.get("nullable"), bool) and column.get("name"):
                values[(node_id, str(column["name"]))] = bool(column["nullable"])
    return values


def _optional_ends(edge: dict[str, Any], nullable: dict[tuple[str, str], bool]) -> dict[str, bool]:
    relation = str(edge.get("relation") or "").lower()
    source_cols = _as_list(edge.get("source_columns"))
    target_cols = _as_list(edge.get("target_columns"))
    source = str(edge.get("source") or "")
    target = str(edge.get("target") or "")
    if relation == "one_to_many":
        cols = [(target, name) for name in target_cols]
        key = "toOptional"
    elif relation in ("many_to_one", "one_to_one", "references"):
        cols = [(source, name) for name in source_cols]
        key = "fromOptional"
    else:
        return {}
    flags = [nullable.get(item) for item in cols]
    if not flags or any(flag is None for flag in flags):
        return {}
    return {key: all(flags)}


def _relationship(
    edge: dict[str, Any], entity_ids: dict[str, str], nullable: dict[tuple[str, str], bool]
) -> dict[str, Any] | None:
    source = entity_ids.get(str(edge.get("source") or ""))
    target = entity_ids.get(str(edge.get("target") or ""))
    if not source or not target:
        return None
    relation = str(edge.get("relation") or "").lower()
    from_card, to_card = _CARDINALITY.get(relation, ("many", "one"))
    relationship: dict[str, Any] = {
        "from": source,
        "to": target,
        "fromCardinality": from_card,
        "toCardinality": to_card,
    }
    if edge.get("label"):
        relationship["label"] = str(edge["label"])
    relationship.update(_optional_ends(edge, nullable))
    return relationship


def build_archify_erd(view: dict[str, Any]) -> dict[str, Any]:
    """把知识管理的 ER view record 转成 Archify ERD JSON 文档。"""
    raw_data = view.get("data")
    data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
    raw_nodes = data.get("nodes")
    raw_edges = data.get("edges")
    nodes = [node for node in raw_nodes if isinstance(node, dict)] if isinstance(raw_nodes, list) else []
    edges = [edge for edge in raw_edges if isinstance(edge, dict)] if isinstance(raw_edges, list) else []
    if not nodes:
        raise ArchifyErdError("ER 视图没有表数据")
    fk_refs = _build_fk_refs(nodes, edges)
    entity_ids = {str(node.get("id") or ""): f"e{index + 1}" for index, node in enumerate(nodes)}

    entities: list[dict[str, Any]] = []
    for node in nodes:
        node_id = str(node.get("id") or "")
        entity: dict[str, Any] = {
            "id": entity_ids[node_id],
            "label": str(node.get("label") or node_id or "table"),
        }
        if node.get("summary"):
            entity["detail"] = str(node["summary"])
        attributes = []
        for column in node.get("columns") or []:
            name = str(column.get("name") or "")
            if not name:
                continue
            attributes.append(_attribute(column, fk_refs.get((node_id, name), "")))
        entity["attributes"] = attributes
        entities.append(entity)

    nullable = _nullable_columns(nodes)
    relationships = [
        relationship for edge in edges if (relationship := _relationship(edge, entity_ids, nullable)) is not None
    ]
    meta: dict[str, Any] = {
        "title": str(view.get("title") or "ER 图"),
        "locale": "zh-CN",
        "feedback_links": False,
    }
    if view.get("summary"):
        meta["subtitle"] = str(view["summary"])
    return {
        "schema_version": 1,
        "diagram_type": "erd",
        "meta": meta,
        "entities": entities,
        "relationships": relationships,
    }


def build_archify_native_document(view: dict[str, Any], *, output_name: str | None = None) -> dict[str, Any]:
    """把 architecture/workflow view 的 data 转成 Archify 原生 JSON 文档。"""
    kind = str(view.get("kind") or "")
    if kind not in ARCHIFY_NATIVE_FIELDS:
        raise ArchifyErdError("只有 ER / 系统架构图 / 工作流图视图支持 Archify 渲染")
    raw_data = view.get("data")
    data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
    title = str(view.get("title") or kind)
    meta: dict[str, Any] = {
        "title": title,
        "locale": "zh-CN",
        "feedback_links": False,
        "output": output_name or f"{view.get('id') or 'knowledge-view'}.html",
    }
    if view.get("summary"):
        meta["subtitle"] = str(view["summary"])
    document: dict[str, Any] = {
        "schema_version": 2 if kind == "workflow" else 1,
        "diagram_type": kind,
        "meta": meta,
        "layout": {"mode": "auto"},
    }
    for field in ARCHIFY_NATIVE_FIELDS[kind]:
        if field in data:
            document[field] = data[field]
    return document


def _read_renderer_output(output: Path) -> str:
    try:
        html = output.read_text(encoding="utf-8")
    except OSError as exc:
        raise ArchifyErdError("Archify 未生成预览文件") from exc
    if len(html) > _MAX_ARCHIFY_HTML_CHARS:
        raise ArchifyErdError("Archify 预览过大")
    return html


async def _run_renderer(document: dict[str, Any], renderer: Path, label: str) -> str:
    node_bin = shutil.which("node")
    if not node_bin:
        raise ArchifyErdError(f"服务端未安装 Node.js，无法渲染 {label}")
    if not renderer.is_file():
        raise ArchifyErdError(f"{label} renderer 文件缺失")
    with tempfile.TemporaryDirectory(prefix="knowledge-archify-") as tmp_dir:
        input_path = Path(tmp_dir) / "diagram.json"
        output_path = Path(tmp_dir) / "diagram.html"
        input_path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        process = await asyncio.create_subprocess_exec(
            node_bin,
            str(renderer),
            str(input_path),
            str(output_path),
            cwd=str(_VENDOR_ARCHIFY),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
        except TimeoutError as exc:
            process.kill()
            await process.wait()
            raise ArchifyErdError(f"{label} 渲染超时") from exc
        if process.returncode != 0:
            detail = (stderr or b"").decode("utf-8", errors="replace").strip()
            logger.warning("%s 渲染失败: %s", label, detail[:2000])
            raise ArchifyErdError(f"{label} 渲染失败，请检查数据")
        return _read_renderer_output(output_path)


async def render_archify_erd(view: dict[str, Any]) -> str:
    """调用 vendored Archify ERD Node CLI，返回独立 HTML 字符串。"""
    if view.get("kind") != "er":
        raise ArchifyErdError("只有 ER 视图支持此函数")
    return await _run_renderer(build_archify_erd(view), _RENDERERS["er"], "Archify ERD")


async def render_archify_view(view: dict[str, Any]) -> str:
    """按 view.kind 调度 ER / architecture / workflow 的 Archify 渲染。"""
    kind = str(view.get("kind") or "")
    if kind == "er":
        return await render_archify_erd(view)
    if kind not in ARCHIFY_NATIVE_FIELDS:
        raise ArchifyErdError("该视图类型不支持 Archify 渲染")
    return await _run_renderer(build_archify_native_document(view), _RENDERERS[kind], _ARCHIFY_LABELS[kind])


__all__ = [
    "ArchifyErdError",
    "ARCHIFY_NATIVE_FIELDS",
    "build_archify_erd",
    "build_archify_native_document",
    "render_archify_erd",
    "render_archify_view",
]
