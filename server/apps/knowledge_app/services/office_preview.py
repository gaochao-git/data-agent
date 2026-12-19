"""知识库 Office 原始资料预览：直接调用 OfficeCLI 输出受控 HTML。

独立 knowledge_app 只依赖 OfficeCLI 可执行文件和公共 utils，不依赖 agent workspace runtime。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

OFFICE_PREVIEW_MAX_CHARS = 12 * 1024 * 1024
OFFICECLI_NO_AUTO_RESIDENT_ENV: dict[str, str] = {"OFFICECLI_NO_AUTO_RESIDENT": "1"}
_ALIGN_OVERRIDE = "<style>p { text-align: left; }</style>"


def normalize_office_preview_html(html: str) -> str:
    """修正 OfficeCLI 默认 p 居中，但显式内联对齐仍优先。"""
    text = str(html or "")
    if not text or _ALIGN_OVERRIDE in text or "</head>" not in text:
        return text
    return text.replace("</head>", f"{_ALIGN_OVERRIDE}</head>", 1)


def stabilize_office_preview_html(html: str) -> str:
    """隐藏 Word 首次未缩放绘制，等分页脚本就绪后再显示。"""
    if not html or 'class="page"' not in html or "data-page=" not in html:
        return html
    bootstrap = """
<style id="chatdata-office-preview-bootstrap">
html.chatdata-office-preview-pending { visibility: hidden; }
html.chatdata-office-preview-ready { visibility: visible; }
</style>
<script>
(function () {
  var root = document.documentElement;
  root.classList.add('chatdata-office-preview-pending');
  var revealed = false;
  var timer;
  var fallbackTimer;
  function reveal() {
    if (revealed) return;
    var page = document.querySelector('.page[data-page]');
    if (!page || !/^scale\\(/.test(page.style.transform || '')) return;
    revealed = true;
    root.classList.remove('chatdata-office-preview-pending');
    root.classList.add('chatdata-office-preview-ready');
    if (timer) clearInterval(timer);
    if (fallbackTimer) clearTimeout(fallbackTimer);
  }
  timer = setInterval(reveal, 50);
  fallbackTimer = setTimeout(function () {
    if (revealed) return;
    revealed = true;
    root.classList.remove('chatdata-office-preview-pending');
    root.classList.add('chatdata-office-preview-ready');
    clearInterval(timer);
  }, 5000);
  reveal();
}());
</script>
"""
    if "</head>" not in html:
        return html
    return html.replace("</head>", bootstrap + "</head>", 1)


def _format_size_limit(max_bytes: int) -> str:
    if max_bytes >= 1024 * 1024:
        return f"{max_bytes / (1024 * 1024):.0f}MB"
    return f"{max_bytes / 1024:.0f}KB"


def _render_office_html(target: Path, max_chars: int) -> dict[str, Any]:
    officecli_bin = shutil.which("officecli")
    if not officecli_bin:
        raise RuntimeError("本地环境未安装 OfficeCLI，无法预览 Office 文件")
    limit = max(1, min(int(max_chars), OFFICE_PREVIEW_MAX_CHARS))
    fd, preview_path = tempfile.mkstemp(suffix=".html")
    os.close(fd)
    try:
        result = subprocess.run(
            [officecli_bin, "view", str(target), "html", "--out", preview_path],
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, **OFFICECLI_NO_AUTO_RESIDENT_ENV},
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or "").strip() or "OfficeCLI HTML 预览失败")
        preview_file = Path(preview_path)
        if not preview_file.exists():
            raise RuntimeError("OfficeCLI 未生成预览文件")
        if preview_file.stat().st_size > limit:
            return {"renderer": "officecli-html", "html": "", "truncated": True}
        html = normalize_office_preview_html(preview_file.read_text(encoding="utf-8", errors="replace"))
        return {"renderer": "officecli-html", "html": html, "truncated": len(html) > limit}
    finally:
        with contextlib.suppress(OSError):
            os.unlink(preview_path)


async def render_office_preview(target: Path, *, max_bytes: int) -> dict[str, Any]:
    """把已授权本地 Office 文件渲染成 HTML 预览（与旧 skill preview 返回结构一致）。"""
    if target.stat().st_size > max_bytes:
        raise ValueError(f"文件过大，暂不支持预览超过 {_format_size_limit(max_bytes)} 的 Office 文件")
    preview = await asyncio.to_thread(_render_office_html, target, OFFICE_PREVIEW_MAX_CHARS)
    if preview.get("truncated"):
        return {"available": False, "reason": "preview_too_large"}
    html = str(preview.get("html") or "")
    if not html:
        raise RuntimeError("OfficeCLI 未返回 HTML 预览内容")
    return {
        "available": True,
        "renderer": "officecli-html",
        "html": stabilize_office_preview_html(html),
        "truncated": False,
    }


__all__ = ["render_office_preview"]
