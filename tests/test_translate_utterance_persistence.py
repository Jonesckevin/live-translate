"""Presentation-board multi-language translations persist grouped by utterance."""

from __future__ import annotations

import os
import sys

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import app as app_module  # noqa: E402


@pytest.fixture
def translate_env(monkeypatch):
    session = {
        "id": "sess-1",
        "title": "Example",
        "owner_id": None,
        "visibility": "private",
        "messages": [],
    }
    saved = []

    def fake_add_message(_session_id, message):
        message.setdefault("timestamp", "2026-01-02T03:04:05Z")
        saved.append(message)
        session["messages"].append(message)
        return session

    monkeypatch.setattr(
        app_module,
        "apply_offline_translation_policy",
        lambda engine, provider, model: (engine, provider, model, None, {"offline": False}),
    )
    monkeypatch.setattr(app_module.glossary_manager, "get_entries_for", lambda *a, **k: [])
    monkeypatch.setattr(app_module, "_glossary_terms_for", lambda *a, **k: [])
    monkeypatch.setattr(
        app_module.TranslationManager,
        "translate",
        lambda **kwargs: {
            "success": True,
            "translated_text": f"translated->{kwargs['target_lang']}",
            "engine": kwargs.get("engine", "libretranslate"),
        },
    )
    monkeypatch.setattr(app_module.session_manager, "get_session", lambda _id: session)
    monkeypatch.setattr(app_module, "_session_access_error", lambda *a, **k: None)
    monkeypatch.setattr(app_module.session_manager, "add_message", fake_add_message)
    monkeypatch.setattr(app_module, "ALLOW_AUTH", False)
    monkeypatch.setattr(app_module, "REQUIRE_AUTH", False)
    return session, saved


def test_socket_translate_saves_utterance_id_for_each_target(translate_env):
    session, saved = translate_env
    client = app_module.socketio.test_client(app_module.app)
    try:
        for index, target in enumerate(("fr", "de")):
            client.emit(
                "translate",
                {
                    "text": "Good morning",
                    "source_language": "en",
                    "target_language": target,
                    "engine": "libretranslate",
                    "panel": "left",
                    "session_id": "sess-1",
                    "live_mode": True,
                    "interim": False,
                    "request_id": f"bc:left:{target}:{index + 1}",
                    "utterance_id": "utt-42",
                },
            )
            received = client.get_received()
            results = [event for event in received if event.get("name") == "translation_result"]
            assert results, "translation_result was not emitted"
            assert results[-1]["args"][0]["success"] is True
            assert results[-1]["args"][0]["target_language"] == target
    finally:
        client.disconnect()

    assert len(saved) == 2
    assert [message["target_language"] for message in saved] == ["fr", "de"]
    assert {message["utterance_id"] for message in saved} == {"utt-42"}
    assert all(message["panel"] == "left" for message in saved)
    assert session["messages"] == saved


def test_socket_translate_does_not_persist_interim_updates(translate_env):
    _session, saved = translate_env
    client = app_module.socketio.test_client(app_module.app)
    try:
        client.emit(
            "translate",
            {
                "text": "Good",
                "source_language": "en",
                "target_language": "fr",
                "engine": "libretranslate",
                "panel": "left",
                "session_id": "sess-1",
                "live_mode": True,
                "interim": True,
                "request_id": "bc:left:fr:1",
                "utterance_id": "utt-42",
            },
        )
        client.get_received()
    finally:
        client.disconnect()

    assert saved == []


def test_rest_translate_saves_utterance_id(translate_env):
    _session, saved = translate_env
    client = app_module.app.test_client()
    response = client.post(
        "/api/translate",
        json={
            "text": "Good morning",
            "source_language": "en",
            "target_language": "de",
            "engine": "libretranslate",
            "panel": "left",
            "session_id": "sess-1",
            "utterance_id": "utt-rest",
        },
    )

    assert response.status_code == 200
    assert response.get_json()["success"] is True
    assert len(saved) == 1
    assert saved[0]["utterance_id"] == "utt-rest"
    assert saved[0]["target_language"] == "de"


def test_presentation_targets_is_a_recognised_setting():
    defaults = app_module.settings_manager.get_default_settings()
    assert defaults["presentation_targets"] == {"left": [], "right": []}
    merged = app_module.settings_manager.merge_with_defaults(
        {"presentation_targets": {"left": ["fr"], "right": ["de", "es"]}}
    )
    assert merged["presentation_targets"] == {"left": ["fr"], "right": ["de", "es"]}
