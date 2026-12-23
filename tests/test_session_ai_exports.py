"""Session AI outputs use the requested model without changing saved messages."""

from __future__ import annotations

import os
import sys

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import app as app_module  # noqa: E402
from llm_manager import LLMManager  # noqa: E402


@pytest.fixture
def session_ai_client(monkeypatch):
    session = {
        "messages": [{
            "timestamp": "2026-01-02T03:04:05Z",
            "speaker": "left",
            "source_text": "helllo",
            "translated_text": "bonjour",
        }],
        "speaker_names": {"left": "Alice"},
    }
    monkeypatch.setattr(app_module, "ALLOW_AUTH", False)
    monkeypatch.setattr(app_module.session_manager, "get_session", lambda _id: session)
    monkeypatch.setattr(
        app_module,
        "get_runtime_offline_state",
        lambda: {"offline": False},
    )
    monkeypatch.setattr(app_module, "get_api_key", lambda *_args, **_kwargs: ("test-key", "client"))
    calls = []

    def fake_chat(provider, messages, model, **kwargs):
        calls.append((provider, messages, model, kwargs))
        return {"success": True, "content": "AI output"}

    monkeypatch.setattr(LLMManager, "chat", staticmethod(fake_chat))
    return app_module.app.test_client(), session, calls


def test_summary_uses_selected_provider_and_model(session_ai_client):
    client, _session, calls = session_ai_client

    response = client.post(
        "/api/sessions/example/summary",
        json={"provider": "openai", "model": "chosen-model"},
    )

    assert response.status_code == 200
    assert response.json["summary"] == "AI output"
    assert response.json["engine"] == "llm:openai"
    provider, messages, model, _kwargs = calls[0]
    assert (provider, model) == ("openai", "chosen-model")
    assert messages[0]["role"] == "system"
    assert "[2026-01-02T03:04:05Z] Alice: helllo" in messages[1]["content"]


def test_clean_transcript_returns_ai_copy_without_mutating_raw_session(session_ai_client):
    client, session, calls = session_ai_client
    raw_messages = [message.copy() for message in session["messages"]]

    response = client.post(
        "/api/sessions/example/transcript/clean",
        json={"provider": "ollama", "model": "chosen-local-model"},
    )

    assert response.status_code == 200
    assert response.json["transcript"] == "AI output"
    assert response.json["model"] == "chosen-local-model"
    assert session["messages"] == raw_messages
    assert "helllo" in calls[0][1][1]["content"]


def test_server_rejects_browser_only_provider(session_ai_client):
    client, _session, _calls = session_ai_client

    response = client.post(
        "/api/sessions/example/summary",
        json={"provider": "webllm", "model": "browser-model"},
    )

    assert response.status_code == 400
    assert "runs in the browser" in response.json["error"]
