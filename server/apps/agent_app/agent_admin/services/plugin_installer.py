"""ChatData 插件 zip 安装与卸载。

安全边界：
- 大小上限：压缩包 50MB（与上传文件限制一致）、解压总量 200MB、成员数 5000（防 zip 炸弹）；
- 路径安全：成员名禁止绝对路径与 ``..``，逐条 resolve 后必须落在插件目录内（防 zip-slip）；
- 禁止加密成员；解压按块限流读取并累计真实字节二次校验（头声明 file_size 可伪造）；
- 禁止符号链接成员（防把管理域外内容带进插件目录）；
- manifest 必须存在且合法，``manifest.name`` 即插件目录名，目录名不一致拒绝安装；
- 插件声明的 ``mcp_servers`` 必须通过 ``mcp/admission.py`` 准入检查，否则拒绝安装。
- 解包在隐藏且唯一的临时目录完成，``rename`` 原子落盘：多节点/多 worker 同时安装
  同名插件不会互相覆盖；超时未被改动的残留临时目录会在下次安装时清理。

卸载直接删除插件目录。启停不落磁盘标记：由 ``services/plugin_service`` 经
``daos/plugin_dao`` 写 DB 表 ``chat_data_plugin``（唯一真值，见 ``loader`` 模块 docstring）。
"""

from __future__ import annotations

import io
import shutil
import time
import uuid
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from apps.agent_app.agent_core.contracts.project_capability import project_skill_names
from apps.agent_app.agent_core.contracts.skill_metadata import parse_metadata_text
from apps.agent_app.agent_core.mcp.admission import validate_mcp_server_config, validate_mcp_server_tools
from apps.agent_app.agent_core.mcp.config import (
    MCPServerConfigError,
    default_mcp_tool_timeout_ms,
    parse_mcp_server_config,
)
from apps.agent_app.agent_core.mcp.probe import (
    describe_mcp_probe_error,
)
from apps.agent_app.agent_core.mcp.probe import (
    probe_mcp_server_tools as _probe_mcp_server_tools,
)
from apps.agent_app.agent_core.plugins.manifest import (
    PLUGIN_MANIFEST_FILENAME,
    PluginManifest,
    PluginManifestError,
    parse_plugin_manifest,
)
from apps.agent_app.agent_core.skills.loader import load_metadata as load_builtin_skill_metadata
from utils.logger import get_logger
from utils.skill_paths import SKILL_MD_MAX_BYTES

from .plugin_loader import clear_metadata_cache, load_plugins_metadata, plugin_dir

logger = get_logger(__name__)

PLUGIN_ZIP_MAX_BYTES = 50 * 1024 * 1024
PLUGIN_ZIP_MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
PLUGIN_ZIP_MAX_MEMBERS = 5000
# 解压限流的读取块大小：真实字节预算按块扣减，超限即中止（误差不超过一个块）
_PLUGIN_ZIP_CHUNK_BYTES = 1024 * 1024
# 解包临时目录：以 "." 开头（扫描器忽略目录名以 "." 开头的条目）且带随机后缀，
# 多节点/多 worker 同时安装同名插件时互不覆盖。
_STAGING_PREFIX = ".installing-"
# 残留临时目录的清理阈值：只删超时未被改动的目录，避免误删其他节点正在解包的任务。
_STALE_STAGING_SECONDS = 3600


class PluginInstallError(ValueError):
    """插件安装失败（manifest 非法、包结构不安全、插件已存在等）。"""


class PluginNotFoundError(PluginInstallError):
    """插件不存在（卸载/启停目标缺失）。"""


def _is_ignored_zip_member(name: str) -> bool:
    """忽略 macOS 打包附带的文件系统元数据，不把它们当插件内容或顶层目录。"""
    normalized = str(name or "").replace("\\", "/")
    parts = [part for part in normalized.split("/") if part and part != "."]
    if not parts:
        return False
    folded = [part.casefold() for part in parts]
    if "__macosx" in folded:
        return True
    basename = folded[-1]
    return basename == ".ds_store" or basename.startswith("._")


def _find_zip_root(members: list[zipfile.ZipInfo]) -> str:
    """定位包内根目录：``plugin.json`` 在根则用根；否则唯一顶层目录才算。

    兼容 macOS 等把整个目录包成单层 ``<name>/`` 的打包习惯；Finder 自动附带的
    ``.DS_Store`` / ``__MACOSX`` / AppleDouble ``._*`` 元数据不参与顶层目录判断。
    """
    all_names = {
        member.filename.replace("\\", "/") for member in members if not _is_ignored_zip_member(member.filename)
    }
    top_names = {name.split("/", 1)[0] for name in all_names if name.strip()}
    if PLUGIN_MANIFEST_FILENAME in top_names:
        return ""
    if len(top_names) == 1 and f"{next(iter(top_names))}/{PLUGIN_MANIFEST_FILENAME}" in all_names:
        return next(iter(top_names)) + "/"
    raise PluginInstallError(f"zip 根目录下必须包含 {PLUGIN_MANIFEST_FILENAME}（或仅有一个包含它的顶层目录）")


def _new_staging_dir(target: Path) -> Path:
    """本次安装独占的临时目录：隐藏命名 + 随机后缀，跨节点不会撞名。"""
    return target.parent / f"{_STAGING_PREFIX}{target.name}-{uuid.uuid4().hex}"


def _cleanup_stale_staging(target: Path) -> None:
    """清理超过阈值仍未被改动的残留临时目录。

    兼容旧版本固定名 ``<name>.installing``；新版本 ``.installing-<name>-*`` 只在
    超时后删除，避免滚动发布期间误删其他节点正在解包的目录。
    """
    parent = target.parent
    candidates = [parent / f"{target.name}.installing", *parent.glob(f"{_STAGING_PREFIX}{target.name}-*")]
    cutoff = time.time() - _STALE_STAGING_SECONDS
    for entry in candidates:
        try:
            if not entry.is_dir() or entry.stat().st_mtime >= cutoff:
                continue
        except OSError:
            continue
        try:
            shutil.rmtree(entry)
            logger.warning("清理残留插件解包目录: %s", entry)
        except OSError as err:
            logger.warning("清理残留插件解包目录失败 %s: %s", entry, err)


def _validate_zip_members(archive: zipfile.ZipFile) -> None:
    """结构安全校验：成员数、解压总量、路径与符号链接。"""
    members = archive.infolist()
    if len(members) > PLUGIN_ZIP_MAX_MEMBERS:
        raise PluginInstallError(f"zip 成员数超过上限 {PLUGIN_ZIP_MAX_MEMBERS}")
    total_uncompressed = 0
    for member in members:
        if member.is_dir():
            continue
        total_uncompressed += int(member.file_size or 0)
        if total_uncompressed > PLUGIN_ZIP_MAX_UNCOMPRESSED_BYTES:
            raise PluginInstallError(f"zip 解压总量超过上限 {PLUGIN_ZIP_MAX_UNCOMPRESSED_BYTES // (1024 * 1024)}MB")
        # Unix 文件类型位：S_IFLNK 表示符号链接成员。
        if ((member.external_attr >> 16) & 0o170000) == 0o120000:
            raise PluginInstallError(f"zip 内不允许符号链接成员: {member.filename}")
        if member.flag_bits & 0x1:
            raise PluginInstallError(f"zip 内不允许加密成员: {member.filename}")
        name = member.filename.replace("\\", "/")
        if name.startswith("/") or ".." in Path(name).parts:
            raise PluginInstallError(f"zip 成员路径非法: {member.filename}")


def _copy_member_limited(
    archive: zipfile.ZipFile, member: zipfile.ZipInfo, destination: Path, total_actual: int
) -> int:
    """单成员按块限流拷贝，返回累计后的实际解压字节总量。

    ``_validate_zip_members`` 的声明值预检之后，这是对"头声明 ``file_size`` 可伪造"
    的第二道闸（压缩炸弹的变形绕过）：按实际读到的字节二次拦截，超限即抛错。
    """
    with archive.open(member) as source, destination.open("wb") as target:
        while chunk := source.read(_PLUGIN_ZIP_CHUNK_BYTES):
            total_actual += len(chunk)
            if total_actual > PLUGIN_ZIP_MAX_UNCOMPRESSED_BYTES:
                raise PluginInstallError(
                    "zip 实际解压总量超过上限 "
                    f"{PLUGIN_ZIP_MAX_UNCOMPRESSED_BYTES // (1024 * 1024)}MB"
                    f"（成员 {member.filename} 声明 {member.file_size} 字节与实际不符，疑似伪造大小的压缩炸弹）"
                )
            target.write(chunk)
    return total_actual


def _safe_extract(archive: zipfile.ZipFile, members: list[zipfile.ZipInfo], target_root: Path, zip_root: str) -> None:
    """把包内 ``zip_root`` 下的成员解压到 ``target_root``，逐条防越界。

    解压按块限流读取并累计真实字节（见 ``_copy_member_limited``）。
    """
    target_root_resolved = target_root.resolve()
    total_actual = 0
    for member in members:
        name = member.filename.replace("\\", "/")
        if zip_root and not name.startswith(zip_root):
            continue
        relative = name[len(zip_root) :] if zip_root else name
        if not relative or relative.endswith("/"):
            # 目录成员由文件成员的 mkdir(parents=True) 隐式创建。
            continue
        destination = (target_root / relative).resolve()
        if destination != target_root_resolved and target_root_resolved not in destination.parents:
            raise PluginInstallError(f"zip 成员越界: {member.filename}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        total_actual = _copy_member_limited(archive, member, destination, total_actual)


def inspect_mcp_server_admission(entry: dict[str, Any]) -> dict[str, Any]:
    """管理页视图：单条 MCP server 声明的准入结论（不抛异常，供列表展示）。"""
    try:
        server_config = parse_mcp_server_config(entry, source="plugin manifest")
    except MCPServerConfigError as err:
        return {"ok": False, "errors": [str(err)], "warnings": []}
    report = validate_mcp_server_config(server_config)
    return {
        "ok": report.ok,
        "errors": [f"{issue.code}: {issue.message}" for issue in report.errors],
        "warnings": [f"{issue.code}: {issue.message}" for issue in report.warnings],
    }


async def probe_mcp_server_tools(
    plugin_name: str,
    server_id: str,
    *,
    user_id: str,
    user_name: str = "",
) -> dict[str, Any]:
    """以当前管理员身份签发 JWT，临时探测 MCP 工具；不执行工具、不落库。"""
    metadata = load_plugins_metadata().get(plugin_name)
    if metadata is None:
        raise ValueError(f"插件不存在: {plugin_name}")
    entry = next(
        (server for server in metadata.manifest.mcp_servers if str(server.get("id") or "") == server_id),
        None,
    )
    if entry is None:
        raise ValueError(f"插件 {plugin_name} 未声明 MCP server: {server_id}")
    try:
        config = parse_mcp_server_config(entry, source=f"plugin {plugin_name} mcp_servers[{server_id}]")
    except MCPServerConfigError as err:
        raise ValueError(str(err)) from err
    config_report = validate_mcp_server_config(config)
    for issue in config_report.warnings:
        logger.warning(
            "MCP server 准入告警: plugin=%s id=%s %s: %s",
            plugin_name,
            server_id,
            issue.code,
            issue.message,
        )
    if not config_report.ok:
        raise ValueError(f"MCP server 未通过准入: {server_id}: {config_report.summary()}")
    try:
        tools = await _probe_mcp_server_tools(
            config,
            user_id=user_id,
            user_name=user_name,
            include_input_schema=True,
        )
    except ValueError:
        raise
    except Exception as err:
        logger.error(
            "MCP server 探测失败: plugin=%s id=%s error=%s",
            plugin_name,
            server_id,
            err,
            exc_info=True,
        )
        raise ValueError(describe_mcp_probe_error(err, config=config)) from err
    report = validate_mcp_server_tools(
        server_id,
        [
            {
                "name": tool.get("name") or "",
                "description": tool.get("description") or "",
                "input_schema": tool.get("input_schema"),
            }
            for tool in tools
        ],
    )
    for issue in report.warnings:
        logger.warning(
            "MCP 工具准入告警: plugin=%s id=%s %s: %s",
            plugin_name,
            server_id,
            issue.code,
            issue.message,
        )
    if not report.ok:
        raise ValueError(f"MCP server 工具准入未通过: {server_id}: {report.summary()}")
    global_timeout_ms = default_mcp_tool_timeout_ms()
    for tool in tools:
        tool.pop("input_schema", None)
        policy = config.resolve_tool(tool["name"], global_timeout_ms)
        tool["label"] = policy.label
        tool["approval"] = policy.approval
        tool["timeout_ms"] = policy.timeout_ms or global_timeout_ms
        tool["configured"] = tool["name"] in config.tools
    return {"server_id": server_id, "count": len(tools), "tools": tools}


def _validate_manifest_mcp_servers(manifest: PluginManifest) -> None:
    """校验 manifest 声明的 MCP server 准入；不通过直接拒绝安装（不落盘）。"""
    for index, entry in enumerate(manifest.mcp_servers):
        try:
            server_config = parse_mcp_server_config(entry, source=f"plugin {manifest.name} mcp_servers[{index}]")
        except MCPServerConfigError as err:
            raise PluginInstallError(str(err)) from err
        if not server_config.enabled:
            continue
        report = validate_mcp_server_config(server_config)
        for issue in report.warnings:
            logger.warning(
                "插件 MCP server 准入告警: plugin=%s id=%s %s: %s",
                manifest.name,
                server_config.server_id,
                issue.code,
                issue.message,
            )
        if not report.ok:
            raise PluginInstallError(f"插件 MCP server 未通过准入: {server_config.server_id}: {report.summary()}")


_PLUGIN_SKILL_ALLOWED_PREFIXES = ("references/", "assets/")


def _validate_skill_paths(skill_name: str, relative_paths: list[str]) -> None:
    """技能目录只允许 SKILL.md、references/、assets/。"""
    if "SKILL.md" not in relative_paths:
        raise PluginInstallError(f"manifest 声明的技能缺少 SKILL.md: {skill_name}")
    for relative in relative_paths:
        if relative == "SKILL.md" or relative.startswith(_PLUGIN_SKILL_ALLOWED_PREFIXES):
            continue
        raise PluginInstallError(
            f"插件技能 {skill_name} 包含非标准路径: {relative}；只允许 SKILL.md、references/、assets/"
        )


def _validate_skill_metadata(archive: zipfile.ZipFile, skill_md: zipfile.ZipInfo, skill_name: str) -> None:
    """SKILL.md 必须有合法 frontmatter，且 name 与目录名一致。"""
    if skill_md.file_size > SKILL_MD_MAX_BYTES:
        raise PluginInstallError(f"插件技能 {skill_name} 的 SKILL.md 超过 {SKILL_MD_MAX_BYTES // 1024}KB")
    try:
        text = archive.read(skill_md).decode("utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise PluginInstallError(f"插件技能 {skill_name} 的 SKILL.md 不可读: {err}") from err
    metadata = parse_metadata_text(text)
    if not metadata or str(metadata.get("name") or "") != skill_name:
        raise PluginInstallError(f"插件技能 {skill_name} 的 SKILL.md frontmatter.name 必须与目录名一致")


def _validate_plugin_skill_layout(
    archive: zipfile.ZipFile,
    members: list[zipfile.ZipInfo],
    zip_root: str,
    manifest: PluginManifest,
) -> None:
    """插件技能只允许标准目录：SKILL.md + references/ + assets/。"""
    member_by_name = {member.filename.replace("\\", "/"): member for member in members}
    for skill_name in manifest.skills:
        prefix = f"{zip_root}skills/{skill_name}/"
        relative_paths = [name[len(prefix) :] for name in member_by_name if name.startswith(prefix)]
        _validate_skill_paths(skill_name, relative_paths)
        _validate_skill_metadata(archive, member_by_name[f"{prefix}SKILL.md"], skill_name)


def _collect_installed_names(existing: dict, current_name: str) -> tuple[dict[str, str], dict[str, str]]:
    """收集已安装插件的 server id 与技能名，跳过当前插件自身。"""
    server_ids: dict[str, str] = {}
    skill_names: dict[str, str] = {}
    for name, metadata in existing.items():
        if name == current_name:
            continue
        for entry in metadata.manifest.mcp_servers:
            server_id = str(entry.get("id") or "").strip()
            if server_id:
                server_ids[server_id] = name
        for skill_name in metadata.manifest.skills:
            skill_names[skill_name] = name
    return server_ids, skill_names


def _collect_skill_name_conflicts(
    manifest: PluginManifest,
    skill_names: dict[str, str],
    builtin_skill_names: set[str] | frozenset[str],
    project_skill_names: set[str] | frozenset[str],
    user_skill_names: set[str] | frozenset[str],
) -> list[str]:
    conflicts: list[str] = []
    for skill_name in manifest.skills:
        if skill_name in builtin_skill_names:
            conflicts.append(f"技能「{skill_name}」与内置技能重名")
        if skill_name in project_skill_names:
            conflicts.append(f"技能「{skill_name}」与项目专属技能重名")
        if skill_name in user_skill_names:
            conflicts.append(f"技能「{skill_name}」与已有用户技能重名")
        if skill_name in skill_names:
            conflicts.append(f"技能「{skill_name}」已被插件 {skill_names[skill_name]} 使用")
    return conflicts


def _collect_manifest_conflicts(
    manifest: PluginManifest,
    server_ids: dict[str, str],
    skill_names: dict[str, str],
    builtin_skill_names: set[str],
    project_skill_names: set[str] | frozenset[str] = frozenset(),
    user_skill_names: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    """检查待安装 manifest 自身重复及与系统/项目/插件/用户技能的冲突。"""
    conflicts: list[str] = []
    seen_in_manifest: set[str] = set()
    for entry in manifest.mcp_servers:
        server_id = str(entry.get("id") or "").strip()
        if not server_id:
            continue
        if server_id in seen_in_manifest:
            conflicts.append(f"MCP server id「{server_id}」在插件内重复声明")
        if server_id in server_ids:
            conflicts.append(f"MCP server id「{server_id}」已被插件 {server_ids[server_id]} 使用")
        seen_in_manifest.add(server_id)
    conflicts.extend(
        _collect_skill_name_conflicts(
            manifest,
            skill_names,
            builtin_skill_names,
            project_skill_names,
            user_skill_names,
        )
    )
    return conflicts


def _validate_cross_plugin_conflicts(
    manifest: PluginManifest,
    *,
    user_skill_names: Iterable[str] = (),
) -> None:
    """拒绝与系统/项目/插件/用户技能冲突的 MCP server id 与技能名。

    server id 同时是 JWT audience，工具完整名由 server 自身定义；技能名用于运行时加载；
    重复会在运行期被静默丢弃或覆盖，因此在安装期 fail-fast。
    """
    server_ids, skill_names = _collect_installed_names(load_plugins_metadata(), manifest.name)
    builtin_skill_names = set(load_builtin_skill_metadata()) if manifest.skills else set()
    conflicts = _collect_manifest_conflicts(
        manifest,
        server_ids,
        skill_names,
        builtin_skill_names,
        set(project_skill_names()),
        {str(name).strip() for name in user_skill_names if str(name).strip()},
    )
    if conflicts:
        raise PluginInstallError("插件与已安装插件或现有技能存在冲突：" + "；".join(conflicts))


def install_plugin_from_zip_bytes(
    data: bytes,
    *,
    user_skill_names: Iterable[str] = (),
) -> PluginManifest:
    """从 zip 字节流安装插件，成功返回解析后的 manifest。

    同名插件已存在时拒绝（先卸载再安装），避免半覆盖状态。
    """
    if len(data) > PLUGIN_ZIP_MAX_BYTES:
        raise PluginInstallError(f"插件包超过大小上限 {PLUGIN_ZIP_MAX_BYTES // (1024 * 1024)}MB")
    if not data:
        raise PluginInstallError("插件包内容为空")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as err:
        raise PluginInstallError("插件包不是合法 zip 文件") from err
    with archive:
        try:
            _validate_zip_members(archive)
            visible_infos = [info for info in archive.infolist() if not _is_ignored_zip_member(info.filename)]
            members = [member for member in visible_infos if not member.is_dir()]
            zip_root = _find_zip_root(visible_infos)
            manifest_bytes = archive.read(f"{zip_root}{PLUGIN_MANIFEST_FILENAME}")
        except PluginInstallError:
            raise
        except KeyError as err:
            raise PluginInstallError(f"zip 内缺少 {PLUGIN_MANIFEST_FILENAME}") from err
        import json

        try:
            manifest_data = json.loads(manifest_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as err:
            raise PluginInstallError(f"{PLUGIN_MANIFEST_FILENAME} 解析失败: {err}") from err
        try:
            manifest = parse_plugin_manifest(manifest_data)
        except PluginManifestError as err:
            raise PluginInstallError(str(err)) from err
        # MCP server 准入：配置非法/未通过准入的插件直接拒绝安装（不落盘），
        # 避免"装上了但 MCP 不可用"的半可用状态。
        _validate_manifest_mcp_servers(manifest)
        # 跨来源冲突：server id（同时作为 JWT audience）与技能名必须全局唯一，冲突即拒绝安装。
        _validate_cross_plugin_conflicts(manifest, user_skill_names=user_skill_names)
        # 声明的技能必须符合标准目录布局：SKILL.md + references/ + assets/。
        _validate_plugin_skill_layout(archive, members, zip_root, manifest)
        target = plugin_dir(manifest.name)
        if target.exists():
            raise PluginInstallError(f"插件已存在，请先卸载再安装: {manifest.name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        _cleanup_stale_staging(target)
        staging = _new_staging_dir(target)
        staging.mkdir(parents=True)
        try:
            _safe_extract(archive, members, staging, zip_root)
            if not (staging / PLUGIN_MANIFEST_FILENAME).is_file():
                raise PluginInstallError(f"解压结果缺少 {PLUGIN_MANIFEST_FILENAME}")
            try:
                staging.rename(target)
            except OSError as err:
                # 并发安装时先到者已落盘：报“已存在”，不再覆盖对方目录。
                if target.exists():
                    raise PluginInstallError(f"插件已存在，请先卸载再安装: {manifest.name}") from err
                raise
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    clear_metadata_cache()
    logger.info("插件安装成功: name=%s version=%s", manifest.name, manifest.version)
    return manifest


def uninstall_plugin(name: str) -> PluginManifest:
    """卸载并删除插件目录；插件不存在抛 ``PluginNotFoundError``。"""
    metadata = load_plugins_metadata().get(name)
    if metadata is None:
        raise PluginNotFoundError(f"插件不存在: {name}")
    manifest = metadata.manifest
    shutil.rmtree(metadata.dir, ignore_errors=False)
    clear_metadata_cache()
    logger.info("插件已卸载: name=%s", name)
    return manifest


__all__ = [
    "PLUGIN_ZIP_MAX_BYTES",
    "PluginInstallError",
    "PluginNotFoundError",
    "install_plugin_from_zip_bytes",
    "uninstall_plugin",
]
