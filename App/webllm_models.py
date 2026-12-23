"""Locally hosted WebLLM models.

WebLLM normally downloads its weights from Hugging Face and the compiled wasm
library from the URLs baked into the runtime's model catalogue. On a machine
with no internet those files can be downloaded once elsewhere (see
``host/packaging/fetch_webllm_model.py``), copied into ``WEBLLM_MODEL_DIR`` and
served to connected browsers by this app.

Each model is a folder::

    <WEBLLM_MODEL_DIR>/
      <model-id>/
        mlc-chat-config.json
        tensor-cache.json
        params_shard_*.bin
        tokenizer.json
        model_lib.wasm
        webllm-model.json    (optional manifest written by the downloader)

The browser fetches model files from ``/webllm-models/<id>/resolve/main/<file>``
(the URL shape WebLLM builds from its ``model`` field) and the wasm library
from ``/webllm-models/<id>/model_lib.wasm``.

The module is pure stdlib so the desktop host can load it as well, to list the
same folders on its control page.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

MANIFEST_NAME = "webllm-model.json"
DEFAULT_MODEL_DIR = "/data/webllm-models"
RESOLVE_PREFIX = "resolve/main/"
MIME_TYPES = {
    ".wasm": "application/wasm",
    ".json": "application/json",
    ".bin": "application/octet-stream",
}

_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")


def model_root() -> Path:
    """Directory that holds locally hosted model folders."""
    return Path(os.environ.get("WEBLLM_MODEL_DIR") or DEFAULT_MODEL_DIR).expanduser()


def valid_model_id(model_id: str) -> bool:
    return bool(model_id) and model_id not in (".", "..") and bool(_MODEL_ID_RE.match(model_id))


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _safe_relative(folder: Path, name: str) -> Path | None:
    """Resolve ``name`` inside ``folder``; None when it escapes the folder."""
    if not name or name.startswith("/") or "\\" in name:
        return None
    candidate = (folder / name).resolve()
    try:
        if folder.resolve() not in candidate.parents:
            return None
    except OSError:
        return None
    return candidate


def _find_model_lib(folder: Path, manifest: dict[str, Any]) -> str | None:
    declared = manifest.get("model_lib")
    if isinstance(declared, str) and declared:
        candidate = _safe_relative(folder, declared)
        if candidate is not None and candidate.is_file():
            return Path(declared).as_posix()
    preferred = folder / "model_lib.wasm"
    if preferred.is_file():
        return preferred.name
    for pattern in ("libs/*.wasm", "*.wasm", "**/*.wasm"):
        for candidate in sorted(folder.glob(pattern)):
            if candidate.is_file():
                return candidate.relative_to(folder).as_posix()
    return None


def _model_size(folder: Path, manifest: dict[str, Any]) -> int:
    files = manifest.get("files")
    if isinstance(files, list) and files:
        total = 0
        for item in files:
            size = item.get("size") if isinstance(item, dict) else None
            if isinstance(size, (int, float)) and size > 0:
                total += int(size)
        if total:
            return total
    total_size = 0
    try:
        for path in folder.rglob("*"):
            if path.is_file():
                total_size += path.stat().st_size
    except OSError:
        return 0
    return total_size


def scan(root: Path | None = None) -> list[dict[str, Any]]:
    """Return metadata for each usable model folder under ``root``."""
    base = Path(root) if root is not None else model_root()
    try:
        if not base.is_dir():
            return []
        folders = sorted(base.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []

    found: list[dict[str, Any]] = []
    for folder in folders:
        if not folder.is_dir() or not valid_model_id(folder.name):
            continue
        manifest = _read_json(folder / MANIFEST_NAME)

        chat_name = manifest.get("chat_config")
        if not isinstance(chat_name, str) or not chat_name:
            chat_name = "mlc-chat-config.json"
        chat_path = _safe_relative(folder, chat_name)
        if chat_path is None or not chat_path.is_file():
            continue

        declared_manifest = manifest.get("model_manifest")
        if isinstance(declared_manifest, str) and declared_manifest:
            resolved_manifest = _safe_relative(folder, declared_manifest)
            if resolved_manifest is None or not resolved_manifest.is_file():
                continue

        tensor_name = manifest.get("tensor_cache")
        if not isinstance(tensor_name, str) or not tensor_name:
            tensor_name = "tensor-cache.json"
        tensor_path = _safe_relative(folder, tensor_name)
        if tensor_path is None or not tensor_path.is_file():
            continue

        model_lib = _find_model_lib(folder, manifest)
        if model_lib is None:
            continue

        total_bytes = _model_size(folder, manifest)
        size_gb = manifest.get("size_gb")
        if not isinstance(size_gb, (int, float)) or size_gb <= 0:
            size_gb = round(total_bytes / 1e9, 2) if total_bytes else 0

        info: dict[str, Any] = {
            "id": folder.name,
            "label": str(manifest.get("label") or folder.name),
            "note": str(manifest.get("note") or ""),
            "size_gb": float(size_gb or 0),
            "total_bytes": int(total_bytes),
            "model_lib": model_lib,
        }
        for key in ("model_manifest", "chat_config", "tensor_cache",
                    "vram_required_MB", "overrides", "tags"):
            if manifest.get(key):
                info[key] = manifest[key]
        found.append(info)
    return found


def catalog_entries(root: Path | None = None) -> list[dict[str, Any]]:
    """Catalogue entries for the local folders, pointing at this app's routes."""
    entries: list[dict[str, Any]] = []
    for info in scan(root):
        model_id = quote(info["id"], safe="")
        entry: dict[str, Any] = {
            "id": info["id"],
            "label": info["label"],
            "size_gb": info["size_gb"],
            "note": info["note"],
            "model": f"/webllm-models/{model_id}/{RESOLVE_PREFIX}",
            "model_lib": f"/webllm-models/{model_id}/{quote(info['model_lib'], safe='/')}",
            "local": True,
        }
        for key in ("model_manifest", "vram_required_MB", "overrides", "tags"):
            if info.get(key):
                entry[key] = info[key]
        entries.append(entry)
    return entries


def merge_catalog(models: list[dict[str, Any]] | None,
                  root: Path | None = None) -> list[dict[str, Any]]:
    """Apply local folders on top of the shipped catalogue.

    A local copy of a catalogue model keeps its label/note and overrides the
    remote ``model``/``model_lib`` URLs; a model that is not in the catalogue at
    all is appended so manually downloaded models still appear in Settings.
    """
    result = [dict(entry) for entry in (models or []) if isinstance(entry, dict)]
    index = {str(entry.get("id")): i for i, entry in enumerate(result) if entry.get("id")}

    for local in catalog_entries(root):
        position = index.get(local["id"])
        if position is None:
            result.append(local)
            index[local["id"]] = len(result) - 1
            continue
        merged = dict(result[position])
        for key in ("model", "model_lib", "model_manifest", "local"):
            if key in local:
                merged[key] = local[key]
        for key in ("label", "size_gb", "vram_required_MB", "overrides", "tags"):
            if not merged.get(key) and local.get(key):
                merged[key] = local[key]
        note = str(merged.get("note") or "").strip()
        suffix = "Local copy served by this host (no internet needed)."
        merged["note"] = note if suffix in note else f"{note} {suffix}".strip()
        result[position] = merged
    return result


def split_request(subpath: str) -> tuple[str, str] | None:
    """Split ``<model-id>/<rest>`` from a request path."""
    parts = (subpath or "").strip("/").split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    model_id, rest = parts
    if not valid_model_id(model_id):
        return None
    return model_id, rest


def _resolve_file(directory: Path, filename: str) -> Path | None:
    if not filename or filename.startswith("/") or "\\" in filename:
        return None
    candidate = (directory / filename).resolve()
    try:
        if directory not in candidate.parents:
            return None
        return candidate if candidate.is_file() else None
    except OSError:
        return None


def resolve_request(subpath: str, root: Path | None = None) -> tuple[Path, str, Path] | None:
    """Map ``<id>/resolve/main/<file>`` (or ``<id>/<file>``) to a file on disk."""
    parsed = split_request(subpath)
    if parsed is None:
        return None
    model_id, rest = parsed
    base = (Path(root) if root is not None else model_root()).resolve()
    directory = (base / model_id).resolve()
    try:
        if directory.parent != base or not directory.is_dir():
            return None
    except OSError:
        return None

    candidates = [rest]
    if rest.startswith(RESOLVE_PREFIX):
        stripped = rest[len(RESOLVE_PREFIX):]
        if stripped:
            candidates.insert(0, stripped)
    for name in candidates:
        path = _resolve_file(directory, name)
        if path is not None:
            return directory, name, path
    return None


def mimetype_for(path: Path | str) -> str | None:
    return MIME_TYPES.get(Path(path).suffix.lower())
