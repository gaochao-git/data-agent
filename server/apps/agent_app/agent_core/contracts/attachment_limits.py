"""附件准入契约：图片扩展名、消息图片数量上限与图片内容头识别。

扩展名只做类型准入，真正进入模型/工具的是字节内容：读侧统一用
``detect_image_mime`` 按内容识别真实 MIME；上传入口另用
``image_mime_type`` 要求内容与扩展名一致，避免 ``file_type`` 元数据与
内容错配。
"""

from __future__ import annotations

IMAGE_EXTENSIONS = frozenset({"png", "jpg", "jpeg", "webp", "gif"})
MAX_IMAGES_PER_MESSAGE = 4
# 读取文件头判断图片格式所需的字节数：WebP 头占 12 字节，留出余量。
IMAGE_HEADER_PROBE_BYTES = 16

_FORMAT_BY_SUFFIX = {
    "png": "png",
    "jpg": "jpeg",
    "jpeg": "jpeg",
    "webp": "webp",
    "gif": "gif",
}
_MIME_BY_FORMAT = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}


def _detect_image_format(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    return None


def detect_image_mime(data: bytes) -> str | None:
    """仅按内容魔数识别图片 MIME；不是受支持图片时返回 None。"""
    fmt = _detect_image_format(data)
    if fmt is None:
        return None
    return _MIME_BY_FORMAT[fmt]


def image_mime_type(data: bytes, suffix: str) -> str | None:
    """内容魔数与扩展名一致时返回对应 MIME；上传入口的严格校验用。"""
    fmt = _detect_image_format(data)
    expected = _FORMAT_BY_SUFFIX.get(str(suffix or "").lower().lstrip("."))
    if fmt is None or fmt != expected:
        return None
    return _MIME_BY_FORMAT[fmt]


__all__ = [
    "IMAGE_EXTENSIONS",
    "IMAGE_HEADER_PROBE_BYTES",
    "MAX_IMAGES_PER_MESSAGE",
    "detect_image_mime",
    "image_mime_type",
]
