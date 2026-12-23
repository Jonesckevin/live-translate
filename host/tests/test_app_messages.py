"""Editing and deleting a single message in a saved session.

These live in ``App/session_manager.py``; the host serves the app that owns the
files, so the behaviour is verified here with a temporary session directory.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = REPO_ROOT / "App"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


@pytest.fixture()
def sessions(tmp_path, monkeypatch):
    """Import session_manager against a temporary SESSION_DIR."""
    monkeypatch.setenv("SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("SESSION_ICON_DIR", str(tmp_path / "icons"))
    for name in ("session_manager", "storage_utils"):
        sys.modules.pop(name, None)
    import session_manager  # noqa: E402

    session = session_manager.create_session(
        "Test", session_type="translate", languages=["en", "es"])
    for text, translated in (("Good morning", "Buenos días"),
                             ("Where is the station?", "¿Dónde está la estación?")):
        session_manager.add_message(session["id"], {
            "source_text": text, "translated_text": translated, "panel": "left",
            "source_lang": "en", "target_lang": "es",
        })
    return session_manager, session["id"], tmp_path / "sessions"


def stored(manager, session_id, tmp_path):
    path = tmp_path / f"{session_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_update_message_changes_only_that_message(sessions):
    manager, session_id, tmp_path = sessions
    result = manager.update_message(session_id, 0, translated_text="Buen día")
    assert result is not None
    messages = stored(manager, session_id, tmp_path)["messages"]
    assert messages[0]["translated_text"] == "Buen día"
    assert messages[1]["translated_text"] == "¿Dónde está la estación?"


def test_update_message_ignores_unknown_fields(sessions):
    manager, session_id, tmp_path = sessions
    manager.update_message(session_id, 0, source_text="Hi", speaker="intruder")
    message = stored(manager, session_id, tmp_path)["messages"][0]
    assert message["source_text"] == "Hi"
    assert "speaker" not in message


def test_update_message_rejects_bad_index_and_empty_change(sessions):
    manager, session_id, _tmp = sessions
    assert manager.update_message(session_id, 99, source_text="x") is None
    assert manager.update_message(session_id, 0) is None
    assert manager.update_message("../escape", 0, source_text="x") is None
    assert manager.update_message("does-not-exist", 0, source_text="x") is None


def test_delete_message_removes_one_entry(sessions):
    manager, session_id, tmp_path = sessions
    result = manager.delete_message(session_id, 0)
    assert result is not None
    messages = stored(manager, session_id, tmp_path)["messages"]
    assert len(messages) == 1
    assert messages[0]["source_text"] == "Where is the station?"


def test_delete_message_rejects_bad_index(sessions):
    manager, session_id, _tmp = sessions
    assert manager.delete_message(session_id, 5) is None
    assert manager.delete_message(session_id, -1) is None


def test_updates_touch_the_session_timestamp(sessions):
    manager, session_id, tmp_path = sessions
    before = stored(manager, session_id, tmp_path)["updated_at"]
    manager.add_message(session_id, {"source_text": "later", "translated_text": "más tarde"})
    manager.delete_message(session_id, 2)
    after = stored(manager, session_id, tmp_path)["updated_at"]
    assert after >= before
