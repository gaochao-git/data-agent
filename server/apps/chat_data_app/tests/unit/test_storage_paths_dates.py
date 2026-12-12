"""会话目录日期分层必须通过真实日历校验。"""

from __future__ import annotations

import pytest

from utils import storage_paths
from utils.storage_paths import normalize_created_date


def test_normalize_created_date_rejects_invalid_calendar_date():
    with pytest.raises(ValueError):
        normalize_created_date("2026-02-31")
    with pytest.raises(ValueError):
        normalize_created_date("2026-13-01")


def test_normalize_created_date_accepts_valid_date():
    assert normalize_created_date("2026-02-28") == "2026-02-28"


def test_find_conversation_thread_dir_scans_date_layers(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_paths, "THREADS_DIR", tmp_path)
    (tmp_path / "u1" / "runtime").mkdir(parents=True)
    target = tmp_path / "u1" / "2026-12-12" / "conv-1"
    target.mkdir(parents=True)

    assert storage_paths.find_conversation_thread_dir("u1", "conv-1") == target
    assert storage_paths.find_conversation_thread_dir("u1", "conv-other") is None
    assert storage_paths.find_conversation_thread_dir("u1", "") is None
    assert storage_paths.find_conversation_thread_dir("u2", "conv-1") is None


def test_find_conversation_thread_dir_returns_none_when_threads_root_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_paths, "THREADS_DIR", tmp_path / "missing")

    assert storage_paths.find_conversation_thread_dir("u1", "conv-1") is None
