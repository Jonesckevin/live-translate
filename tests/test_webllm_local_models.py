"""Locally hosted WebLLM models: scanning, catalogue merge and serving route."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import webllm_models  # noqa: E402


def _make_model(root: Path, model_id: str, *, manifest: dict | None = None,
                wasm_path: str | None = "model_lib.wasm") -> Path:
    folder = root / model_id
    folder.mkdir(parents=True)
    (folder / "mlc-chat-config.json").write_text("{}", encoding="utf-8")
    (folder / "tensor-cache.json").write_text("{}", encoding="utf-8")
    (folder / "params_shard_0.bin").write_bytes(b"\x00" * 32)
    if wasm_path:
        target = folder / wasm_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x00asm")
    if manifest is not None:
        (folder / "webllm-model.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


@pytest.fixture()
def models_root(tmp_path, monkeypatch):
    root = tmp_path / "webllm-models"
    monkeypatch.setenv("WEBLLM_MODEL_DIR", str(root))
    return root


def test_scan_lists_only_complete_model_folders_and_finds_wasm(models_root):
    _make_model(models_root, "Index-Translate-2B-q4f16_1-MLC",
                manifest={"label": "Index-Translate 2B", "note": "translator",
                          "size_gb": 1.0, "model_lib": "model_lib.wasm",
                          "files": [{"path": "params_shard_0.bin", "size": 32}]})
    # No wasm: unusable and must not be listed.
    _make_model(models_root, "Incomplete-MLC", wasm_path=None)
    # Missing mlc-chat-config.json: not a model folder.
    (models_root / "Empty-MLC").mkdir(parents=True)
    # Raw repo folder without our manifest, wasm in libs/.
    _make_model(models_root, "Raw-MLC", wasm_path="libs/raw-webgpu.wasm")

    found = {info["id"]: info for info in webllm_models.scan()}

    assert set(found) == {"Index-Translate-2B-q4f16_1-MLC", "Raw-MLC"}
    assert found["Index-Translate-2B-q4f16_1-MLC"]["label"] == "Index-Translate 2B"
    assert found["Index-Translate-2B-q4f16_1-MLC"]["model_lib"] == "model_lib.wasm"
    assert found["Raw-MLC"]["model_lib"] == "libs/raw-webgpu.wasm"


def test_merge_catalog_overrides_shipped_urls_and_appends_local_models(models_root):
    _make_model(models_root, "Qwen2.5-3B-Instruct-q4f16_1-MLC",
                manifest={"label": "Qwen local", "note": "local note"})
    _make_model(models_root, "Index-Translate-2B-q4f16_1-MLC",
                manifest={"label": "Index-Translate 2B", "size_gb": 1.0})
    shipped = [
        {"id": "Qwen2.5-3B-Instruct-q4f16_1-MLC", "label": "Qwen2.5 3B",
         "note": "Recommended baseline.", "size_gb": 2.1},
        {"id": "Llama-3.2-1B-Instruct-q4f16_1-MLC", "label": "Llama", "size_gb": 0.9},
    ]

    merged = webllm_models.merge_catalog(shipped)

    by_id = {entry["id"]: entry for entry in merged}
    assert [entry["id"] for entry in merged] == [
        "Qwen2.5-3B-Instruct-q4f16_1-MLC",
        "Llama-3.2-1B-Instruct-q4f16_1-MLC",
        "Index-Translate-2B-q4f16_1-MLC",
    ]
    qwen = by_id["Qwen2.5-3B-Instruct-q4f16_1-MLC"]
    assert qwen["label"] == "Qwen2.5 3B"
    assert qwen["local"] is True
    assert qwen["model"] == "/webllm-models/Qwen2.5-3B-Instruct-q4f16_1-MLC/resolve/main/"
    assert qwen["model_lib"] == "/webllm-models/Qwen2.5-3B-Instruct-q4f16_1-MLC/model_lib.wasm"
    assert "Local copy served by this host" in qwen["note"]
    # The shipped model without a local copy is untouched.
    assert "local" not in by_id["Llama-3.2-1B-Instruct-q4f16_1-MLC"]
    # A model not in the shipped catalog is appended.
    assert by_id["Index-Translate-2B-q4f16_1-MLC"]["local"] is True


def test_resolve_request_maps_urls_and_blocks_traversal(models_root):
    folder = _make_model(models_root, "Qwen-MLC")
    secret = models_root.parent / "secret.txt"
    secret.write_text("do not serve", encoding="utf-8")

    resolved = webllm_models.resolve_request("Qwen-MLC/resolve/main/params_shard_0.bin")
    assert resolved is not None and resolved[2] == folder / "params_shard_0.bin"
    resolved = webllm_models.resolve_request("Qwen-MLC/model_lib.wasm")
    assert resolved is not None and resolved[2] == folder / "model_lib.wasm"

    assert webllm_models.resolve_request("Qwen-MLC/resolve/main/../secret.txt") is None
    assert webllm_models.resolve_request("../secret.txt") is None
    assert webllm_models.resolve_request("Qwen-MLC/resolve/main/missing.bin") is None


@pytest.fixture()
def client(monkeypatch, models_root):
    import app as app_module

    monkeypatch.setattr(app_module, "ALLOW_AUTH", False)
    # Avoid probing a LibreTranslate instance during the config request.
    monkeypatch.setattr(app_module, "get_supported_language_codes", lambda: set())
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


def test_route_serves_model_files_with_wasm_content_type(client, models_root):
    _make_model(models_root, "Qwen-MLC")

    response = client.get("/webllm-models/Qwen-MLC/resolve/main/mlc-chat-config.json")
    assert response.status_code == 200
    assert response.get_data() == b"{}"

    response = client.get("/webllm-models/Qwen-MLC/model_lib.wasm")
    assert response.status_code == 200
    assert response.mimetype == "application/wasm"
    assert response.get_data().startswith(b"\x00asm")

    assert client.get("/webllm-models/Qwen-MLC/resolve/main/missing.bin").status_code == 404
    assert client.get("/webllm-models/Unknown-MLC/resolve/main/mlc-chat-config.json").status_code == 404


def test_model_route_is_reachable_with_required_auth(monkeypatch, models_root):
    import app as app_module

    _make_model(models_root, "Qwen-MLC")
    monkeypatch.setattr(app_module, "ALLOW_AUTH", True)
    monkeypatch.setattr(app_module, "REQUIRE_AUTH", True)
    monkeypatch.setattr(app_module, "get_supported_language_codes", lambda: set())
    app_module.app.config["TESTING"] = True
    client = app_module.app.test_client()

    # WebLLM's fetch() calls cannot send an Authorization header.
    response = client.get("/webllm-models/Qwen-MLC/resolve/main/mlc-chat-config.json")
    assert response.status_code == 200


def test_api_config_merges_local_webllm_models(client, models_root):
    _make_model(models_root, "Index-Translate-2B-q4f16_1-MLC",
                manifest={"label": "Index-Translate 2B", "size_gb": 1.0})

    payload = client.get("/api/config").get_json()
    models = payload["llm"]["providers"]["webllm"]["models"]
    local = next(m for m in models if m["id"] == "Index-Translate-2B-q4f16_1-MLC")
    assert local["local"] is True
    assert local["model"] == "/webllm-models/Index-Translate-2B-q4f16_1-MLC/resolve/main/"
    assert local["model_lib"] == "/webllm-models/Index-Translate-2B-q4f16_1-MLC/model_lib.wasm"
    # The shipped catalogue entries are still present.
    assert any(m["id"] == "Qwen2.5-3B-Instruct-q4f16_1-MLC" for m in models)
    # The global config document was not mutated by the merge.
    assert not any(m.get("local") for m in
                   __import__("app").config["llm"]["providers"]["webllm"]["models"])


def test_app_webllm_catalog_includes_dedicated_translators_and_matches_lt_v1():
    repo_root = Path(APP_DIR).resolve().parent
    app_config = json.loads((repo_root / "App" / "config.json").read_text(encoding="utf-8"))
    app_models = app_config["llm"]["providers"]["webllm"]["models"]

    dedicated = {
        "Index-Translate-2B-q4f16_1-MLC",
        "Hy-MT2-1.8B-q4f16_1-MLC",
        "Hy-MT2-7B-q4f16_1-MLC",
        "Index-Translate-9B-q4f16_1-MLC",
    }
    by_id = {m["id"]: m for m in app_models}
    assert dedicated <= set(by_id)
    for model_id in dedicated:
        entry = by_id[model_id]
        assert "translation" in entry.get("tags", [])
        assert entry["model"].startswith("https://")
        assert entry["model_lib"].startswith("https://")
        assert entry["overrides"]["context_window_size"] == 4096

    pages_config = repo_root / "lt-v1" / "static" / "pages-config.js"
    if not pages_config.is_file():
        pytest.skip("lt-v1 edition is not present in this checkout")
    raw = pages_config.read_text(encoding="utf-8")
    index = raw.find("window.LT_PAGES_CONFIG")
    body = raw[raw.find("=", index) + 1:].strip().rstrip(";").strip()
    lt_v1_models = json.loads(body)["llm"]["providers"]["webllm"]["models"]
    assert [m["id"] for m in app_models] == [m["id"] for m in lt_v1_models]
    assert app_models == lt_v1_models
