"""图片内容魔数识别：扩展名必须与真实字节一致。"""

import pytest

from apps.agent_app.agent_core.contracts.attachment_limits import detect_image_mime, image_mime_type

PNG_HEADER = b"\x89PNG\r\n\x1a\n"
JPEG_HEADER = b"\xff\xd8\xff\xe0"
GIF_HEADER = b"GIF89a"
WEBP_HEADER = b"RIFF" + (16).to_bytes(4, "little") + b"WEBP"


@pytest.mark.parametrize(
    ("data", "suffix", "expected"),
    [
        (PNG_HEADER + b"0" * 8, "png", "image/png"),
        (PNG_HEADER + b"0" * 8, ".PNG", "image/png"),
        (JPEG_HEADER + b"0" * 8, "jpg", "image/jpeg"),
        (JPEG_HEADER + b"0" * 8, "jpeg", "image/jpeg"),
        (b"GIF87a" + b"0" * 8, "gif", "image/gif"),
        (GIF_HEADER + b"0" * 8, "gif", "image/gif"),
        (WEBP_HEADER + b"0" * 8, "webp", "image/webp"),
    ],
)
def test_image_mime_type_accepts_matching_content(data, suffix, expected):
    assert image_mime_type(data, suffix) == expected


def test_image_mime_type_rejects_invalid_or_mismatched_content():
    assert image_mime_type(b"", "png") is None
    assert image_mime_type(b"not an image", "png") is None
    assert image_mime_type(PNG_HEADER + b"0" * 8, "jpg") is None
    assert image_mime_type(WEBP_HEADER[:11], "webp") is None
    assert image_mime_type(PNG_HEADER + b"0" * 8, "svg") is None


def test_detect_image_mime_uses_content_not_extension():
    assert detect_image_mime(PNG_HEADER + b"0" * 8) == "image/png"
    assert detect_image_mime(JPEG_HEADER + b"0" * 8) == "image/jpeg"
    assert detect_image_mime(WEBP_HEADER + b"0" * 8) == "image/webp"
    assert detect_image_mime(b"not an image") is None
