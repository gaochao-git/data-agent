"""附件准入的纯常量契约：图片扩展名与单条消息图片数量上限。"""

IMAGE_EXTENSIONS = frozenset({"png", "jpg", "jpeg", "webp", "gif"})
MAX_IMAGES_PER_MESSAGE = 4

__all__ = ["IMAGE_EXTENSIONS", "MAX_IMAGES_PER_MESSAGE"]
