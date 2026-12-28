"""数据源组资产物化：语义模型 → 项目文件。

本轮只物化语义模型：与数据源组绑定的项目走语义查询，项目文件提供
`semantic/_semantic_catalog.yaml` 与各模型 Ossie YAML，供智能体只读检索。
本体（ontology）不按数据源组归属，后续按项目制接入，本模块不读取本体数据。
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import yaml

from utils.logger import get_logger
from utils.project_asset import (
    ProjectAssetBundle,
    ProjectAssetError,
    ProjectAssetPort,
    ProjectSourceCandidate,
    ProjectSourceSpec,
    parse_binding_values,
)

from ..datasource.manager import get_datasource_manager
from ..project_bindings import DATASOURCE_GROUP_BINDING
from ..semantic.run.chat_data_ossie_converter import ChatDataToOssieConverter
from ..semantic.run.semantic_config_service import SemanticConfigService, get_semantic_config_service

logger = get_logger(__name__)

SEMANTIC_DIR = "semantic"
SEMANTIC_CATALOG_FILE = "_semantic_catalog.yaml"
SEMANTIC_GROUP_DIR_MAX_CHARS = 40

_FILE_COMPONENT_RE = re.compile(r"[^\w.-]+")
_MODEL_NAME_MAX_CHARS = 40
_ID_SUFFIX_CHARS = 8


def _text(value: Any) -> str:
    return str(value or "").strip()


def _safe_component(value: Any, limit: int = 60) -> str:
    """把业务名折成安全文件名：保留中文与点号，其余折成下划线。"""
    cleaned = _FILE_COMPONENT_RE.sub("_", _text(value)).strip("._")
    return cleaned[:limit]


def _semantic_file_name(config: dict[str, Any]) -> str:
    """语义模型快照文件名：``{模型名}__{id后缀}.yaml``，与技能约定的命名一致。"""
    config_id = _text(config.get("id") or config.get("semantic_config_id"))
    name = _safe_component(config.get("name") or config.get("semantic_config_name"), _MODEL_NAME_MAX_CHARS)
    id_tail = _safe_component(config_id.rsplit("_", 1)[-1], _ID_SUFFIX_CHARS) if config_id else ""
    id_suffix = id_tail[-_ID_SUFFIX_CHARS:]
    if not name and not id_suffix:
        raise ProjectAssetError("语义模型缺少名称与 ID，无法生成快照文件名")
    if not id_suffix:
        return f"{name}.yaml"
    return f"{name}__{id_suffix}.yaml" if name else f"{id_suffix}.yaml"


def _dump(payload: Any) -> str:
    return yaml.safe_dump(payload, allow_unicode=True, sort_keys=False, default_flow_style=False)


async def _render_semantic_model(config: dict[str, Any], column_dicts: dict[Any, Any]) -> str:
    """单个语义模型转 Ossie YAML；转换是 CPU 密集的纯计算，放线程池。"""
    converter = ChatDataToOssieConverter()
    annotated = SemanticConfigService.annotate_export_column_dicts(config, column_dicts or {})
    return await asyncio.to_thread(
        converter.convert,
        annotated,
        source_type=_text(config.get("source_type")),
    )


async def render_semantic_assets(datasource_group_id: str, *, user_id: str = "") -> dict[str, str]:
    """把数据源组全部启用语义模型渲染成 ``semantic/`` 下的项目文件。"""
    group_id = _text(datasource_group_id)
    service = get_semantic_config_service()
    configs, column_dicts = await service.get_runtime_bundle_async(group_id, user_id)
    enabled = [config for config in configs if bool(config.get("enabled", True))]
    if not enabled:
        raise ProjectAssetError(f"数据源组没有启用的语义模型: {group_id}")
    files: dict[str, str] = {}
    catalog_models: list[dict[str, str]] = []
    for config in enabled:
        file_name = _semantic_file_name(config)
        relative_path = f"{SEMANTIC_DIR}/{file_name}"
        if relative_path in files:
            # 名称截断 + ID 后缀可能碰撞，静默覆盖会让一个模型从项目里消失
            raise ProjectAssetError(f"语义模型文件名重复，请检查模型名与 ID: {file_name}")
        files[relative_path] = await _render_semantic_model(config, column_dicts)
        catalog_models.append(
            {
                "file": file_name,
                "description": _text(config.get("description") or config.get("semantic_config_desc")),
                "business_notes": _text(config.get("business_notes")),
            }
        )
    # 不写生成时间：物化结果必须是语义模型的纯函数，否则每次渲染都会与磁盘不一致，
    # 刷新始终被判定为「内容不同」，差异确认就失去意义。
    files[f"{SEMANTIC_DIR}/{SEMANTIC_CATALOG_FILE}"] = _dump(
        {
            "datasource_group_id": group_id,
            "models": catalog_models,
        }
    )
    return files


def _unique_group_directory(label: str, group_id: str, used: set[str]) -> str:
    """一组一个子目录；同名或清洗后撞名时用组 ID 后缀区分，避免资产互相覆盖。"""
    base = _safe_component(label, SEMANTIC_GROUP_DIR_MAX_CHARS) or _safe_component(
        group_id, SEMANTIC_GROUP_DIR_MAX_CHARS
    )
    if not base:
        raise ProjectAssetError(f"数据源组缺少可用名称: {group_id}")
    directory = base
    if directory in used:
        suffix = _safe_component(group_id.rsplit("_", 1)[-1], _ID_SUFFIX_CHARS)
        directory = f"{base}__{suffix}" if suffix else f"{base}__{len(used) + 1}"
    if directory in used:
        raise ProjectAssetError(f"数据源组目录名重复: {directory}")
    used.add(directory)
    return directory


async def _group_name(datasource_group_id: str) -> str:
    """数据源组展示名；组不存在或没有名称时直接报错，不生成不可展示的资产。"""
    datasource = await get_datasource_manager().get_datasource_meta_async(datasource_group_id)
    group_name = _text((datasource or {}).get("group_name"))
    if not group_name:
        raise ProjectAssetError(f"数据源组不存在或缺少名称: {datasource_group_id}")
    return group_name


async def _render_group_assets(group_id: str, used: set[str], *, user_id: str) -> tuple[dict[str, str], dict[str, str]]:
    """渲染单个组并按 ``semantic/<组目录>/`` 前缀落盘；返回 (文件, 组目录信息)。"""
    group_name = await _group_name(group_id)
    directory = _unique_group_directory(group_name, group_id, used)
    group_files = await render_semantic_assets(group_id, user_id=user_id)
    prefix = f"{SEMANTIC_DIR}/{directory}/"
    files = {prefix + path[len(SEMANTIC_DIR) + 1 :]: content for path, content in group_files.items()}
    return files, {"datasource_group_id": group_id, "group_name": group_name, "directory": directory}


async def render_semantic_assets_for_groups(datasource_group_ids: list[str], *, user_id: str = "") -> dict[str, str]:
    """渲染项目绑定的全部数据源组：单组保持平铺，多组按组目录隔离。

    单组必须保持原有 ``semantic/`` 平铺结构：已物化项目的磁盘内容不变，刷新才不会被
    误判成「全部文件被人工修改」。
    """
    group_ids = list(dict.fromkeys(_text(group_id) for group_id in datasource_group_ids if _text(group_id)))
    if not group_ids:
        raise ProjectAssetError("项目未绑定数据源组")
    if len(group_ids) == 1:
        # 单组也要先确认组存在，否则「组被删除」会报成「没有启用的语义模型」
        await _group_name(group_ids[0])
        return await render_semantic_assets(group_ids[0], user_id=user_id)
    files: dict[str, str] = {}
    used: set[str] = set()
    groups: list[dict[str, str]] = []
    for group_id in group_ids:
        group_files, group_info = await _render_group_assets(group_id, used, user_id=user_id)
        files.update(group_files)
        groups.append(group_info)
    files[f"{SEMANTIC_DIR}/{SEMANTIC_CATALOG_FILE}"] = _dump({"datasource_groups": groups})
    return files


class ChatDataProjectAssets(ProjectAssetPort):
    """ChatData 实现：项目来源是数据源组，资产是语义模型文件。"""

    def source_specs(self) -> tuple[ProjectSourceSpec, ...]:
        """唯一来源：数据源组。同一个组可以被多个项目绑定（非独占），资产落 semantic/。"""
        return (
            ProjectSourceSpec(
                binding_key=DATASOURCE_GROUP_BINDING,
                asset_scope_dir=SEMANTIC_DIR,
                label="数据源组（语义查询）",
                exclusive=False,
            ),
        )

    async def list_source_candidates(self, binding_key: str) -> tuple[ProjectSourceCandidate, ...]:
        """数据源组候选；非本端口声明的绑定键返回空。"""
        if binding_key != DATASOURCE_GROUP_BINDING:
            return ()
        datasources = await get_datasource_manager().get_all_datasources_async(include_tables=False)
        return tuple(
            ProjectSourceCandidate(value=_text(item.get("id")), label=_text(item.get("group_name")))
            for item in datasources
            if _text(item.get("id"))
        )

    async def render_assets(
        self,
        binding_key: str,
        binding_value: str,
        *,
        user_id: str = "",
        operator_name: str = "",
    ) -> ProjectAssetBundle:
        if binding_key != DATASOURCE_GROUP_BINDING:
            raise ProjectAssetError(f"不支持的项目来源: {binding_key}")
        group_ids = parse_binding_values(binding_value)
        if not group_ids:
            raise ProjectAssetError("项目未绑定数据源组")
        files = await render_semantic_assets_for_groups(group_ids, user_id=user_id)
        # 组非独占、可被多个项目共用，目录名已不能由组名派生（第二个项目必然撞名），
        # 统一返回空目录名由内核回落成项目名。
        logger.info(
            "项目语义资产渲染完成: datasource_group_ids=%s files=%s operator=%s",
            group_ids,
            len(files),
            operator_name,
        )
        return ProjectAssetBundle(directory_name="", files=files)


__all__ = ["ChatDataProjectAssets", "render_semantic_assets", "render_semantic_assets_for_groups"]
