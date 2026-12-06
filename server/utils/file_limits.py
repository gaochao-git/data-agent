"""文件上传与工作区预览的共享大小/类型口径。

主对话上传、工作区预览与技能管理共用本口径，保证三处体验一致；
放在 ``utils`` 下，避免业务实现互相 import。
"""

from __future__ import annotations

UPLOAD_CHUNK_SIZE = 1024 * 1024

# 允许上传的文件类型白名单（唯一来源；与前端 ACCEPTED_FILE_TYPES 保持一致）。
# 图片类型（png/jpg/jpeg/webp/gif）不进入文档解析，作为 vision 输入直接使用。
ALLOWED_FILE_EXTENSIONS = {
    "txt",
    "md",
    "sql",
    "csv",
    "json",
    "xml",
    "docx",
    "xlsx",
    "pptx",
    "pdf",
    "png",
    "jpg",
    "jpeg",
    "webp",
    "gif",
}

# raw（原始字节）预览上限：目前无对应 env，主对话与技能管理预览共用本常量（单一来源）。
WORKSPACE_RAW_PREVIEW_MAX_BYTES = 20 * 1024 * 1024


def format_size_limit(max_bytes: int) -> str:
    """把字节上限格式化成用户可读文案（>=1MB 显示 MB，否则显示字节）。"""
    if max_bytes >= 1024 * 1024:
        mb = max_bytes / (1024 * 1024)
        return f"{mb:g}MB"
    return f"{max_bytes} 字节"


__all__ = [
    "ALLOWED_FILE_EXTENSIONS",
    "UPLOAD_CHUNK_SIZE",
    "WORKSPACE_RAW_PREVIEW_MAX_BYTES",
    "format_size_limit",
]
