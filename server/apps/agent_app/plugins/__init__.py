"""Agent 插件 manifest 与通用契约。"""

from .manifest import (
    PLUGIN_MANIFEST_FILENAME,
    PluginManifest,
    PluginManifestError,
    load_plugin_manifest,
    parse_plugin_manifest,
)

__all__ = [
    "PLUGIN_MANIFEST_FILENAME",
    "PluginManifest",
    "PluginManifestError",
    "load_plugin_manifest",
    "parse_plugin_manifest",
]
