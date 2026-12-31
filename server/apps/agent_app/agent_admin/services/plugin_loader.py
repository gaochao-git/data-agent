"""ChatData 插件目录扫描与运行期视图。

磁盘布局：``CHAT_DATA_HOME/plugins/<name>/``，目录下必有 ``plugin.json``。

启停状态以 DB 表 ``chat_data_plugin`` 为唯一真值（不再用磁盘 ``.disabled`` 标记）：
本模块维护一份进程内 ``_enabled_state`` 快照，由 :func:`refresh_plugin_state` 从 DB
异步刷新；每个需要插件状态的入口（会话装配、技能快照、管理端列表）先 await 刷新，
同步读取方（``enabled_plugins`` 等）消费该快照。DB 读失败按不可用处理（快照清空、
fail-closed），不兜底旧值。磁盘缓存只存内容（manifest+目录+manifest 文件指纹），
启停在读取时叠加；指纹逐轮校验，``plugin.json`` 一旦变化即重读，不依赖安装/卸载回调。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from apps.agent_app.agent_admin.daos.plugin_dao import PluginDao
from apps.agent_app.agent_core.plugins.manifest import (
    PLUGIN_MANIFEST_FILENAME,
    PluginManifest,
    PluginManifestError,
    load_plugin_manifest,
)
from utils.logger import get_logger
from utils.storage_paths import CHAT_DATA_HOME

logger = get_logger(__name__)

PLUGINS_DIR_NAME = "plugins"


def plugins_root(chat_data_home: str | None = None) -> Path:
    """插件物理根：``CHAT_DATA_HOME/plugins``。"""
    return Path(chat_data_home or CHAT_DATA_HOME) / PLUGINS_DIR_NAME


def plugin_dir(name: str, chat_data_home: str | None = None) -> Path:
    """单个插件目录（不做合法性校验，调用方必须先校验 name）。"""
    return plugins_root(chat_data_home) / name


@dataclass(frozen=True)
class PluginMetadata:
    """已安装插件的运行期视图。"""

    manifest: PluginManifest
    dir: Path
    enabled: bool

    def to_dict(self) -> dict[str, Any]:
        """转成管理 API 可序列化 dict。"""
        return {
            **self.manifest.to_dict(),
            "enabled": self.enabled,
            "dir": str(self.dir),
        }


@dataclass(frozen=True)
class _CachedPlugin:
    """一条磁盘缓存：manifest、插件目录与 ``plugin.json`` 文件指纹。"""

    manifest: PluginManifest
    dir: Path
    fingerprint: tuple[int, int, int]


# 磁盘内容缓存（manifest+目录+指纹），与启停解耦；启停来自 _enabled_state。
# 指纹取 ``plugin.json`` 的 (mtime_ns, ctime_ns, size)：每轮扫描逐插件 stat，文件一变就重读。
# 带上 ctime 是为了覆盖“内容改了但 mtime 被 rsync/touch 原样保留”的同步场景。
# 这样不依赖安装/卸载回调，也不依赖跨进程广播（gunicorn 多 worker 各自失效）。
_disk_cache: dict[str, _CachedPlugin] | None = None
# DB 启停快照：None 表示本进程尚未成功刷新；frozenset() 表示已刷新且无启用项。
_enabled_state: frozenset[str] | None = None
# 与启停同批刷新的权限快照；_enabled_state 仍是启停唯一集合，
# 这里只补充每个启用插件的 scope 与授权 username。
_access_state: dict[str, tuple[str, frozenset[str]]] | None = None


def clear_metadata_cache() -> None:
    """立即清空磁盘内容缓存（安装/卸载后调用，让目录增删马上生效）。

    原地修改 ``plugin.json`` 不依赖本函数：下一轮扫描会按文件指纹自动重读。
    """
    global _disk_cache
    _disk_cache = None


async def refresh_plugin_state() -> None:
    """从 DB 刷新插件启停与人员权限快照。

    读失败即视为不可用：快照清空、当轮所有插件按禁用处理（fail-closed，不兜底旧值），
    并记录真实错误。调用方在会话装配、技能快照、管理端列表等入口先 await 本函数。
    """
    global _access_state, _enabled_state
    try:
        access = await PluginDao().list_enabled_access()
        _enabled_state = frozenset(access)
        _access_state = dict(access)
    except Exception as err:
        logger.error("刷新插件启停与权限状态失败，本轮所有插件按不可用处理: %s", err, exc_info=True)
        _enabled_state = frozenset()
        _access_state = {}


def _manifest_fingerprint(entry: Path) -> tuple[int, int, int]:
    """``plugin.json`` 的文件指纹；缺失或不可读时返回哨兵值，交由解析层告警。"""
    try:
        stat = (entry / PLUGIN_MANIFEST_FILENAME).stat()
    except OSError:
        return (-1, -1, -1)
    return (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)


def _scan_plugin_entry(entry: Path, cached: _CachedPlugin | None, *, force_refresh: bool) -> _CachedPlugin | None:
    """扫描单个插件目录；返回缓存项，目录非法或 manifest 不可用时返回 ``None``。

    ``plugin.json`` 指纹未变且未强制刷新时直接复用 ``cached``，否则重新解析。
    """
    if not entry.is_dir() or entry.is_symlink() or entry.name.startswith("."):
        return None
    fingerprint = _manifest_fingerprint(entry)
    if not force_refresh and cached is not None and cached.dir == entry and cached.fingerprint == fingerprint:
        return cached
    try:
        manifest = load_plugin_manifest(entry)
    except PluginManifestError as err:
        logger.warning("忽略非法插件 %s: %s", entry.name, err)
        return None
    if manifest.name != entry.name:
        logger.warning(
            "忽略目录名与 manifest.name 不一致的插件: dir=%s manifest=%s",
            entry.name,
            manifest.name,
        )
        return None
    return _CachedPlugin(manifest=manifest, dir=entry, fingerprint=fingerprint)


def _scan_disk_plugins(*, force_refresh: bool = False) -> dict[str, _CachedPlugin]:
    """扫描插件目录，返回 ``{插件名: 缓存项}``。

    ``plugin.json`` 的指纹未变时复用上一轮解析结果；文件被原地修改、
    新增目录或删除目录都会在下一轮扫描生效。单个插件 manifest 损坏、目录名与
    manifest.name 不一致、或为符号链接，只告警跳过。
    """
    global _disk_cache
    previous = _disk_cache or {}
    found: dict[str, _CachedPlugin] = {}
    root = plugins_root()
    if root.is_dir():
        for entry in sorted(root.iterdir()):
            scanned = _scan_plugin_entry(entry, previous.get(entry.name), force_refresh=force_refresh)
            if scanned is not None:
                found[scanned.manifest.name] = scanned
    _disk_cache = found
    return found


def load_plugins_metadata(*, force_refresh: bool = False) -> dict[str, PluginMetadata]:
    """返回 ``{插件名: 元数据}``，启停标志叠加自 DB 快照 ``_enabled_state``。

    未成功刷新（``_enabled_state is None``）时按全部禁用处理，避免读到未经 DB 确认的
    启用态；调用方应先 :func:`refresh_plugin_state`。
    """
    enabled = _enabled_state if _enabled_state is not None else frozenset()
    return {
        name: PluginMetadata(manifest=cached.manifest, dir=cached.dir, enabled=name in enabled)
        for name, cached in _scan_disk_plugins(force_refresh=force_refresh).items()
    }


def enabled_plugins() -> list[PluginMetadata]:
    """当前已启用（磁盘存在且 DB 标记启用）的插件列表。"""
    return [item for item in load_plugins_metadata().values() if item.enabled]


def _effective_access_state() -> dict[str, tuple[str, frozenset[str]]]:
    """按启停集合读取权限元数据；测试或兼容直接设置 ``_enabled_state`` 时按全量可见。

    授权用户名在收快照时已 casefold，比对前同样归一。
    """
    cached = _access_state or {}
    return {name: cached.get(name, ("all", frozenset())) for name in (_enabled_state or frozenset())}


def _can_access_plugin(access: tuple[str, frozenset[str]], username: str) -> bool:
    scope_type, authorized_user_names = access
    if scope_type == "all":
        return True
    normalized_username = str(username or "").strip()
    return bool(normalized_username and normalized_username.casefold() in authorized_user_names)


def is_plugin_visible_to_user(plugin_name: str, username: str = "") -> bool:
    """判断插件对指定 username 是否可见；selected 在 username 为空时 fail-closed。"""
    access = _effective_access_state().get(plugin_name)
    if access is None:
        return False
    return _can_access_plugin(access, username)


def _enabled_plugin_skill_sources(plugins: list[PluginMetadata]) -> list[tuple[str, Path]]:
    """把给定插件声明的技能目录展开为 ``(技能名, 技能目录)``。"""
    sources: list[tuple[str, Path]] = []
    for plugin in plugins:
        for skill_name in plugin.manifest.skills:
            skill_path = plugin.dir / "skills" / skill_name
            if not skill_path.is_dir() or skill_path.is_symlink():
                logger.warning("插件 %s 声明的技能目录缺失，跳过: %s", plugin.manifest.name, skill_path)
                continue
            if not (skill_path / "SKILL.md").is_file():
                logger.warning("插件 %s 技能缺少 SKILL.md，跳过: %s", plugin.manifest.name, skill_path)
                continue
            sources.append((skill_name, skill_path))
    return sources


def enabled_plugin_skill_sources(
    username: str = "",
    plugin_names: tuple[str, ...] | None = None,
) -> list[tuple[str, Path]]:
    """当前 username 且项目绑定的插件技能源；selected 插件按授权用户名过滤。"""
    access_state = _access_state or {}
    allowed = set(plugin_names) if plugin_names is not None else None
    return _enabled_plugin_skill_sources(
        [
            plugin
            for plugin in enabled_plugins()
            if allowed is None or plugin.manifest.name in allowed
            if _can_access_plugin(
                access_state.get(plugin.manifest.name, ("all", frozenset())),
                username,
            )
        ]
    )


def enabled_plugin_skill_sources_for_admin() -> list[tuple[str, Path]]:
    """管理端技能总览使用：返回全部已启用插件技能，不受当前管理员授权影响。"""
    return _enabled_plugin_skill_sources(enabled_plugins())


def enabled_plugin_mcp_servers(
    username: str | None = None,
    plugin_names: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """已启用插件声明的 MCP server 配置。

    ``username is None`` 仅供系统/管理端读取全量；普通运行必须传入可信 username，
    selected 插件按 ``chat_data_plugin_permission`` 过滤，空 username fail-closed。
    """
    access_state = _access_state or {}
    allowed = set(plugin_names) if plugin_names is not None else None
    entries: list[dict[str, Any]] = []
    for plugin in enabled_plugins():
        if allowed is not None and plugin.manifest.name not in allowed:
            continue
        if username is not None and not _can_access_plugin(
            access_state.get(plugin.manifest.name, ("all", frozenset())),
            username,
        ):
            continue
        for entry in plugin.manifest.mcp_servers:
            entries.append(dict(entry))
    return entries


class PluginSkillSource:
    """把 plugins.loader 的现有函数适配成 SkillSourcePort。"""

    def installed_plugin_skill_owners(self) -> dict[str, str]:
        return {
            skill_name: plugin_name
            for plugin_name, metadata in load_plugins_metadata().items()
            for skill_name in metadata.manifest.skills
        }

    def enabled_plugin_skill_sources(
        self,
        username: str = "",
        plugin_names: tuple[str, ...] | None = None,
    ) -> list[tuple[str, Path]]:
        if plugin_names is None:
            return enabled_plugin_skill_sources(username)
        return enabled_plugin_skill_sources(username, plugin_names)

    def enabled_plugin_skill_sources_for_admin(self) -> list[tuple[str, Path]]:
        return enabled_plugin_skill_sources_for_admin()

    async def refresh_plugin_state(self) -> None:
        await refresh_plugin_state()


class PluginMcpServerSource:
    """把 plugins.loader 的 MCP server 声明适配成 McpServerSourcePort。"""

    def enabled_plugin_mcp_servers(
        self,
        username: str | None = None,
        plugin_names: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        if plugin_names is None:
            return enabled_plugin_mcp_servers(username)
        return enabled_plugin_mcp_servers(username, plugin_names)


__all__ = [
    "PLUGINS_DIR_NAME",
    "PLUGIN_MANIFEST_FILENAME",
    "PluginMcpServerSource",
    "PluginMetadata",
    "PluginSkillSource",
    "clear_metadata_cache",
    "enabled_plugin_mcp_servers",
    "enabled_plugin_skill_sources",
    "enabled_plugin_skill_sources_for_admin",
    "enabled_plugins",
    "is_plugin_visible_to_user",
    "load_plugins_metadata",
    "plugin_dir",
    "plugins_root",
    "refresh_plugin_state",
]
