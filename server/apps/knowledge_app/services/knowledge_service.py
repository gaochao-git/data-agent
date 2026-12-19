"""独立知识库：raw 原始资料、Markdown Wiki 和派生图谱。"""

from __future__ import annotations

import fcntl
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import yaml

from utils.logger import get_logger

from .archify_erd import ARCHIFY_NATIVE_FIELDS, ArchifyErdError, render_archify_view
from .knowledge_flow_relations import extract_wiki_flow_relations
from .knowledge_scenario_extractor import extract_scenario_wiki
from .knowledge_views import (
    KnowledgeViewError,
    delete_views_for_wiki,
    get_wiki_view,
    load_views,
    save_view_record,
)
from .knowledge_views import (
    generate_wiki_view as generate_view_from_llm,
)
from .knowledge_wiki_compiler import RAW_UPLOAD_EXTENSIONS, compile_raw_to_pages
from .office_preview import render_office_preview

WIKI_LINK_PATTERN = re.compile(r"\[\[([^\[\]|]+)(?:\|[^\]]+)?\]\]")
MARKDOWN_WIKI_LINK_PATTERN = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)\)")
WIKI_STATUSES = ("draft", "reviewed")
WIKI_VIEW_TYPES = ("knowledge", "mindmap")
RAW_OFFICE_PREVIEW_MAX_BYTES = 50 * 1024 * 1024

logger = get_logger(__name__)

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


class KnowledgeStoreError(Exception):
    """知识库存储错误。"""


class KnowledgeNotFoundError(KnowledgeStoreError):
    """知识库记录不存在。"""


class KnowledgeValidationError(KnowledgeStoreError):
    """知识库输入不合法。"""


class KnowledgeBusyError(KnowledgeStoreError):
    """同一知识库已有 Graphify 生成任务在运行。"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _graphify_wiki_id(filename: str) -> str:
    return f"wiki-graphify-{hashlib.sha1(filename.encode('utf-8')).hexdigest()[:12]}"


def _safe_relative_path(value: str) -> str:
    parts = [part for part in value.replace("\\", "/").split("/") if part not in ("", ".", "..")]
    return "/".join(parts)


def _clean_managed_name(value: str, label: str) -> str:
    name = value.strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise KnowledgeValidationError(f"{label}不能为空且不能包含路径分隔符")
    return name


def _normalize_wiki_view_type(value: str | None) -> str:
    view_type = str(value or "").strip()
    if view_type and view_type not in WIKI_VIEW_TYPES:
        raise KnowledgeValidationError("Wiki 图谱类型不合法")
    return view_type


def _normalize_managed_directory(value: str) -> str:
    normalized = value.replace("\\", "/").strip("/")
    parts = [part for part in normalized.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise KnowledgeValidationError("目录路径不合法")
    return "/".join(parts)


def _lock_for(path: str) -> threading.Lock:
    with _LOCKS_GUARD:
        if path not in _LOCKS:
            _LOCKS[path] = threading.Lock()
        return _LOCKS[path]


def _wiki_to_markdown(wiki: dict[str, Any]) -> str:
    meta = {
        "id": wiki["id"],
        "title": wiki["title"],
        "status": wiki["status"],
        "source_ids": wiki["source_ids"],
        "created_at": wiki["created_at"],
        "updated_at": wiki["updated_at"],
    }
    if wiki.get("group"):
        meta["group"] = wiki["group"]
    for key in (
        "origin",
        "manually_edited",
        "generated_hash",
        "generated_file",
        "created_by",
        "summary",
        "wiki_type",
        "view_type",
    ):
        if key in wiki and wiki[key] not in (None, ""):
            meta[key] = wiki[key]
    return f"---\n{yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()}\n---\n{wiki.get('content', '')}"


def _markdown_to_wiki(text: str) -> dict[str, Any] | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    if end < 0:
        return None
    try:
        meta = yaml.safe_load(text[4:end])
    except yaml.YAMLError:
        return None
    if not isinstance(meta, dict) or not meta.get("id") or not meta.get("title"):
        return None
    content = text[end + 4 :].lstrip("\n")
    wiki_id = str(meta["id"])
    return {
        "id": wiki_id,
        "title": str(meta["title"]),
        "status": str(meta.get("status") or "draft"),
        "source_ids": [str(item) for item in (meta.get("source_ids") or [])],
        "created_at": str(meta.get("created_at") or ""),
        "updated_at": str(meta.get("updated_at") or ""),
        "group": str(meta.get("group") or ""),
        "origin": str(meta.get("origin") or ("graphify" if wiki_id.startswith("wiki-graphify-") else "manual")),
        "manually_edited": meta.get("manually_edited") is True,
        "generated_hash": str(meta.get("generated_hash") or ""),
        "generated_file": str(meta.get("generated_file") or ""),
        "created_by": str(meta.get("created_by") or ""),
        "summary": str(meta.get("summary") or ""),
        "wiki_type": str(meta.get("wiki_type") or ""),
        "view_type": str(meta.get("view_type") or ""),
        "content": content,
    }


def _raw_directory(item: dict[str, Any]) -> str:
    path = str(item.get("source_path") or "").replace("\\", "/").strip().strip("/")
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _graph_nodes(raw: list[dict[str, Any]], wiki: list[dict[str, Any]]) -> list[dict[str, Any]]:
    nodes = [
        {
            "id": f"wiki:{item['id']}",
            "label": item["title"],
            "type": "wiki",
            "status": item.get("status") or "draft",
            "wiki_type": item.get("wiki_type") or "",
            "group": item.get("group") or "",
            "summary": item.get("summary") or "",
        }
        for item in wiki
    ]
    nodes.extend(
        {"id": f"raw:{item['id']}", "label": item["title"], "type": "raw", "directory": _raw_directory(item)}
        for item in raw
    )
    return nodes


def _citation_edges(wiki: list[dict[str, Any]], raw_ids: set[str]) -> list[dict[str, Any]]:
    return [
        {
            "id": f"cite:{item['id']}:{source_id}",
            "source": f"wiki:{item['id']}",
            "target": f"raw:{source_id}",
            "relation": "cites",
            "label": "引用",
        }
        for item in wiki
        for source_id in item.get("source_ids") or []
        if source_id in raw_ids
    ]


def _wiki_link_edges(wiki: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_title = {item["title"].strip(): item for item in wiki}
    by_file = {str(item.get("generated_file") or ""): item for item in wiki if item.get("generated_file")}
    for item in wiki:
        by_file.setdefault(f"{item['title']}.md", item)
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in wiki:
        targets: list[dict[str, Any]] = []
        for match in WIKI_LINK_PATTERN.finditer(str(item.get("content") or "")):
            target = by_title.get(match.group(1).strip())
            if target:
                targets.append(target)
        for match in MARKDOWN_WIKI_LINK_PATTERN.finditer(str(item.get("content") or "")):
            href = match.group(1).strip()
            if href.startswith(("http:", "https:", "mailto:", "#")):
                continue
            target_file = Path(unquote(href.split("#", 1)[0]).replace("\\", "/")).name
            target = by_file.get(target_file)
            if target:
                targets.append(target)
        for target in targets:
            pair = (item["id"], target["id"])
            if target["id"] == item["id"] or pair in seen:
                continue
            seen.add(pair)
            edges.append(
                {
                    "id": f"link:{item['id']}:{target['id']}",
                    "source": f"wiki:{item['id']}",
                    "target": f"wiki:{target['id']}",
                    "relation": "links",
                    "label": "关联",
                }
            )
    return edges


def build_knowledge_graph(
    raw: list[dict[str, Any]],
    wiki: list[dict[str, Any]],
    extra_edges: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """由 Wiki 的引用、WikiLink 和持久化的流程关系派生图谱。"""
    nodes = _graph_nodes(raw, wiki)
    edges = _citation_edges(wiki, {str(item.get("id") or "") for item in raw}) + _wiki_link_edges(wiki)
    valid_node_ids = {str(node.get("id") or "") for node in nodes}
    wiki_by_id = {str(item.get("id") or ""): item for item in wiki}
    seen_edges = {str(edge.get("id") or "") for edge in edges}
    seen_relations = {(edge["source"], edge["target"], edge.get("relation")) for edge in edges}
    for extra in extra_edges or []:
        if not isinstance(extra, dict):
            continue
        source, target = str(extra.get("source") or ""), str(extra.get("target") or "")
        relation = str(extra.get("relation") or "")
        if (
            source == target
            or relation not in ("next", "condition", "approval")
            or (source, target, relation) in seen_relations
        ):
            continue
        new_nodes: list[dict[str, Any]] = []
        missing_node = False
        for side, node_id in (("source", source), ("target", target)):
            if node_id in valid_node_ids:
                continue
            label = str(extra.get(f"{side}_label") or "").strip()
            parent = wiki_by_id.get(str(extra.get(f"{side}_wiki_id") or ""))
            if not node_id.startswith("step:") or not label or not parent:
                missing_node = True
                break
            new_nodes.append(
                {
                    "id": node_id,
                    "label": label,
                    "type": "step",
                    "wiki_type": "flow_step",
                    "wiki_id": str(parent.get("id") or ""),
                    "group": str(parent.get("group") or ""),
                    "summary": f"流程步骤 · {parent.get('title') or ''}",
                    "degree": 0,
                }
            )
        if missing_node:
            continue
        for new_node in new_nodes:
            nodes.append(new_node)
            valid_node_ids.add(new_node["id"])
        extra_id = str(extra.get("id") or f"flow:{source}:{target}:{relation}")
        if extra_id in seen_edges:
            continue
        seen_edges.add(extra_id)
        seen_relations.add((source, target, relation))
        edge = {
            "id": extra_id,
            "source": source,
            "target": target,
            "relation": relation,
            "label": {"next": "下一步", "condition": "条件", "approval": "审批"}[relation],
            "origin": "llm",
        }
        if extra.get("evidence"):
            edge["evidence"] = str(extra["evidence"])
        edges.append(edge)
    degree: dict[str, int] = {}
    for edge in edges:
        degree[edge["source"]] = degree.get(edge["source"], 0) + 1
        degree[edge["target"]] = degree.get(edge["target"], 0) + 1
    for node in nodes:
        node["degree"] = degree.get(node["id"], 0)
    return {"nodes": nodes, "edges": edges}


CONCEPT_GRAPH_NODE_LIMIT = 2000


def _empty_concept_graph(available: bool = False) -> dict[str, Any]:
    return {
        "available": available,
        "nodes": [],
        "edges": [],
        "stats": {
            "node_count": 0,
            "edge_count": 0,
            "community_count": 0,
            "truncated": False,
            "total_node_count": 0,
            "total_edge_count": 0,
        },
    }


def _concept_graph_payload(data: Any) -> dict[str, Any]:
    """把 Graphify 的 graph.json 裁成前端 ECharts 需要的实体/关系子集。"""
    if not isinstance(data, dict):
        return _empty_concept_graph()
    raw_nodes_value = data.get("nodes")
    raw_nodes: list[Any] = raw_nodes_value if isinstance(raw_nodes_value, list) else []
    raw_links_value = data.get("links")
    raw_links: list[Any] = raw_links_value if isinstance(raw_links_value, list) else []
    edges_value = data.get("edges")
    if not raw_links and isinstance(edges_value, list):
        raw_links = edges_value
    nodes: dict[str, dict[str, Any]] = {}
    for raw in raw_nodes:
        if not isinstance(raw, dict):
            continue
        node_id = str(raw.get("id") or "").strip()
        if not node_id:
            continue
        community = raw.get("community_name") or raw.get("community") or ""
        nodes[node_id] = {
            "id": node_id,
            "label": str(raw.get("label") or node_id),
            "type": str(raw.get("file_type") or "concept"),
            "community": str(community),
            "source_file": str(raw.get("source_file") or ""),
            "source_location": str(raw.get("source_location") or ""),
            "degree": 0,
        }
    edges: list[dict[str, Any]] = []
    for raw in raw_links:
        if not isinstance(raw, dict):
            continue
        source, target = str(raw.get("source") or ""), str(raw.get("target") or "")
        if source not in nodes or target not in nodes:
            continue
        score = raw.get("confidence_score")
        try:
            confidence_score = float(score) if score is not None else 1.0
        except (TypeError, ValueError):
            confidence_score = 0.0
        edges.append(
            {
                "source": source,
                "target": target,
                "relation": str(raw.get("relation") or "related"),
                "confidence": str(raw.get("confidence") or ""),
                "confidence_score": confidence_score,
                "source_file": str(raw.get("source_file") or ""),
            }
        )
        nodes[source]["degree"] += 1
        nodes[target]["degree"] += 1
    total_node_count, total_edge_count = len(nodes), len(edges)
    truncated = total_node_count > CONCEPT_GRAPH_NODE_LIMIT
    if truncated:
        kept = sorted(nodes.values(), key=lambda node: (-node["degree"], node["label"], node["id"]))[
            :CONCEPT_GRAPH_NODE_LIMIT
        ]
        kept_ids = {node["id"] for node in kept}
        edges = [edge for edge in edges if edge["source"] in kept_ids and edge["target"] in kept_ids]
        nodes = {node["id"]: node for node in kept}
        for node in nodes.values():
            node["degree"] = 0
        for edge in edges:
            nodes[edge["source"]]["degree"] += 1
            nodes[edge["target"]]["degree"] += 1
    community_count = len({node["community"] for node in nodes.values() if node["community"]})
    return {
        "available": True,
        "nodes": list(nodes.values()),
        "edges": edges,
        "stats": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "community_count": community_count,
            "truncated": truncated,
            "total_node_count": total_node_count,
            "total_edge_count": total_edge_count,
        },
    }


def _bases_root() -> Path:
    home = os.environ.get("CHAT_DATA_HOME")
    if not home:
        raise KnowledgeStoreError("CHAT_DATA_HOME 未配置")
    return Path(home) / "knowledge" / "bases"


def knowledge_base_dir(base_id: str) -> Path:
    if not re.fullmatch(r"kb-[0-9a-f]{12}", base_id):
        raise KnowledgeNotFoundError("知识库不存在")
    return _bases_root() / base_id


class KnowledgeBaseService:
    """独立的多知识库注册表：每个知识库一个目录和 meta.json。"""

    def list_bases(self) -> list[dict[str, Any]]:
        root = _bases_root()
        if not root.exists():
            return []
        bases: list[dict[str, Any]] = []
        for directory in root.iterdir():
            meta_path = directory / "meta.json"
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(meta, dict) and meta.get("id") and meta.get("name"):
                try:
                    stats = KnowledgeService(str(meta["id"])).get_state()["stats"]
                    meta = {**meta, "raw_count": stats["raw_count"], "wiki_count": stats["wiki_count"]}
                except KnowledgeStoreError:
                    meta = {**meta, "raw_count": 0, "wiki_count": 0}
                bases.append(meta)
        return sorted(bases, key=lambda item: str(item.get("updated_at") or ""), reverse=True)

    def create_base(self, *, name: str, description: str = "", created_by: str = "") -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise KnowledgeValidationError("知识库名称不能为空")
        if len(name) > 100:
            raise KnowledgeValidationError("知识库名称不能超过 100 个字符")
        if any(str(item.get("name") or "").casefold() == name.casefold() for item in self.list_bases()):
            raise KnowledgeValidationError("同名知识库已存在")
        base_id = f"kb-{uuid.uuid4().hex[:12]}"
        directory = knowledge_base_dir(base_id)
        (directory / "raw" / "files").mkdir(parents=True, exist_ok=True)
        (directory / "wiki").mkdir(parents=True, exist_ok=True)
        now = _now()
        meta = {
            "id": base_id,
            "name": name,
            "description": description.strip(),
            "created_by": created_by,
            "created_at": now,
            "updated_at": now,
        }
        (directory / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def get_base(self, base_id: str) -> dict[str, Any]:
        meta_path = knowledge_base_dir(base_id) / "meta.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KnowledgeNotFoundError("知识库不存在") from exc
        if not isinstance(meta, dict) or not meta.get("name"):
            raise KnowledgeNotFoundError("知识库不存在")
        return meta

    def rename_base(self, base_id: str, name: str) -> dict[str, Any]:
        new_name = _clean_managed_name(name, "知识库名称")
        if len(new_name) > 100:
            raise KnowledgeValidationError("知识库名称不能超过 100 个字符")
        meta = self.get_base(base_id)
        if any(
            item["id"] != base_id and str(item.get("name") or "").casefold() == new_name.casefold()
            for item in self.list_bases()
        ):
            raise KnowledgeValidationError("同名知识库已存在")
        meta["name"] = new_name
        meta["updated_at"] = _now()
        meta_path = knowledge_base_dir(base_id) / "meta.json"
        temp_path = meta_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(meta_path)
        return meta

    def delete_base(self, base_id: str) -> None:
        self.get_base(base_id)
        shutil.rmtree(knowledge_base_dir(base_id))


class KnowledgeService:
    """单个知识库的 raw / Wiki / Graphify 派生图谱。"""

    def __init__(self, base_id: str) -> None:
        self.base_id = base_id
        self.root = knowledge_base_dir(base_id)

    def _raw_manifest(self) -> Path:
        return self.root / "raw" / "manifest.json"

    def _wiki_dir(self) -> Path:
        return self.root / "wiki"

    def _lock(self) -> threading.Lock:
        return _lock_for(str(self.root))

    def _load_raw(self) -> list[dict[str, Any]]:
        path = self._raw_manifest()
        if not path.exists():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []

    def _save_raw(self, items: list[dict[str, Any]]) -> None:
        path = self._raw_manifest()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _raw_directories_path(self) -> Path:
        return self.root / "raw" / "directories.json"

    def _load_raw_directories(self) -> list[str]:
        path = self._raw_directories_path()
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return (
            sorted({str(name).strip().strip("/") for name in data if str(name).strip().strip("/")})
            if isinstance(data, list)
            else []
        )

    def _save_raw_directories(self, names: list[str]) -> None:
        path = self._raw_directories_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(set(names)), ensure_ascii=False, indent=2), encoding="utf-8")

    def _raw_directory_paths_unlocked(self, items: list[dict[str, Any]] | None = None) -> set[str]:
        paths = set(self._load_raw_directories())
        for item in items if items is not None else self._load_raw():
            source = _safe_relative_path(str(item.get("source_path") or item.get("filename") or ""))
            parts = source.split("/")
            for index in range(1, len(parts)):
                paths.add("/".join(parts[:index]))
        return paths

    def get_raw_item(self, raw_id: str) -> dict[str, Any]:
        with self._lock():
            item = next((item for item in self._load_raw() if item.get("id") == raw_id), None)
        if item is None:
            raise KnowledgeNotFoundError("原始资料不存在")
        return item

    def raw_file(self, raw_id: str) -> tuple[Path, str]:
        item = self.get_raw_item(raw_id)
        filename = Path(str(item.get("filename") or "")).name
        if not filename:
            raise KnowledgeNotFoundError("该资料没有上传文件")
        files_root = (self.root / "raw" / "files").resolve()
        path = (files_root / raw_id / filename).resolve()
        if not path.is_relative_to(files_root) or not path.is_file():
            raise KnowledgeNotFoundError("原始文件不存在")
        mime_type = str(item.get("mime_type") or mimetypes.guess_type(filename)[0] or "application/octet-stream")
        return path, mime_type

    async def raw_office_preview(self, raw_id: str) -> dict[str, Any]:
        """复用工作区 OfficeCLI 引擎，把 docx/xlsx/pptx 渲染为 HTML 预览。"""
        path, _ = self.raw_file(raw_id)
        suffix = path.suffix.lower()
        if suffix in (".doc", ".ppt", ".xls"):
            raise KnowledgeValidationError("旧版 Office 格式暂不支持预览，请另存为 docx、pptx 或 xlsx")
        if suffix not in (".docx", ".xlsx", ".pptx"):
            raise KnowledgeValidationError("该文件类型不支持 Office HTML 预览")
        try:
            return await render_office_preview(path, max_bytes=RAW_OFFICE_PREVIEW_MAX_BYTES)
        except ValueError as exc:
            raise KnowledgeValidationError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 预览引擎失败转为用户可读提示
            logger.error("生成 Office 预览失败: %s", path, exc_info=True)
            raise KnowledgeStoreError("生成 Office 预览失败") from exc

    def _load_wiki(self) -> list[dict[str, Any]]:
        directory = self._wiki_dir()
        if not directory.exists():
            return []
        wiki: list[dict[str, Any]] = []
        for path in sorted(directory.glob("*.md")):
            parsed = _markdown_to_wiki(path.read_text(encoding="utf-8"))
            if parsed:
                if not parsed.get("group"):
                    match = re.search(r"\*\*Community:\*\*\s*\[([^\]]+)\]", parsed["content"])
                    parsed["group"] = match.group(1).strip() if match else ""
                wiki.append(parsed)
        return wiki

    def _generated_wiki_hashes(self) -> dict[str, str]:
        source_dir = self.root / "graphify-out" / "wiki"
        if not source_dir.exists():
            return {}
        return {
            _graphify_wiki_id(path.name): _hash_text(path.read_text(encoding="utf-8"))
            for path in source_dir.glob("*.md")
        }

    def _write_wiki(self, wiki: dict[str, Any]) -> None:
        directory = self._wiki_dir()
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{wiki['id']}.md").write_text(_wiki_to_markdown(wiki), encoding="utf-8")

    def _wiki_directories_path(self) -> Path:
        return self._wiki_dir() / ".directories.json"

    def _load_wiki_directories(self) -> list[str]:
        path = self._wiki_directories_path()
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return sorted({str(name).strip() for name in data if str(name).strip()}) if isinstance(data, list) else []

    def _save_wiki_directories(self, names: list[str]) -> None:
        path = self._wiki_directories_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(set(names)), ensure_ascii=False, indent=2), encoding="utf-8")

    def _flow_relations_path(self) -> Path:
        return self._wiki_dir() / "graph-relations.json"

    def _load_flow_relations(self) -> list[dict[str, Any]]:
        path = self._flow_relations_path()
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def save_flow_relations(self, edges: list[dict[str, Any]]) -> None:
        path = self._flow_relations_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(edges, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(path)

    def _state_unlocked(self) -> dict[str, Any]:
        raw = self._load_raw()
        wiki = self._load_wiki()
        generated_hashes = self._generated_wiki_hashes()
        for item in wiki:
            generated_hash = generated_hashes.get(item["id"])
            baseline = item.get("generated_hash") or _hash_text(item.get("content") or "")
            item["has_pending_update"] = generated_hash is not None and generated_hash != baseline
        graph = build_knowledge_graph(raw, wiki, self._load_flow_relations())
        wiki_ids = {item["id"] for item in wiki}
        views = [
            view
            for view in load_views(self.root)
            if view.get("owner_type") == "wiki" and view.get("owner_id") in wiki_ids
        ]
        reviewed = sum(1 for item in wiki if item.get("status") == "reviewed")
        return {
            "raw": raw,
            "raw_directories": self._load_raw_directories(),
            "wiki": wiki,
            "wiki_directories": self._load_wiki_directories(),
            "graph": graph,
            "views": views,
            "stats": {
                "raw_count": len(raw),
                "wiki_count": len(wiki),
                "reviewed_count": reviewed,
                "draft_count": len(wiki) - reviewed,
                "node_count": len(graph["nodes"]),
                "edge_count": len(graph["edges"]),
                "uncited_count": sum(1 for item in wiki if not item.get("source_ids")),
                "isolated_count": sum(1 for node in graph["nodes"] if node["degree"] == 0),
                "pending_update_count": sum(1 for item in wiki if item.get("has_pending_update")),
                "view_count": len(views),
            },
        }

    def graphify_concept_graph(self) -> dict[str, Any]:
        graph_path = self.root / "graphify-out" / "graph.json"
        if not graph_path.is_file():
            return _empty_concept_graph()
        try:
            data = json.loads(graph_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return _empty_concept_graph()
        return _concept_graph_payload(data)

    def get_state(self) -> dict[str, Any]:
        with self._lock():
            return self._state_unlocked()

    def create_raw_from_file(
        self, *, filename: str, mime_type: str, content: bytes, relative_path: str = "", created_by: str = ""
    ) -> dict[str, Any]:
        safe_name = Path(filename).name.strip()
        if not safe_name:
            raise ValueError("文件名不能为空")
        raw_id = f"raw-{os.urandom(6).hex()}"
        suffix = Path(safe_name).suffix.lower().lstrip(".")
        if f".{suffix}" not in RAW_UPLOAD_EXTENSIONS:
            raise KnowledgeValidationError(
                f"暂不支持该文件类型：{suffix or '无扩展名'}（仅支持文档、文本/代码、图片、PDF 和 Office）"
            )
        created_at = _now()
        record = {
            "id": raw_id,
            "title": safe_name,
            "source_type": suffix or "file",
            "source_url": "",
            "content": "",
            "filename": safe_name,
            "source_path": _safe_relative_path(relative_path) or safe_name,
            "file_size": len(content),
            "mime_type": mime_type or "application/octet-stream",
            "content_hash": hashlib.sha256(content).hexdigest(),
            "created_by": created_by.strip(),
            "created_at": created_at,
            "updated_at": created_at,
        }
        file_path = self.root / "raw" / "files" / raw_id / safe_name
        with self._lock():
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(content)
            items = self._load_raw()
            items.append(record)
            self._save_raw(items)
        return record

    def save_raw_extraction(self, raw_id: str, payload: dict[str, Any]) -> None:
        """保存按类型 adapter 产出的结构化 sidecar，供后续视图/检索复用。"""
        target = self.root / "raw" / "extracted" / f"{raw_id}.json"
        with self._lock():
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_suffix(".tmp")
            temp.write_text(
                json.dumps({"raw_id": raw_id, "created_at": _now(), **payload}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temp.replace(target)

    def rename_raw(self, raw_id: str, name: str) -> dict[str, Any]:
        new_name = _clean_managed_name(name, "文件名")
        with self._lock():
            items = self._load_raw()
            record = next((item for item in items if item.get("id") == raw_id), None)
            if record is None:
                raise KnowledgeNotFoundError("原始资料不存在")
            source_path = str(record.get("source_path") or "")
            if source_path:
                parent = source_path.rsplit("/", 1)[0] if "/" in source_path else ""
                record["source_path"] = f"{parent}/{new_name}" if parent else new_name
            record["title"] = new_name
            record["updated_at"] = _now()
            self._save_raw(items)
            return record

    def delete_raw(self, raw_id: str) -> None:
        with self._lock():
            items = self._load_raw()
            remaining = [item for item in items if item.get("id") != raw_id]
            if len(remaining) == len(items):
                raise KnowledgeNotFoundError("原始资料不存在")
            self._save_raw(remaining)
            shutil.rmtree(self.root / "raw" / "files" / raw_id, ignore_errors=True)
            (self.root / "raw" / "extracted" / f"{raw_id}.json").unlink(missing_ok=True)

    def create_raw_directory(self, name: str) -> dict[str, Any]:
        directory_name = _normalize_managed_directory(name)
        with self._lock():
            items = self._load_raw()
            directories = self._raw_directory_paths_unlocked(items)
            file_paths = {
                _safe_relative_path(str(item.get("source_path") or item.get("filename") or "")) for item in items
            }
            if directory_name in directories or directory_name in file_paths:
                raise KnowledgeValidationError("同名原始资料目录已存在")
            parent = directory_name.rsplit("/", 1)[0] if "/" in directory_name else ""
            if parent and parent not in directories:
                raise KnowledgeValidationError("上级原始资料目录不存在")
            self._save_raw_directories([*self._load_raw_directories(), directory_name])
        return {"path": directory_name}

    def move_raw(self, raw_id: str, parent: str = "") -> dict[str, Any]:
        target_parent = _normalize_managed_directory(parent) if parent.strip() else ""
        with self._lock():
            items = self._load_raw()
            record = next((item for item in items if item.get("id") == raw_id), None)
            if record is None:
                raise KnowledgeNotFoundError("原始资料不存在")
            directories = self._raw_directory_paths_unlocked(items)
            if target_parent and target_parent not in directories:
                raise KnowledgeValidationError("目标原始资料目录不存在")
            filename = Path(str(record.get("filename") or record.get("source_path") or "")).name
            if not filename:
                raise KnowledgeValidationError("该资料没有可用文件名")
            new_path = f"{target_parent}/{filename}" if target_parent else filename
            if new_path == str(record.get("source_path") or ""):
                return record
            other_paths = {
                _safe_relative_path(str(item.get("source_path") or item.get("filename") or ""))
                for item in items
                if item.get("id") != raw_id
            }
            if new_path in other_paths or new_path in directories:
                raise KnowledgeValidationError("目标位置已有同名原始资料")
            record["source_path"] = new_path
            record["updated_at"] = _now()
            self._save_raw(items)
            return record

    def move_raw_directory(self, path: str, parent: str = "") -> dict[str, Any]:
        old_path = _normalize_managed_directory(path)
        target_parent = _normalize_managed_directory(parent) if parent.strip() else ""
        leaf = old_path.rsplit("/", 1)[-1]
        new_path = f"{target_parent}/{leaf}" if target_parent else leaf
        with self._lock():
            items = self._load_raw()
            directories = self._raw_directory_paths_unlocked(items)
            old_prefix = f"{old_path}/"
            if old_path not in directories:
                raise KnowledgeNotFoundError("原始资料目录不存在")
            if new_path == old_path:
                return {"path": old_path, "moved": 0}
            if target_parent and target_parent not in directories:
                raise KnowledgeValidationError("目标原始资料目录不存在")
            if target_parent == old_path or target_parent.startswith(old_prefix):
                raise KnowledgeValidationError("不能把原始资料目录移动到自身或自身子目录")
            old_paths = {item for item in directories if item == old_path or item.startswith(old_prefix)}
            old_paths.update(
                _safe_relative_path(str(item.get("source_path") or item.get("filename") or ""))
                for item in items
                if str(item.get("source_path") or item.get("filename") or "").startswith(old_prefix)
            )
            new_paths = {f"{new_path}{item[len(old_path) :]}" for item in old_paths}
            existing = directories | {
                _safe_relative_path(str(item.get("source_path") or item.get("filename") or "")) for item in items
            }
            if (new_paths - old_paths) & existing:
                raise KnowledgeValidationError("目标位置已有同名原始资料")
            for item in items:
                source_path = str(item.get("source_path") or "")
                if source_path.startswith(old_prefix):
                    item["source_path"] = f"{new_path}{source_path[len(old_path) :]}"
                    item["updated_at"] = _now()
            new_directories = {
                f"{new_path}{item[len(old_path) :]}" if item == old_path or item.startswith(old_prefix) else item
                for item in directories
            }
            self._save_raw(items)
            self._save_raw_directories(sorted(new_directories))
            return {
                "path": new_path,
                "moved": sum(1 for item in items if str(item.get("source_path") or "").startswith(f"{new_path}/")),
            }

    def rename_raw_directory(self, path: str, name: str) -> dict[str, Any]:
        old_path = _normalize_managed_directory(path)
        new_name = _clean_managed_name(name, "目录名")
        parent = old_path.rsplit("/", 1)[0] if "/" in old_path else ""
        new_path = f"{parent}/{new_name}" if parent else new_name
        if new_path == old_path:
            return {"path": new_path, "renamed": 0}
        with self._lock():
            old_prefix = f"{old_path}/"
            items = self._load_raw()
            directories = self._raw_directory_paths_unlocked(items)
            matched = [item for item in items if str(item.get("source_path") or "").startswith(old_prefix)]
            matched_dirs = [item for item in directories if item == old_path or item.startswith(old_prefix)]
            if not matched and not matched_dirs:
                raise KnowledgeNotFoundError("原始资料目录不存在")
            existing = directories | {
                _safe_relative_path(str(item.get("source_path") or item.get("filename") or "")) for item in items
            }
            old_paths = {item for item in existing if item == old_path or item.startswith(old_prefix)}
            new_paths = {f"{new_path}{item[len(old_path) :]}" for item in old_paths}
            if (new_paths - old_paths) & existing:
                raise KnowledgeValidationError("同名目录已存在")
            for item in matched:
                item["source_path"] = new_path + "/" + str(item["source_path"])[len(old_prefix) :]
                item["updated_at"] = _now()
            new_directories = {
                f"{new_path}{item[len(old_path) :]}" if item == old_path or item.startswith(old_prefix) else item
                for item in directories
            }
            self._save_raw(items)
            self._save_raw_directories(sorted(new_directories))
            return {"path": new_path, "renamed": len(matched)}

    def delete_raw_directory(self, path: str) -> dict[str, Any]:
        with self._lock():
            old_path = _normalize_managed_directory(path)
            prefix = f"{old_path}/"
            items = self._load_raw()
            directories = self._raw_directory_paths_unlocked(items)
            matched = [item for item in items if str(item.get("source_path") or "").startswith(prefix)]
            matched_dirs = [item for item in directories if item == old_path or item.startswith(prefix)]
            if not matched and not matched_dirs:
                raise KnowledgeNotFoundError("原始资料目录不存在")
            remaining = [item for item in items if not str(item.get("source_path") or "").startswith(prefix)]
            self._save_raw(remaining)
            for item in matched:
                shutil.rmtree(self.root / "raw" / "files" / str(item["id"]), ignore_errors=True)
                (self.root / "raw" / "extracted" / f"{item['id']}.json").unlink(missing_ok=True)
            remaining_directories = {item for item in directories if item != old_path and not item.startswith(prefix)}
            self._save_raw_directories(sorted(remaining_directories))
            return {"path": old_path, "deleted": len(matched)}

    def create_wiki_directory(self, name: str) -> dict[str, Any]:
        directory_name = _normalize_managed_directory(name)
        if any(part in ("未分组", "其他词条") for part in directory_name.split("/")):
            raise KnowledgeValidationError("该目录名称为系统保留名称")
        parent = directory_name.rsplit("/", 1)[0] if "/" in directory_name else ""
        with self._lock():
            groups = {str(item.get("group") or "") for item in self._load_wiki() if str(item.get("group") or "")}
            groups.update(self._load_wiki_directories())
            if directory_name in groups:
                raise KnowledgeValidationError("同名 Wiki 目录已存在")
            if parent and parent not in groups:
                raise KnowledgeValidationError("上级 Wiki 目录不存在")
            self._save_wiki_directories([*self._load_wiki_directories(), directory_name])
        return {"name": directory_name}

    def create_wiki(
        self,
        *,
        title: str,
        content: str,
        source_ids: list[str],
        status: str,
        group: str = "",
        created_by: str = "",
        view_type: str = "knowledge",
    ) -> dict[str, Any]:
        group_name = group.strip()
        view_type = _normalize_wiki_view_type(view_type)
        record = {
            "id": f"wiki-{os.urandom(6).hex()}",
            "title": title.strip(),
            "content": content,
            "source_ids": sorted(set(source_ids)),
            "status": status if status in WIKI_STATUSES else "draft",
            "created_at": _now(),
            "updated_at": _now(),
            "origin": "manual",
            "manually_edited": True,
            "created_by": created_by.strip(),
        }
        if group_name:
            record["group"] = group_name
        if view_type:
            record["view_type"] = view_type
        with self._lock():
            self._write_wiki(record)
            if group_name:
                names = self._load_wiki_directories()
                if group_name not in names:
                    self._save_wiki_directories([*names, group_name])
        return record

    def create_llm_wiki(
        self,
        *,
        title: str,
        content: str,
        summary: str,
        source_ids: list[str],
        group: str,
        wiki_type: str,
        created_by: str = "",
    ) -> dict[str, Any]:
        now = _now()
        group_name = group.strip()
        record = {
            "id": f"wiki-{os.urandom(6).hex()}",
            "title": title.strip(),
            "content": content,
            "summary": summary.strip(),
            "wiki_type": wiki_type,
            "source_ids": sorted(set(source_ids)),
            "status": "draft",
            "group": group_name,
            "created_at": now,
            "updated_at": now,
            "origin": "llm_wiki",
            "manually_edited": False,
            "created_by": created_by.strip(),
        }
        with self._lock():
            self._write_wiki(record)
            if group_name:
                names = self._load_wiki_directories()
                if group_name not in names:
                    self._save_wiki_directories([*names, group_name])
        return record

    def update_llm_wiki_index(self) -> None:
        """重建仅供编译器读取的 Wiki 目录；不带 frontmatter，不是 Wiki 词条。"""
        with self._lock():
            wiki = self._load_wiki()
        llm_pages = sorted(
            (item for item in wiki if item.get("origin") == "llm_wiki"),
            key=lambda item: (str(item.get("group") or ""), str(item.get("title") or "")),
        )
        lines = ["# LLM Wiki Index", "", "> 本页是编译器生成的目录，不是知识词条。", ""]
        current_group = None
        for item in llm_pages:
            group = str(item.get("group") or "未分组")
            if group != current_group:
                lines.extend(["", f"## {group}", ""])
                current_group = group
            summary = str(item.get("summary") or "").replace("\n", " ").strip()
            lines.append(f"- **{item['title']}** — {summary}")
        self._wiki_dir().mkdir(parents=True, exist_ok=True)
        (self._wiki_dir() / "index.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def append_llm_wiki_log(self, raw: dict[str, Any], created: list[dict[str, Any]], created_by: str = "") -> None:
        """追加 LLM Wiki 编译日志；log.md 无 frontmatter，不进入 Wiki 列表。"""
        now = _now().replace("T", " ")[:19]
        title = str(raw.get("title") or raw.get("id") or "")
        lines = ["", f"## [{now}] compile | {title}", "", f"- 操作者：{created_by or '未知'}"]
        lines.extend(f"- 新建：{item['title']}" for item in created)
        path = self._wiki_dir() / "log.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")

    def update_wiki(
        self,
        wiki_id: str,
        *,
        title: str | None,
        content: str | None,
        source_ids: list[str] | None,
        status: str | None,
        view_type: str | None = None,
    ) -> dict[str, Any]:
        with self._lock():
            wiki = {item["id"]: item for item in self._load_wiki()}
            record = wiki.get(wiki_id)
            if record is None:
                raise KnowledgeNotFoundError("Wiki 页面不存在")
            previous_content = str(record.get("content") or "")
            previous_title = str(record.get("title") or "")
            previous_sources = sorted(set(record.get("source_ids") or []))
            previous_view_type = str(record.get("view_type") or "")
            if title is not None:
                record["title"] = title.strip()
            if content is not None:
                record["content"] = content
            if source_ids is not None:
                record["source_ids"] = sorted(set(source_ids))
            if status is not None:
                record["status"] = status
            if view_type is not None:
                normalized_view_type = _normalize_wiki_view_type(view_type)
                if normalized_view_type:
                    record["view_type"] = normalized_view_type
                else:
                    record.pop("view_type", None)
            content_changed = content is not None and content != previous_content
            metadata_changed = bool(
                (title is not None and record["title"] != previous_title)
                or (source_ids is not None and sorted(set(record["source_ids"])) != previous_sources)
                or (view_type is not None and str(record.get("view_type") or "") != previous_view_type)
            )
            if record.get("origin") in ("graphify", "llm_wiki") and (content_changed or metadata_changed):
                if content_changed and not record.get("generated_hash"):
                    record["generated_hash"] = _hash_text(previous_content)
                record["manually_edited"] = True
            record["updated_at"] = _now()
            self._write_wiki(record)
            return record

    def _run_graphify(self, args: list[str]) -> None:
        cli = os.environ.get("GRAPHIFY_CLI") or shutil.which("graphify")
        if not cli or not Path(cli).exists():
            raise KnowledgeStoreError("未配置可用的 Graphify CLI")
        env = os.environ.copy()
        if os.environ.get("GRAPHIFY_BASE_URL"):
            env["OPENAI_BASE_URL"] = os.environ["GRAPHIFY_BASE_URL"]
        if os.environ.get("GRAPHIFY_API_KEY"):
            env["OPENAI_API_KEY"] = os.environ["GRAPHIFY_API_KEY"]
        env.setdefault("OPENAI_MODEL", os.environ.get("GRAPHIFY_MODEL", ""))
        env["PYTHONUNBUFFERED"] = "1"
        process = subprocess.Popen(
            [cli, *args],
            cwd=str(self.root),
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=1,
        )

        def stream_output() -> None:
            if process.stdout is None:
                return
            try:
                for raw_line in process.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    logger.info("Graphify[%s] %s", self.root.name, line)
                    self._append_generation_log(line)
            except OSError as exc:
                logger.warning("读取 Graphify 输出失败: %s", exc)

        reader = threading.Thread(target=stream_output, name=f"graphify-log-{self.root.name}", daemon=True)
        reader.start()
        try:
            returncode = process.wait(timeout=900)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait()
            raise KnowledgeStoreError("Graphify 执行超时（900 秒）") from exc
        finally:
            reader.join(timeout=2)
        if returncode != 0:
            detail = self._generation_log_tail(40)[-1200:]
            raise KnowledgeStoreError(f"Graphify 执行失败: {detail}")

    def _graphify_input_dir(self, temp_root: Path) -> Path:
        """Graphify 不识别旧版 .doc，先用 LibreOffice 转成 UTF-8 文本再抽取。"""
        raw_dir = self.root / "raw" / "files"
        converted: list[Path] = []
        for source in raw_dir.rglob("*"):
            if not source.is_file():
                continue
            rel = source.relative_to(raw_dir)
            if source.suffix.lower() == ".doc":
                converter = shutil.which("soffice") or shutil.which("libreoffice")
                if not converter:
                    raise KnowledgeStoreError("无法转换 .doc：未找到 LibreOffice / soffice")
                out_dir = temp_root / rel.parent / ".converted"
                out_dir.mkdir(parents=True, exist_ok=True)
                proc = subprocess.run(
                    [
                        converter,
                        "--headless",
                        "--convert-to",
                        "txt:Text (encoded):UTF8",
                        "--outdir",
                        str(out_dir),
                        str(source),
                    ],
                    text=True,
                    capture_output=True,
                    timeout=180,
                )
                output = out_dir / f"{source.stem}.txt"
                if proc.returncode != 0 or not output.exists():
                    raise KnowledgeStoreError(f".doc 转文本失败: {source.name}")
                target = temp_root / rel.with_suffix(".txt")
                target.parent.mkdir(parents=True, exist_ok=True)
                output.replace(target)
                converted.append(target)
                continue
            target = temp_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        if not converted and not any(temp_root.rglob("*")):
            raise KnowledgeStoreError("还没有上传 raw 资料，无法生成 Wiki")
        return temp_root

    def _acquire_generation_lock(self):
        lock_path = self.root / ".generate.lock"
        handle = open(lock_path, "a+", encoding="utf-8")  # noqa: SIM115 - 锁句柄必须持有到整个生成流程结束
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise KnowledgeBusyError("该知识库正在生成 Wiki，请等待当前任务完成，不要重复点击") from exc
        return handle

    def _generation_progress_path(self) -> Path:
        return self.root / ".generation-progress.json"

    def _generation_log_path(self) -> Path:
        return self.root / ".generation-log.txt"

    def _reset_generation_log(self) -> None:
        self._generation_log_path().write_text("", encoding="utf-8")

    def _append_generation_log(self, line: str) -> None:
        text = line.replace("\r", "").strip()
        if not text:
            return
        with self._generation_log_path().open("a", encoding="utf-8") as handle:
            handle.write(text[:2000] + "\n")

    def _generation_log_tail(self, max_lines: int = 120) -> str:
        try:
            lines = self._generation_log_path().read_text(encoding="utf-8").splitlines()
        except OSError:
            return ""
        return "\n".join(lines[-max_lines:])

    def generation_progress(self) -> dict[str, Any]:
        path = self._generation_progress_path()
        logs = self._generation_log_tail()
        if not path.exists():
            return {"status": "idle", "stage": "", "logs": logs}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"status": "idle", "stage": "", "logs": logs}
        if not isinstance(data, dict):
            return {"status": "idle", "stage": "", "logs": logs}
        return {
            "status": str(data.get("status") or "idle"),
            "stage": str(data.get("stage") or ""),
            "updated_at": str(data.get("updated_at") or ""),
            "logs": logs,
        }

    def _write_generation_progress(self, status: str, stage: str) -> None:
        path = self._generation_progress_path()
        temp_path = path.with_suffix(".tmp")
        temp_path.write_text(
            json.dumps({"status": status, "stage": stage, "updated_at": _now()}, ensure_ascii=False),
            encoding="utf-8",
        )
        temp_path.replace(path)
        self._append_generation_log(f"[知识管理] {stage}")
        logger.info("知识库 %s 生成阶段: %s", self.root.name, stage)

    def generate_wiki(self, created_by: str = "") -> dict[str, Any]:
        """同一知识库同一时间只允许一个 Graphify 生成任务。"""
        handle = self._acquire_generation_lock()
        self._reset_generation_log()
        self._write_generation_progress("running", "正在准备输入")
        try:
            return self._generate_wiki_unlocked(created_by=created_by)
        except Exception:
            self._write_generation_progress("failed", "生成失败")
            logger.exception("知识库 %s 生成 Wiki 失败", self.root.name)
            raise
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()

    async def compile_wiki_from_raw(self, raw_id: str, created_by: str = "") -> dict[str, Any]:
        """LLM Wiki：一份 raw 编译成一篇主文档草案。"""
        handle = self._acquire_generation_lock()
        try:
            return await compile_raw_to_pages(self, raw_id, created_by=created_by)
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()

    async def extract_wiki_directory(self, group: str, instruction: str, created_by: str = "") -> dict[str, Any]:
        """按场景目录 + 提示词，从当前库 raw 资料抽取 Wiki 草稿。"""
        handle = self._acquire_generation_lock()
        try:
            return await extract_scenario_wiki(self, group, instruction, created_by=created_by)
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()

    async def extract_flow_relations(self) -> dict[str, Any]:
        """从当前 Wiki 抽取 next/condition/approval 流程关系并保存。"""
        handle = self._acquire_generation_lock()
        try:
            return await extract_wiki_flow_relations(self)
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()

    async def generate_view(
        self, wiki_id: str, instruction: str, kind: str | None = None, created_by: str = ""
    ) -> dict[str, Any]:
        """根据用户对话要求，为指定 Wiki 生成一份独立视图数据。"""
        wiki = next((item for item in self._load_wiki() if item["id"] == wiki_id), None)
        if wiki is None:
            raise KnowledgeNotFoundError("Wiki 页面不存在")
        handle = self._acquire_generation_lock()
        try:
            try:
                record = await generate_view_from_llm(
                    wiki, instruction=instruction, created_by=created_by, requested_kind=kind
                )
            except KnowledgeViewError as exc:
                raise KnowledgeValidationError(str(exc)) from exc
            save_view_record(self.root, record)
            return record
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()

    async def render_view_archify_html(self, wiki_id: str, view_id: str) -> dict[str, Any]:
        """把已保存的 ER / architecture / workflow 视图转成 Archify 独立 HTML（只读派生）。"""
        view = get_wiki_view(self.root, wiki_id, view_id)
        if view is None:
            raise KnowledgeNotFoundError("视图不存在")
        kind = view.get("kind")
        if kind != "er" and kind not in ARCHIFY_NATIVE_FIELDS:
            raise KnowledgeValidationError("该视图不支持 Archify 渲染")
        try:
            html = await render_archify_view(view)
        except ArchifyErdError as exc:
            raise KnowledgeValidationError(str(exc)) from exc
        return {"view_id": view_id, "html": html}

    def _generated_wiki_entries(self) -> list[dict[str, Any]]:
        source_dir = self.root / "graphify-out" / "wiki"
        if not source_dir.exists():
            return []
        raw = self._load_raw()
        entries: list[dict[str, Any]] = []
        for path in sorted(source_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), path.stem)
            community = re.search(r"\*\*Community:\*\*\s*\[([^\]]+)\]", text)
            group = (
                community.group(1).strip() if community else (title if re.fullmatch(r"Community \d+", title) else "")
            )
            entries.append(
                {
                    "id": _graphify_wiki_id(path.name),
                    "title": title,
                    "group": group,
                    "content": text,
                    "source_ids": sorted(
                        item["id"] for item in raw if item.get("filename") and item["filename"] in text
                    ),
                    "generated_hash": _hash_text(text),
                    "generated_file": path.name,
                }
            )
        return entries

    def _merge_generated_wikis(self, created_by: str = "") -> dict[str, int]:
        entries = self._generated_wiki_entries()
        counts = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0}
        with self._lock():
            existing_by_id = {item["id"]: item for item in self._load_wiki()}
            for entry in entries:
                existing = existing_by_id.get(entry["id"])
                now = _now()
                if existing is None:
                    self._write_wiki(
                        {
                            "id": entry["id"],
                            "title": entry["title"],
                            "group": entry["group"],
                            "content": entry["content"],
                            "source_ids": entry["source_ids"],
                            "status": "draft",
                            "created_at": now,
                            "updated_at": now,
                            "origin": "graphify",
                            "manually_edited": False,
                            "generated_hash": entry["generated_hash"],
                            "generated_file": entry["generated_file"],
                            "created_by": created_by.strip(),
                        }
                    )
                    counts["created"] += 1
                    continue
                protected = (
                    existing.get("status") == "reviewed"
                    or existing.get("manually_edited")
                    or existing.get("origin") == "manual"
                )
                if protected:
                    counts["skipped"] += 1
                    continue
                baseline = existing.get("generated_hash") or _hash_text(existing.get("content") or "")
                if baseline == entry["generated_hash"]:
                    counts["unchanged"] += 1
                    continue
                record = {
                    **existing,
                    "title": entry["title"],
                    "group": entry["group"],
                    "content": entry["content"],
                    "source_ids": entry["source_ids"],
                    "status": "draft",
                    "origin": "graphify",
                    "manually_edited": False,
                    "generated_hash": entry["generated_hash"],
                    "generated_file": entry["generated_file"],
                    "created_by": existing.get("created_by") or created_by.strip(),
                    "updated_at": now,
                }
                self._write_wiki(record)
                counts["updated"] += 1
        return counts

    def _backfill_generated_provenance(self, previous_entries: dict[str, dict[str, Any]]) -> None:
        """旧版本生成的 Wiki 首次升级时，用上一轮 Graphify 输出补建生成基线。"""
        with self._lock():
            changed = False
            for wiki in self._load_wiki():
                previous = previous_entries.get(wiki["id"])
                if wiki.get("origin") != "graphify" or wiki.get("generated_hash") or previous is None:
                    continue
                wiki["generated_hash"] = previous["generated_hash"]
                wiki["generated_file"] = previous["generated_file"]
                if wiki.get("content") != previous["content"]:
                    wiki["manually_edited"] = True
                self._write_wiki(wiki)
                changed = True
            if not changed:
                return

    def apply_generated_update(self, wiki_id: str) -> dict[str, Any]:
        """用户明确选择后，才用最新 Graphify 版本覆盖人工修改过的正文。"""
        entry = next((item for item in self._generated_wiki_entries() if item["id"] == wiki_id), None)
        if entry is None:
            raise KnowledgeNotFoundError("没有该 Wiki 的生成版本")
        with self._lock():
            wiki_by_id = {item["id"]: item for item in self._load_wiki()}
            record = wiki_by_id.get(wiki_id)
            if record is None:
                raise KnowledgeNotFoundError("Wiki 页面不存在")
            record.update(
                {
                    "title": entry["title"],
                    "group": entry["group"],
                    "content": entry["content"],
                    "source_ids": entry["source_ids"],
                    "status": "draft",
                    "origin": "graphify",
                    "manually_edited": False,
                    "generated_hash": entry["generated_hash"],
                    "generated_file": entry["generated_file"],
                    "updated_at": _now(),
                }
            )
            self._write_wiki(record)
            return record

    def _generate_wiki_unlocked(self, created_by: str = "") -> dict[str, Any]:
        """从项目 raw 文件实际调用 Graphify，导出 Markdown Wiki 到 knowledge/wiki。"""
        raw_dir = self.root / "raw" / "files"
        if not raw_dir.exists() or not any(path.is_file() for path in raw_dir.rglob("*")):
            raise KnowledgeStoreError("还没有上传 raw 资料，无法生成 Wiki")
        previous_entries = {item["id"]: item for item in self._generated_wiki_entries()}
        self._backfill_generated_provenance(previous_entries)
        backend = os.environ.get("GRAPHIFY_BACKEND", "openai")
        model = os.environ.get("GRAPHIFY_MODEL", "")
        input_dir = self.root / ".graphify-input"
        if input_dir.exists():
            shutil.rmtree(input_dir)
        input_dir.mkdir(parents=True, exist_ok=True)
        self._graphify_input_dir(input_dir)
        self._write_generation_progress("running", "Graphify 正在抽取知识")
        extract_args = ["extract", str(input_dir), "--out", str(self.root), "--backend", backend]
        if model:
            extract_args.extend(["--model", model])
        self._run_graphify(extract_args)
        self._write_generation_progress("running", "正在生成 Wiki 页面")
        graph_path = self.root / "graphify-out" / "graph.json"
        self._run_graphify(["export", "wiki", "--graph", str(graph_path)])
        self._write_generation_progress("running", "正在合并 Wiki")
        counts = self._merge_generated_wikis(created_by=created_by)
        report = {"generation_id": uuid.uuid4().hex[:12], "finished_at": _now(), **counts}
        (self.root / ".generation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        state = self.get_state()
        self._write_generation_progress("completed", "生成完成")
        return {**report, "generated": counts["created"] + counts["updated"], "state": state}

    def delete_wiki(self, wiki_id: str) -> None:
        with self._lock():
            items = self._load_wiki()
            if not any(item["id"] == wiki_id for item in items):
                raise KnowledgeNotFoundError("Wiki 页面不存在")
            (self._wiki_dir() / f"{wiki_id}.md").unlink(missing_ok=True)
            delete_views_for_wiki(self.root, wiki_id)

    def move_wiki(self, wiki_id: str, group: str) -> dict[str, Any]:
        target = group.strip().strip("/")
        with self._lock():
            items = self._load_wiki()
            record = next((item for item in items if item["id"] == wiki_id), None)
            if record is None:
                raise KnowledgeNotFoundError("Wiki 页面不存在")
            groups = {str(item.get("group") or "") for item in items if str(item.get("group") or "")}
            groups.update(self._load_wiki_directories())
            if target == "未分组":
                target = ""
            if target and target not in groups:
                raise KnowledgeValidationError("目标 Wiki 文件夹不存在")
            if str(record.get("group") or "") == target:
                return record
            record["group"] = target
            record["updated_at"] = _now()
            self._write_wiki(record)
            return record

    def move_wiki_group(self, path: str, parent: str = "") -> dict[str, Any]:
        old_name = path.strip().strip("/")
        target_parent = parent.strip().strip("/")
        leaf_name = old_name.rsplit("/", 1)[-1]
        new_name = f"{target_parent}/{leaf_name}" if target_parent else leaf_name
        with self._lock():
            items = self._load_wiki()
            directories = self._load_wiki_directories()
            prefix = f"{old_name}/"
            matched = [
                item
                for item in items
                if str(item.get("group") or "") == old_name or str(item.get("group") or "").startswith(prefix)
            ]
            matched_dirs = [item for item in directories if item == old_name or item.startswith(prefix)]
            if not matched and not matched_dirs:
                raise KnowledgeNotFoundError("Wiki 文件夹不存在")
            existing = {str(item.get("group") or "") for item in items if str(item.get("group") or "")} | set(
                directories
            )
            if new_name == old_name:
                return {"name": old_name, "updated": 0}
            if target_parent and target_parent not in existing:
                raise KnowledgeValidationError("目标 Wiki 文件夹不存在")
            if target_parent == old_name or target_parent.startswith(prefix):
                raise KnowledgeValidationError("不能把 Wiki 文件夹移动到自身或自身子目录")
            old_paths = {item for item in existing if item == old_name or item.startswith(prefix)}
            new_paths = {f"{new_name}{item[len(old_name) :]}" for item in old_paths}
            if new_paths - old_paths and (new_paths - old_paths) & existing:
                raise KnowledgeValidationError("目标位置已有同名 Wiki 文件夹")
            for item in matched:
                old_group = str(item.get("group") or "")
                item["group"] = f"{new_name}{old_group[len(old_name) :]}"
                item["updated_at"] = _now()
                self._write_wiki(item)
            rewritten = [
                f"{new_name}{item[len(old_name) :]}" if item == old_name or item.startswith(prefix) else item
                for item in directories
            ]
            if matched_dirs:
                self._save_wiki_directories(rewritten)
            return {"name": new_name, "updated": len(matched)}

    def rename_wiki_group(self, old_name: str, name: str) -> dict[str, Any]:
        old_name = old_name.strip().strip("/")
        leaf_name = _clean_managed_name(name, "主题名称")
        parent = old_name.rsplit("/", 1)[0] if "/" in old_name else ""
        new_name = f"{parent}/{leaf_name}" if parent else leaf_name
        with self._lock():
            items = self._load_wiki()
            directories = self._load_wiki_directories()
            old_prefix = f"{old_name}/"
            matched = [
                item
                for item in items
                if str(item.get("group") or "") == old_name or str(item.get("group") or "").startswith(old_prefix)
            ]
            matched_dirs = [item for item in directories if item == old_name or item.startswith(old_prefix)]
            if not matched and not matched_dirs:
                raise KnowledgeNotFoundError("Wiki 主题不存在")
            existing = {str(item.get("group") or "") for item in items if str(item.get("group") or "")} | set(
                directories
            )
            old_paths = {path for path in existing if path == old_name or path.startswith(old_prefix)}
            new_paths = {f"{new_name}{path[len(old_name) :]}" for path in old_paths}
            if new_name != old_name and (new_paths & existing) - old_paths:
                raise KnowledgeValidationError("同名 Wiki 目录已存在")
            for item in matched:
                old_group = str(item.get("group") or "")
                item["group"] = f"{new_name}{old_group[len(old_name) :]}"
                item["updated_at"] = _now()
                self._write_wiki(item)
            updated_dirs = [
                new_paths_suffix
                for new_paths_suffix in directories
                if not (new_paths_suffix == old_name or new_paths_suffix.startswith(old_prefix))
            ]
            updated_dirs.extend(f"{new_name}{path[len(old_name) :]}" for path in matched_dirs)
            if matched_dirs:
                self._save_wiki_directories(updated_dirs)
            return {"name": new_name, "updated": len(matched)}

    def delete_wiki_group(self, group_name: str) -> dict[str, Any]:
        group_name = group_name.strip().strip("/")
        prefix = f"{group_name}/"
        with self._lock():
            items = self._load_wiki()
            directories = self._load_wiki_directories()
            matched = [
                item
                for item in items
                if str(item.get("group") or "") == group_name or str(item.get("group") or "").startswith(prefix)
            ]
            matched_dirs = [item for item in directories if item == group_name or item.startswith(prefix)]
            if not matched and not matched_dirs:
                raise KnowledgeNotFoundError("Wiki 主题不存在")
            for item in matched:
                (self._wiki_dir() / f"{item['id']}.md").unlink(missing_ok=True)
                delete_views_for_wiki(self.root, item["id"])
            if matched_dirs:
                self._save_wiki_directories(
                    [item for item in directories if item != group_name and not item.startswith(prefix)]
                )
            return {"name": group_name, "deleted": len(matched)}

    def review_wiki(self, wiki_id: str) -> dict[str, Any]:
        return self.update_wiki(wiki_id, title=None, content=None, source_ids=None, status="reviewed")
