"""Message management API: edit/delete stay in sync with session state and live views."""

from __future__ import annotations

import os
import sys

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import app as app_module  # noqa: E402


@pytest.fixture
def message_client(monkeypatch):
    session = {
        "id": "example",
        "title": "Example",
        "messages": [
            {
                "source_text": "Good morning",
                "translated_text": "Buenos días",
                "source_lang": "en",
                "target_lang": "es",
                "panel": "left",
            },
            {
                "source_text": "Where is the station?",
                "translated_text": "¿Dónde está la estación?",
                "source_lang": "en",
                "target_lang": "es",
                "panel": "left",
            },
        ],
    }
    emitted = []

    def fake_add(_session_id, message):
        message.setdefault("timestamp", "2026-01-02T03:04:05Z")
        session["messages"].append(message)
        return session

    def fake_update(_session_id, index, **fields):
        allowed = {"source_text", "translated_text", "source_lang", "target_lang"}
        updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return None
        session["messages"][index].update(updates)
        return session

    def fake_delete(_session_id, index):
        session["messages"].pop(index)
        return session

    monkeypatch.setattr(app_module, "ALLOW_AUTH", False)
    monkeypatch.setattr(app_module.session_manager, "get_session", lambda _id: session)
    monkeypatch.setattr(app_module.session_manager, "add_message", fake_add)
    monkeypatch.setattr(app_module.session_manager, "update_message", fake_update)
    monkeypatch.setattr(app_module.session_manager, "delete_message", fake_delete)
    monkeypatch.setattr(
        app_module.socketio,
        "emit",
        lambda event, payload=None, **kwargs: emitted.append((event, payload, kwargs)),
    )
    return app_module.app.test_client(), session, emitted


def test_add_message_returns_new_message_index(message_client):
    client, session, _emitted = message_client

    response = client.post(
        "/api/sessions/example/messages",
        json={"source_text": "Good night", "translated_text": "Buenas noches", "panel": "right"},
    )

    assert response.status_code == 200
    assert response.json["message_count"] == 3
    assert response.json["message_index"] == 2
    assert session["messages"][2]["source_text"] == "Good night"


def test_edit_message_returns_session_and_broadcasts_update(message_client):
    client, session, emitted = message_client

    response = client.put(
        "/api/sessions/example/messages/0",
        json={"translated_text": "Buen día"},
    )

    assert response.status_code == 200
    assert response.json["messages"][0]["translated_text"] == "Buen día"
    assert session["messages"][0]["translated_text"] == "Buen día"
    event, payload, kwargs = emitted[-1]
    assert event == "session_message_updated"
    assert payload["session_id"] == "example"
    assert payload["index"] == 0
    assert payload["message"]["translated_text"] == "Buen día"
    assert kwargs["to"] == "session:example"


def test_delete_message_removes_both_sides_and_broadcasts(message_client):
    client, session, emitted = message_client

    response = client.delete("/api/sessions/example/messages/0")

    assert response.status_code == 200
    assert len(response.json["messages"]) == 1
    assert session["messages"][0]["source_text"] == "Where is the station?"
    event, payload, kwargs = emitted[-1]
    assert event == "session_message_deleted"
    assert payload == {"session_id": "example", "index": 0}
    assert kwargs["to"] == "session:example"


def test_message_broadcasts_skip_the_requesting_socket(message_client):
    client, _session, emitted = message_client

    client.put(
        "/api/sessions/example/messages/0",
        json={"source_text": "Hi"},
        headers={"X-Socket-Id": "sid-editor"},
    )
    assert emitted[-1][2]["skip_sid"] == "sid-editor"

    client.delete(
        "/api/sessions/example/messages/0",
        headers={"X-Socket-Id": "sid-editor"},
    )
    assert emitted[-1][2]["skip_sid"] == "sid-editor"
