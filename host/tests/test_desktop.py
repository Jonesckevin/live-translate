"""Tests for the host's non-UI layers: layout, env, models, sync."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from host import portable, sync  # noqa: E402
from host.env import build_service_env, ensure_secrets  # noqa: E402
from host.models import ModelManager  # noqa: E402


@pytest.fixture()
def portable_dirs(tmp_path, monkeypatch):
    """Point the portable layout at a temporary directory."""
    monkeypatch.setenv("LIVE_TRANSLATE_ROOT", str(tmp_path))
    monkeypatch.delenv("LIVE_TRANSLATE_DATA_DIR", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("SECRETS", raising=False)
    portable.ensure_dirs()
    return tmp_path


def test_portable_layout_stays_next_to_root(portable_dirs):
    assert portable.data_dir() == portable_dirs / "data"
    assert portable.log_dir() == portable_dirs / "logs"
    assert portable.models_dir() == portable_dirs / "data" / "models"
    assert portable.bin_dir() == portable_dirs / "bin"


def test_data_dir_override_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_TRANSLATE_ROOT", str(tmp_path / "root"))
    monkeypatch.setenv("LIVE_TRANSLATE_DATA_DIR", str(tmp_path / "elsewhere"))
    assert portable.data_dir() == (tmp_path / "elsewhere").resolve()


def test_secrets_are_persisted_and_reused(portable_dirs):
    first = ensure_secrets()
    assert first["SECRET_KEY"] and first["SECRETS"]

    stored = portable.secrets_file().read_text(encoding="utf-8")
    assert "SECRET_KEY=" in stored and "SECRETS=" in stored

    # A second call must read the file back instead of generating new values.
    second = ensure_secrets()
    assert second == first


def test_service_env_points_everything_into_the_portable_root(portable_dirs):
    env = build_service_env(port=5123, host="127.0.0.1")
    assert env["LT_SERVICE_PORT"] == "5123"
    assert env["SESSION_DIR"] == str(portable.session_dir())
    assert env["GLOSSARY_DIR"] == str(portable.glossary_dir())
    assert env["SETTINGS_FILE"] == str(portable.settings_file())
    assert env["USERS_DB"] == str(portable.users_db())
    assert env["LOG_DIR"] == str(portable.log_dir())
    # Desktop installs are anonymous by default.
    assert env["ALLOW_AUTH"] == "false"
    assert env["REQUIRE_AUTH"] == "false"


def _write_session(session_id: str, *, messages, updated_at, title="Test") -> None:
    portable.session_dir().mkdir(parents=True, exist_ok=True)
    payload = {
        "title": title,
        "type": "translate",
        "languages": ["en", "es"],
        "messages": messages,
        "created_at": updated_at,
        "updated_at": updated_at,
    }
    (portable.session_dir() / f"{session_id}.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )


def test_merge_session_unions_messages_without_duplicates():
    base = {"timestamp": "2026-01-01T00:00:01Z",
            "source_text": "hi", "translated_text": "hola", "panel": "left"}
    extra = {"timestamp": "2026-01-01T00:00:03Z",
             "source_text": "bye", "translated_text": "adios", "panel": "right"}
    local = {"updated_at": "2026-01-01T00:00:02Z", "messages": [base]}
    remote = {"updated_at": "2026-01-01T00:00:09Z", "messages": [base, extra]}

    merged = sync.merge_session(local, remote)

    assert merged["updated_at"] == "2026-01-01T00:00:09Z"
    texts = [m["source_text"] for m in merged["messages"]]
    assert texts == ["hi", "bye"]


def test_merge_glossary_is_last_write_wins():
    older = {"name": "g", "updated_at": "2026-01-01T00:00:00Z"}
    newer = {"name": "g", "updated_at": "2026-02-01T00:00:00Z"}
    assert sync.merge_glossary(older, newer) is newer
    assert sync.merge_glossary(newer, older) is newer


def test_export_import_roundtrip_and_tombstones(portable_dirs):
    _write_session("s1", updated_at="2026-01-01T00:00:00Z", messages=[
        {"timestamp": "2026-01-01T00:00:01Z", "source_text": "a",
         "translated_text": "b", "panel": "left"},
    ])

    payload = sync.export_payload(node_id="node-a")
    assert [s["id"] for s in payload["sessions"]] == ["s1"]
    assert payload["version"] == 1

    # Importing the same payload is a no-op (no duplicated messages).
    summary = sync.import_payload(payload)
    assert summary["sessions"] == 0
    document = json.loads(
        (portable.session_dir() / "s1.json").read_text(encoding="utf-8")
    )
    assert len(document["messages"]) == 1

    # Deleting locally records a tombstone on the next export.
    (portable.session_dir() / "s1.json").unlink()
    payload = sync.export_payload(node_id="node-a")
    assert "s1" in (payload["tombstones"].get("sessions") or {})


def test_import_applies_remote_tombstones(portable_dirs):
    _write_session("gone", updated_at="2026-01-01T00:00:00Z", messages=[])
    payload = {
        "version": 1,
        "node": "peer",
        "sessions": [],
        "glossaries": [],
        "settings": {},
        "tombstones": {"sessions": {"gone": 4102444800.0}, "glossaries": {}},
    }
    summary = sync.import_payload(payload)
    assert summary["deleted"] == 1
    assert not (portable.session_dir() / "gone.json").exists()


def test_settings_sync_never_carries_api_keys(portable_dirs):
    portable.settings_file().write_text(
        json.dumps({"ai_auto_correct": False, "api_keys": {"openai": "secret"}}),
        encoding="utf-8",
    )
    payload = sync.export_payload(include_sessions=False, include_glossaries=False)
    assert "api_keys" not in payload["settings"]
    assert payload["settings"]["ai_auto_correct"] is False


def test_model_path_guard_rejects_traversal(portable_dirs):
    manager = ModelManager()
    manager.models_dir.mkdir(parents=True, exist_ok=True)
    (manager.models_dir / "ok.gguf").write_bytes(b"x")
    (portable_dirs / "outside.gguf").write_bytes(b"x")

    assert manager.path_for("ok.gguf") is not None
    assert manager.path_for("../outside.gguf") is None
    assert manager.path_for("outside.gguf") is None
    assert manager.path_for("ok.txt") is None


def test_registry_ships_recommended_models(portable_dirs):
    manager = ModelManager()
    ids = {entry["id"] for entry in manager.registry()}
    assert "qwen2.5-3b-instruct-q4km" in ids
    for entry in manager.registry():
        assert entry["repo"] and entry["file"].endswith(".gguf")
