"""Local Ollama control for the app UI.

The app already knows how to *talk* to Ollama; this module adds the three things
the UI needs to offer a working local backend without leaving the page:

* which models are recommended (the catalog in ``config.json``),
* downloading one with progress, and
* starting the backend and loading the chosen model into memory.

Process supervision for the packaged app lives in ``host/engines.py``, but the
app runs as its own process, so it cannot call into that object. It therefore
starts ``ollama serve`` itself when it is allowed to (``OLLAMA_MANAGE_ENABLED``),
and otherwise reports what is missing instead of pretending.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

import requests

from llm_manager import OLLAMA_HOST

logger = logging.getLogger(__name__)

#: Long-lived model handle, so "start with model" does not unload on idle.
KEEP_ALIVE = "30m"
START_TIMEOUT = 45.0

_lock = threading.Lock()
_pull: dict[str, Any] = {"state": "idle", "model": "", "line": "", "error": "",
                         "percent": 0, "received": 0, "total": 0}


def _env_true(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _device_env() -> dict[str, str]:
    """CPU/GPU policy chosen on the host page (``LT_OLLAMA_DEVICE``)."""
    device = os.environ.get("LT_OLLAMA_DEVICE", "auto").strip().lower()
    if device == "cpu":
        return {
            "OLLAMA_NUM_GPU": "0",
            "CUDA_VISIBLE_DEVICES": "-1",
            "HIP_VISIBLE_DEVICES": "-1",
            "ROCR_VISIBLE_DEVICES": "-1",
        }
    return {}


def base_url() -> str:
    """The Ollama endpoint the app itself uses."""
    url = (OLLAMA_HOST or "").strip().rstrip("/")
    if not url:
        url = "http://127.0.0.1:11434"
    if "://" not in url:
        url = "http://" + url
    return url


def manage_enabled() -> bool:
    """Whether this deployment may start/pull models at all."""
    return _env_true("OLLAMA_MANAGE_ENABLED", False)


def catalog() -> list[dict[str, Any]]:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    override = os.environ.get("LIVE_TRANSLATE_CONFIG", "").strip()
    if override and os.path.isfile(override):
        path = override
    try:
        with open(path, "r", encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, ValueError):
        return []
    entries = (document.get("llm", {}).get("providers", {})
               .get("ollama", {}).get("models"))
    return [e for e in (entries or []) if isinstance(e, dict) and e.get("name")]


def list_models(timeout: float = 3.0) -> list[dict[str, Any]]:
    response = requests.get(f"{base_url()}/api/tags", timeout=timeout)
    response.raise_for_status()
    data = response.json() or {}
    models = []
    for item in data.get("models") or []:
        models.append({
            "name": str(item.get("name") or item.get("model") or ""),
            "size_gb": round((item.get("size") or 0) / 1e9, 2),
        })
    models.sort(key=lambda m: m["name"])
    return models


def _installed_entries(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def normalized(name: str) -> str:
        return name[:-len(":latest")] if name.endswith(":latest") else name

    installed = {normalized(m["name"]) for m in models}
    annotated = []
    for entry in catalog():
        annotated.append({**entry, "installed": normalized(str(entry["name"])) in installed})
    return annotated


def status() -> dict[str, Any]:
    payload: dict[str, Any] = {
        "url": base_url(),
        "manage": manage_enabled(),
        "device": os.environ.get("LT_OLLAMA_DEVICE", "auto"),
        "running": False,
        "installed": bool(find_binary()),
        "models": [],
        "catalog": [],
        "error": "",
    }
    try:
        payload["models"] = list_models()
        payload["running"] = True
    except requests.RequestException as exc:
        payload["error"] = f"Ollama is not answering on {base_url()} ({exc.__class__.__name__})."
    payload["catalog"] = _installed_entries(payload["models"])
    if not payload["running"]:
        payload["can_start"] = payload["installed"] and payload["manage"]
    else:
        payload["can_start"] = False
    return payload


# ---------------------------------------------------------------- processes
def find_binary() -> str | None:
    """``ollama`` executable: explicit path, portable ``bin/``, then PATH."""
    override = os.environ.get("OLLAMA_EXE", "").strip()
    if override and os.path.isfile(override):
        return override
    exe = "ollama.exe" if os.name == "nt" else "ollama"
    bin_dir = os.environ.get("LT_BIN_DIR", "").strip()
    if bin_dir:
        for candidate in (os.path.join(bin_dir, exe),
                          os.path.join(bin_dir, "ollama", exe)):
            if os.path.isfile(candidate):
                return candidate
    found = shutil.which("ollama")
    if found:
        return found
    if os.name == "nt":
        for candidate in (
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama",
                         "ollama.exe"),
            r"C:\Program Files\Ollama\ollama.exe",
        ):
            if candidate and os.path.isfile(candidate):
                return candidate
    return None


def start_server(timeout: float = START_TIMEOUT) -> dict[str, Any]:
    """Start ``ollama serve`` when needed and wait until it answers."""
    if _reachable():
        return status()
    if not manage_enabled():
        raise RuntimeError(
            "This deployment cannot start Ollama. Run Ollama yourself, or use the "
            "desktop app, which manages it."
        )
    binary = find_binary()
    if not binary:
        raise RuntimeError(
            "Ollama is not installed. Install it from https://ollama.com/download "
            "(or put ollama.exe in the app's bin folder)."
        )

    env = dict(os.environ)
    env["OLLAMA_HOST"] = base_url().split("://", 1)[-1]
    # Same accelerator policy as the host page, so a backend started from the
    # app is not unexpectedly CPU-only (or unexpectedly on the GPU).
    env.update(_device_env())
    models_dir = os.environ.get("LT_OLLAMA_MODELS", "").strip()
    if models_dir:
        try:
            os.makedirs(models_dir, exist_ok=True)
            env["OLLAMA_MODELS"] = models_dir
        except OSError:
            pass

    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    logger.info("Starting Ollama: %s serve", binary)
    subprocess.Popen(
        [binary, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
        env=env,
        close_fds=True,
    )

    deadline = time.time() + timeout
    while time.time() < deadline:
        if _reachable():
            return status()
        time.sleep(0.4)
    raise RuntimeError("Ollama did not answer in time; check the host log.")


def _reachable(timeout: float = 2.0) -> bool:
    try:
        return requests.get(f"{base_url()}/api/tags", timeout=timeout).ok
    except requests.RequestException:
        return False


# ------------------------------------------------------------------- models
def pull_state() -> dict[str, Any]:
    with _lock:
        return dict(_pull)


def pull(model: str) -> dict[str, Any]:
    """Download *model* in the background; poll :func:`pull_state` for progress."""
    name = (model or "").strip()
    if not name:
        raise ValueError("a model name is required")
    if not manage_enabled():
        raise RuntimeError("Downloading models is disabled in this deployment.")
    if not _reachable():
        start_server()
    with _lock:
        if _pull["state"] == "running":
            return dict(_pull)
        _pull.update({"state": "running", "model": name, "line": "starting",
                      "error": "", "percent": 0, "received": 0, "total": 0})
    threading.Thread(target=_pull_worker, args=(name,), daemon=True,
                     name="ollama-pull").start()
    return pull_state()


def _pull_worker(model: str) -> None:
    try:
        with requests.post(f"{base_url()}/api/pull",
                           json={"name": model, "stream": True},
                           stream=True, timeout=(10, 3600)) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("error"):
                    raise RuntimeError(str(event["error"]))
                completed = event.get("completed") or 0
                total = event.get("total") or 0
                with _lock:
                    _pull["line"] = str(event.get("status") or "")
                    _pull["percent"] = int(completed * 100 / total) if total else None
                    _pull["received"] = int(completed)
                    _pull["total"] = int(total)
    except Exception as exc:  # noqa: BLE001 - shown in the UI
        with _lock:
            _pull.update({"state": "error", "error": str(exc)})
        return
    with _lock:
        _pull.update({"state": "done", "percent": 100, "line": "success"})


def warm(model: str, timeout: float = 600.0) -> dict[str, Any]:
    """Load *model* into memory so the first translation is not the slow one."""
    name = (model or "").strip()
    if not name:
        raise ValueError("a model name is required")
    response = requests.post(
        f"{base_url()}/api/generate",
        json={"model": name, "prompt": "", "stream": False, "keep_alive": KEEP_ALIVE},
        timeout=timeout,
    )
    response.raise_for_status()
    return {"model": name, "loaded": True, "keep_alive": KEEP_ALIVE}


def remove(model: str) -> dict[str, Any]:
    name = (model or "").strip()
    if not name:
        raise ValueError("a model name is required")
    if not manage_enabled():
        raise RuntimeError("Removing models is disabled in this deployment.")
    response = requests.delete(f"{base_url()}/api/delete", json={"model": name},
                               timeout=30)
    if response.status_code == 404:
        raise ValueError(f"{name} is not installed")
    response.raise_for_status()
    return {"removed": name}


def is_installed(model: str) -> bool:
    want = (model or "").strip()
    if not want:
        return False
    try:
        return any(m["name"] == want for m in list_models())
    except requests.RequestException:
        return False
