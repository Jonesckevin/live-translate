"""The app's Local Ollama panel backend, against a stub Ollama server."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import ollama_control  # noqa: E402


class _StubOllama(BaseHTTPRequestHandler):
    """Enough of the Ollama HTTP API for status, pull, warm and delete."""

    models: list[dict] = []
    deleted: list[str] = []
    warmed: list[dict] = []

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path.startswith("/api/tags"):
            self._json({"models": self.models})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path.startswith("/api/pull"):
            lines = [
                {"status": "pulling manifest"},
                {"status": "downloading", "completed": 50, "total": 100},
                {"status": "success"},
            ]
            body = "\n".join(json.dumps(line) for line in lines).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            time.sleep(0.05)
            type(self).models = [{"name": payload.get("name"), "size": 4_800_000_000}]
            return
        if self.path.startswith("/api/generate"):
            type(self).warmed.append(payload)
            self._json({"model": payload.get("model"), "done": True})
            return
        self._json({"error": "not found"}, 404)

    def do_DELETE(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        type(self).deleted.append(payload.get("model", ""))
        self._json({"status": "success"})

    def log_message(self, *args):  # noqa: D102 - silence the test server
        pass


@pytest.fixture()
def stub(monkeypatch):
    _StubOllama.models = []
    _StubOllama.deleted = []
    _StubOllama.warmed = []
    server = HTTPServer(("127.0.0.1", 0), _StubOllama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(ollama_control, "OLLAMA_HOST", url, raising=False)
    monkeypatch.setenv("OLLAMA_MANAGE_ENABLED", "1")
    yield url
    server.shutdown()


def test_catalog_includes_aya_and_translation_models():
    names = {entry["name"] for entry in ollama_control.catalog()}
    assert "aya:8b" in names
    assert "translategemma:4b" in names


def test_status_reports_models_and_catalog_flags(stub):
    _StubOllama.models = [{"name": "aya:8b", "size": 4_800_000_000}]
    status = ollama_control.status()
    assert status["running"] is True
    assert status["url"] == stub
    assert [m["name"] for m in status["models"]] == ["aya:8b"]
    flagged = {entry["name"]: entry["installed"] for entry in status["catalog"]}
    assert flagged["aya:8b"] is True
    assert flagged["qwen2.5:7b"] is False


def test_status_reports_an_unreachable_backend():
    original = ollama_control.OLLAMA_HOST
    ollama_control.OLLAMA_HOST = "http://127.0.0.1:1"  # nothing listens there
    try:
        status = ollama_control.status()
    finally:
        ollama_control.OLLAMA_HOST = original
    assert status["running"] is False
    assert "not answering" in status["error"]
    assert status["catalog"], "the catalog is offered even when nothing runs"


def test_pull_reports_progress_and_marks_the_model_installed(stub):
    assert ollama_control.pull("aya:8b")["state"] == "running"
    for _ in range(100):
        state = ollama_control.pull_state()
        if state["state"] != "running":
            break
        time.sleep(0.05)
    assert state["state"] == "done", state
    assert state["percent"] == 100
    assert ollama_control.is_installed("aya:8b") is True


def test_warm_loads_the_model_with_a_keep_alive(stub):
    result = ollama_control.warm("aya:8b")
    assert result["loaded"] is True
    assert _StubOllama.warmed[-1]["model"] == "aya:8b"
    assert _StubOllama.warmed[-1]["keep_alive"] == ollama_control.KEEP_ALIVE


def test_remove_deletes_the_model(stub):
    assert ollama_control.remove("aya:8b")["removed"] == "aya:8b"
    assert "aya:8b" in _StubOllama.deleted


def test_status_reports_the_configured_device(stub, monkeypatch):
    monkeypatch.setenv("LT_OLLAMA_DEVICE", "cpu")
    status = ollama_control.status()
    assert status["device"] == "cpu"
    assert ollama_control._device_env()["OLLAMA_NUM_GPU"] == "0"
    monkeypatch.setenv("LT_OLLAMA_DEVICE", "gpu")
    assert ollama_control._device_env() == {}


def test_management_is_refused_when_disabled(monkeypatch):
    original = ollama_control.OLLAMA_HOST
    ollama_control.OLLAMA_HOST = "http://127.0.0.1:1"  # nothing listens there
    monkeypatch.delenv("OLLAMA_MANAGE_ENABLED", raising=False)
    try:
        with pytest.raises(RuntimeError, match="disabled"):
            ollama_control.pull("aya:8b")
        with pytest.raises(RuntimeError, match="cannot start"):
            ollama_control.start_server()
    finally:
        ollama_control.OLLAMA_HOST = original


def test_already_running_backend_needs_no_management(stub, monkeypatch):
    # A deployment that may not start Ollama can still use one that runs.
    monkeypatch.delenv("OLLAMA_MANAGE_ENABLED", raising=False)
    assert ollama_control.start_server()["running"] is True
