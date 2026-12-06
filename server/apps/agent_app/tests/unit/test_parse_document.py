"""parse_document 工具测试——覆盖路径校验、解析/写入异常与成功路径。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.agent_app.agent_core.tools import parse_document as parse_document_module
from apps.agent_app.agent_core.tools.parse_document import create_parse_document_tool
from apps.agent_app.agent_core.workspace.runtime import ConversationWorkspaceRuntime
from apps.agent_app.agent_core.workspace.workspace_project_mount import prepare_project_mount


def _make_runtime(tmp_path) -> ConversationWorkspaceRuntime:
    root = tmp_path / "ws"
    (root / "uploads").mkdir(parents=True)
    (root / "workspace").mkdir(parents=True)
    (root / "outputs").mkdir(parents=True)
    (root / "uploads" / "a.txt").write_text("hello", encoding="utf-8")
    return ConversationWorkspaceRuntime(workspace_root=str(root), user_id="u1", backend="local")


def _payload(result: str) -> dict:
    """工具返回形如 ``[parse_document]\n{json}``，取出行 JSON 部分。"""
    return json.loads(result.split("\n", 1)[1])


def _ok_parse(_path):
    async def _inner(path):
        return "# parsed"

    return _inner(path=None)


@pytest.mark.asyncio
async def test_parse_document_success(tmp_path, monkeypatch):
    runtime = _make_runtime(tmp_path)

    async def _fake_parse(path):
        assert path.name == "a.txt"
        return "# parsed"

    monkeypatch.setattr(parse_document_module, "parse_uploaded_file_to_markdown", _fake_parse)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/uploads/a.txt",
            "target_path": "/mnt/user-data/workspace/out.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is True
    assert payload["char_count"] == len("# parsed")
    assert payload["target_path"].endswith("out.md")


@pytest.mark.asyncio
async def test_parse_document_success_falls_back_to_target_path(tmp_path, monkeypatch):
    """运行时未回传 file_path 时，用调用方给定的 target_path。"""
    runtime = _make_runtime(tmp_path)

    async def _fake_parse(path):
        return "content"

    async def _fake_write(*, file_path, content, mode):
        return {}

    monkeypatch.setattr(parse_document_module, "parse_uploaded_file_to_markdown", _fake_parse)
    monkeypatch.setattr(runtime, "write_text_file", _fake_write)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/uploads/a.txt",
            "target_path": "/mnt/user-data/workspace/out.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is True
    assert payload["target_path"] == "/mnt/user-data/workspace/out.md"


@pytest.mark.asyncio
async def test_parse_document_rejects_invalid_source_path(tmp_path):
    runtime = _make_runtime(tmp_path)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/etc/passwd",
            "target_path": "/mnt/user-data/workspace/out.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is False
    assert "source_path 无效" in payload["error"]


@pytest.mark.asyncio
async def test_parse_document_accepts_workspace_source(tmp_path, monkeypatch):
    runtime = _make_runtime(tmp_path)
    (Path(runtime.workspace_root) / "workspace" / "a.txt").write_text("hello", encoding="utf-8")

    async def _fake_parse(path):
        assert path.name == "a.txt"
        return "# parsed"

    monkeypatch.setattr(parse_document_module, "parse_uploaded_file_to_markdown", _fake_parse)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/workspace/a.txt",
            "target_path": "/mnt/user-data/workspace/out.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is True


@pytest.mark.asyncio
async def test_parse_document_accepts_project_mount_source(tmp_path, monkeypatch):
    runtime = _make_runtime(tmp_path)
    project_root = tmp_path / "projects" / "project-files"
    project_root.mkdir(parents=True)
    (project_root / "规则.pdf").write_bytes(b"%PDF-1.4")
    prepare_project_mount(runtime.workspace_root, project_root, "支付监管")

    async def _fake_parse(path):
        assert path.name == "规则.pdf"
        return "# 规则"

    monkeypatch.setattr(parse_document_module, "parse_uploaded_file_to_markdown", _fake_parse)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/workspace/.system/支付监管/规则.pdf",
            "target_path": "/mnt/user-data/workspace/规则.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is True


@pytest.mark.asyncio
async def test_parse_document_rejects_missing_file(tmp_path):
    runtime = _make_runtime(tmp_path)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/uploads/missing.txt",
            "target_path": "/mnt/user-data/workspace/out.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is False
    assert "不存在" in payload["error"]


@pytest.mark.asyncio
async def test_parse_document_parse_failure(tmp_path, monkeypatch):
    runtime = _make_runtime(tmp_path)

    async def _boom(path):
        raise RuntimeError("parse exploded")

    monkeypatch.setattr(parse_document_module, "parse_uploaded_file_to_markdown", _boom)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/uploads/a.txt",
            "target_path": "/mnt/user-data/workspace/out.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is False
    assert "解析失败" in payload["error"]


@pytest.mark.asyncio
async def test_parse_document_write_failure(tmp_path, monkeypatch):
    """目标落在只读的 uploads 区，写入阶段应被兜底为失败结果。"""
    runtime = _make_runtime(tmp_path)

    async def _fake_parse(path):
        return "content"

    monkeypatch.setattr(parse_document_module, "parse_uploaded_file_to_markdown", _fake_parse)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/uploads/a.txt",
            "target_path": "/mnt/user-data/uploads/out.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is False
    assert "写入失败" in payload["error"]


# --------------------------------------------------------------------------- #
# 扫描版 PDF 兜底:文本层为空时走视觉转写
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_parse_document_pdf_falls_back_to_vision_transcribe(tmp_path, monkeypatch):
    import fitz

    runtime = _make_runtime(tmp_path)
    document = fitz.open()
    page = document.new_page()
    page.draw_rect(page.rect, color=None, fill=(0.85, 0.85, 0.85))
    document.save(str(Path(runtime.workspace_root) / "uploads" / "scan.pdf"))
    document.close()

    async def _empty_parse(path):
        raise parse_document_module.EmptyExtractionError("文件未提取到可分析内容")

    async def _fake_transcribe(path):
        return "## 第 1 页\n\n扫描转写内容"

    monkeypatch.setattr(parse_document_module, "parse_uploaded_file_to_markdown", _empty_parse)
    monkeypatch.setattr(parse_document_module, "transcribe_scanned_pdf", _fake_transcribe)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/uploads/scan.pdf",
            "target_path": "/mnt/user-data/workspace/scan.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is True
    assert payload["source"] == "vision_transcribe"
    assert payload["char_count"] == len("## 第 1 页\n\n扫描转写内容")


@pytest.mark.asyncio
async def test_parse_document_non_pdf_empty_extraction_not_transcribed(tmp_path, monkeypatch):
    runtime = _make_runtime(tmp_path)

    async def _empty_parse(path):
        raise parse_document_module.EmptyExtractionError("文件未提取到可分析内容")

    async def _should_not_be_called(path):
        raise AssertionError("非 PDF 不应触发视觉转写")

    monkeypatch.setattr(parse_document_module, "parse_uploaded_file_to_markdown", _empty_parse)
    monkeypatch.setattr(parse_document_module, "transcribe_scanned_pdf", _should_not_be_called)
    tool = create_parse_document_tool(runtime)[0]
    result = await tool.ainvoke(
        {
            "source_path": "/mnt/user-data/uploads/a.txt",
            "target_path": "/mnt/user-data/workspace/out.md",
        }
    )
    payload = _payload(result)
    assert payload["success"] is False
    assert "解析失败" in payload["error"]
