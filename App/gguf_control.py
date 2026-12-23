"""llama.cpp (GGUF) models, managed by the host and driven from the app.

Unlike Ollama, the host already owns this engine: ``host/sidecar.py`` exposes a
model registry, resumable downloads and a supervised ``llama-server``. The app
cannot call that API directly (different port, different origin), so this module
forwards a handful of requests server-to-server. One implementation of the
download logic, two UIs.
"""

from __future__ import annotations

import os
from typing import Any

import requests

REQUEST_TIMEOUT = 30.0
START_TIMEOUT = 240.0


def base_url() -> str:
    return (os.environ.get("LT_SIDECAR_URL") or "").strip().rstrip("/")


def enabled() -> bool:
    """Only the desktop host runs the model service."""
    return bool(base_url())


def _request(method: str, path: str, *, timeout: float = REQUEST_TIMEOUT,
             **kwargs: Any) -> Any:
    url = base_url()
    if not url:
        raise RuntimeError(
            "Managing llama.cpp models needs the desktop host; this deployment "
            "has no model service."
        )
    response = requests.request(method, f"{url}{path}", timeout=timeout, **kwargs)
    try:
        payload = response.json() if response.content else {}
    except ValueError:
        payload = {}
    if not response.ok:
        message = payload.get("error") if isinstance(payload, dict) else ""
        raise RuntimeError(message or f"HTTP {response.status_code}")
    return payload


def snapshot() -> dict[str, Any]:
    """Registry, local files, active downloads and llama-server status."""
    data = _request("GET", "/api/models")
    if not isinstance(data, dict):
        data = {}
    data["enabled"] = True
    return data


def download(model_id: str) -> dict[str, Any]:
    return _request("POST", "/api/models/download", json={"id": model_id})


def stop_download(model_id: str) -> dict[str, Any]:
    return _request("POST", "/api/models/download/stop", json={"id": model_id})


def delete(filename: str) -> dict[str, Any]:
    name = (filename or "").strip()
    if not name:
        raise ValueError("a file name is required")
    return _request("DELETE", f"/api/models/{requests.utils.quote(name)}")


def start(file: str, *, gpu_layers: int = 0, context: int = 8192) -> dict[str, Any]:
    name = (file or "").strip()
    if not name:
        raise ValueError("a model file is required")
    return _request(
        "POST", "/api/llamacpp/start",
        json={"file": name, "gpu_layers": int(gpu_layers), "context": int(context)},
        timeout=START_TIMEOUT,
    )


def stop() -> dict[str, Any]:
    return _request("POST", "/api/llamacpp/stop")
