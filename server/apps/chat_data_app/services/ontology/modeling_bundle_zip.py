"""本体建模 zip bundle 解析：压缩包 → 主文件正文 + 对象文件映射。

导入只接受 zip：包内需恰好一个建模主文件（``format: chatdata.ontology-modeling``），
其余 ``.yaml/.yml`` 条目作为对象文件候选。解析全程在内存完成，不落盘。
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile

from .modeling_import_schema import (
    MAX_BUNDLE_TOTAL_CHARS,
    MAX_OBJECT_FILE_CHARS,
    MAX_OBJECT_FILES,
    ModelingImportError,
)

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = MAX_OBJECT_FILES + 50

_MODELING_FORMAT_PATTERN = re.compile(
    r"^\s*format:\s*['\"]?chatdata\.ontology-modeling['\"]?(?:\s+#.*)?\s*$",
    re.MULTILINE,
)
_OBJECT_FORMAT_PATTERN = re.compile(
    r"^\s*format:\s*['\"]?chatdata\.ontology-object['\"]?(?:\s+#.*)?\s*$",
    re.MULTILINE,
)
_YAML_SUFFIXES = (".yaml", ".yml")


def _is_ignored_entry(segments: list[str]) -> bool:
    """跳过目录项、macOS 资源分叉与点开头的隐藏文件。"""
    return not segments or any(segment.startswith(".") for segment in segments)


def _normalize_entry_path(name: str) -> list[str] | None:
    """把压缩包内条目路径规范成相对路径段；非法路径返回 None。"""
    raw = str(name or "").replace("\\", "/").strip()
    if not raw or raw.endswith("/"):
        return None
    if raw.startswith("/") or re.match(r"^[a-zA-Z]:", raw):
        return None
    segments = [segment for segment in posixpath.normpath(raw).split("/") if segment and segment != "."]
    if not segments or ".." in segments or _is_ignored_entry(segments):
        return None
    return segments


def _strip_common_root(entries: dict[str, str]) -> dict[str, str]:
    """压缩包通常带一层根目录；所有条目共享首段时剥掉，保证 ref 相对路径可匹配。"""
    if not entries:
        return entries
    roots = {path.split("/", 1)[0] for path in entries}
    if len(roots) != 1:
        return entries
    roots.pop()
    if all("/" in path for path in entries):
        return {path.split("/", 1)[1]: content for path, content in entries.items()}
    return entries


def _read_entries(archive: zipfile.ZipFile) -> dict[str, str]:
    infos = [info for info in archive.infolist() if not info.is_dir()]
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise ModelingImportError(f"压缩包内文件过多，最多 {MAX_ARCHIVE_ENTRIES} 个")
    entries: dict[str, str] = {}
    total_chars = 0
    for info in infos:
        segments = _normalize_entry_path(info.filename)
        if segments is None or not info.filename.lower().endswith(_YAML_SUFFIXES):
            continue
        if info.file_size > MAX_OBJECT_FILE_CHARS:
            raise ModelingImportError(f"文件过大，单个 YAML 不能超过 {MAX_OBJECT_FILE_CHARS} 字符: {info.filename}")
        raw = archive.read(info)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ModelingImportError(f"文件不是 UTF-8 编码: {info.filename}") from exc
        total_chars += len(text)
        if total_chars > MAX_BUNDLE_TOTAL_CHARS:
            raise ModelingImportError(f"压缩包内 YAML 总大小不能超过 {MAX_BUNDLE_TOTAL_CHARS} 字符")
        entries["/".join(segments)] = text
    return entries


def extract_modeling_bundle(data: bytes) -> tuple[str, dict[str, str]]:
    """解析建模 zip，返回 (主文件正文, {相对路径: 对象文件正文})。"""
    if not data:
        raise ModelingImportError("压缩包内容为空")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ModelingImportError(f"压缩包不能超过 {MAX_ARCHIVE_BYTES // (1024 * 1024)}MB")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = _strip_common_root(_read_entries(archive))
    except zipfile.BadZipFile as exc:
        raise ModelingImportError("文件不是有效的 zip 压缩包") from exc

    main_paths = [path for path, text in entries.items() if _MODELING_FORMAT_PATTERN.search(text)]
    if not main_paths:
        raise ModelingImportError("压缩包内未找到建模主文件（format: chatdata.ontology-modeling）")
    if len(main_paths) > 1:
        raise ModelingImportError(f"压缩包内只能包含一个建模主文件: {', '.join(sorted(main_paths))}")
    main_path = main_paths[0]
    unknown = sorted(
        path for path, text in entries.items() if path != main_path and not _OBJECT_FORMAT_PATTERN.search(text)
    )
    if unknown:
        preview = ", ".join(unknown[:5])
        suffix = " 等" if len(unknown) > 5 else ""
        raise ModelingImportError(f"压缩包内存在无法识别的建模文件: {preview}{suffix}")
    files = {path: text for path, text in entries.items() if path != main_path}
    return entries[main_path], files


__all__ = ["extract_modeling_bundle", "MAX_ARCHIVE_BYTES"]
