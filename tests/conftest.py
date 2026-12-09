"""Shared test setup: every test gets an empty temporary data folder, so your real
reminders / lists / settings are never touched."""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("UZIYM_HOME", str(Path(__file__).resolve().parent / ".uziym_test_home"))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("JARVIS_ALLOW_MULTI", "1")


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    import settings, permissions, lists_memory, reminders
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    monkeypatch.setattr(permissions, "LOG", tmp_path / "actions.log")
    monkeypatch.setattr(lists_memory, "DATA", tmp_path)
    monkeypatch.setattr(lists_memory, "LISTS_FILE", tmp_path / "lists.json")
    monkeypatch.setattr(lists_memory, "MEM_FILE", tmp_path / "memory_facts.json")
    monkeypatch.setattr(reminders, "FILE", tmp_path / "reminders.json")
    for k in ("ASSISTANT_NAME", "WAKE_NAMES", "GREETING", "RESPONSE_STYLE", "REPLY_LANGUAGE", "ALLOWED_DIRS"):
        monkeypatch.delenv(k, raising=False)
    yield tmp_path
