"""The app's llama.cpp panel backend, against a stub host model service."""

from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import gguf_control  # noqa: E402


class _StubSidecar(BaseHTTPRequestHandler):
    calls: list[tuple[str, str, dict]] = []

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):  # noqa: N802
        type(self).calls.append(("GET", self.path, {}))
        if self.path == "/api/models":
            self._json({
                "registry": [{"id": "qwen2.5-0.5b-instruct-q4km",
                              "name": "Qwen2.5 0.5B Instruct (Q4_K_M)",
                              "file": "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf",
                              "approx_gb": 0.4, "context": 4096}],
                "local": [],
                "downloads": [],
                "llama": {"running": False, "installed": True, "model": ""},
            })
        elif self.path.startswith("/api/models/unknown"):
            self._json({"error": "model not found"}, 404)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        payload = self._body()
        type(self).calls.append(("POST", self.path, payload))
        if self.path == "/api/models/download":
            self._json({"id": payload.get("id"), "status": "running"})
        elif self.path == "/api/models/download/stop":
            self._json({"stopped": True})
        elif self.path == "/api/llamacpp/start":
            self._json({"running": True, "model": payload.get("file"), "ready": True})
        elif self.path == "/api/llamacpp/stop":
            self._json({"running": False})
        else:
            self._json({"error": "not found"}, 404)

    def do_DELETE(self):  # noqa: N802
        type(self).calls.append(("DELETE", self.path, {}))
        self._json({"deleted": True})

    def log_message(self, *args):  # noqa: D102 - silence the test server
        pass


@pytest.fixture()
def sidecar(monkeypatch):
    _StubSidecar.calls = []
    server = HTTPServer(("127.0.0.1", 0), _StubSidecar)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("LT_SIDECAR_URL", f"http://127.0.0.1:{server.server_port}")
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_management_is_unavailable_without_the_host(monkeypatch):
    monkeypatch.delenv("LT_SIDECAR_URL", raising=False)
    assert gguf_control.enabled() is False
    with pytest.raises(RuntimeError, match="desktop host"):
        gguf_control.snapshot()


def test_snapshot_forwards_the_registry(sidecar):
    assert gguf_control.enabled() is True
    data = gguf_control.snapshot()
    assert data["enabled"] is True
    assert data["registry"][0]["file"].endswith(".gguf")
    assert data["llama"]["installed"] is True


def test_download_start_and_stop_are_forwarded(sidecar):
    assert gguf_control.download("qwen2.5-0.5b-instruct-q4km")["status"] == "running"
    assert gguf_control.stop_download("qwen2.5-0.5b-instruct-q4km")["stopped"] is True
    posts = [call for call in _StubSidecar.calls if call[0] == "POST"]
    assert posts[0] == ("POST", "/api/models/download",
                        {"id": "qwen2.5-0.5b-instruct-q4km"})


def test_start_passes_the_context_and_gpu_layers(sidecar):
    result = gguf_control.start("Qwen2.5-0.5B-Instruct-Q4_K_M.gguf",
                                gpu_layers=0, context=4096)
    assert result["ready"] is True
    start = [call for call in _StubSidecar.calls if call[1] == "/api/llamacpp/start"][0]
    assert start[2] == {"file": "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf",
                        "gpu_layers": 0, "context": 4096}
    assert gguf_control.stop()["running"] is False


def test_delete_quotes_the_file_name(sidecar):
    gguf_control.delete("My Model Q4_K_M.gguf")
    deletes = [call for call in _StubSidecar.calls if call[0] == "DELETE"]
    assert deletes[0][1] == "/api/models/My%20Model%20Q4_K_M.gguf"


def test_errors_from_the_host_become_readable_messages(sidecar):
    with pytest.raises(RuntimeError, match="model not found"):
        gguf_control._request("GET", "/api/models/unknown")


def test_missing_arguments_are_rejected(client=None):
    with pytest.raises(ValueError):
        gguf_control.delete("")
    with pytest.raises(ValueError):
        gguf_control.start("")
