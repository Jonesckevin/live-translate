"""Local WebLLM model hosting: host snapshot, env wiring and manual downloader."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from host import config, control, env, portable, webllm_models  # noqa: E402


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_TRANSLATE_ROOT", str(tmp_path))
    monkeypatch.setenv("LIVE_TRANSLATE_DATA_DIR", str(tmp_path / "data"))
    portable.ensure_dirs()
    config.reset()
    yield tmp_path
    config.reset()


def _make_local_model(model_id: str, *, manifest: dict | None = None) -> Path:
    folder = portable.webllm_models_dir() / model_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mlc-chat-config.json").write_text("{}", encoding="utf-8")
    (folder / "tensor-cache.json").write_text("{}", encoding="utf-8")
    (folder / "model_lib.wasm").write_bytes(b"\x00asm")
    if manifest is not None:
        (folder / "webllm-model.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


def test_service_env_points_at_the_models_folder(data_dir):
    built = env.build_service_env()
    assert built["WEBLLM_MODEL_DIR"] == str(portable.webllm_models_dir())
    assert portable.webllm_models_dir().is_dir()


def test_host_snapshot_merges_local_webllm_models(data_dir):
    _make_local_model("Custom-Local-Translator-MLC",
                      manifest={"label": "Custom Local Translator", "size_gb": 1.0})
    _make_local_model("Index-Translate-2B-q4f16_1-MLC", manifest={})
    _make_local_model("Qwen2.5-3B-Instruct-q4f16_1-MLC", manifest={})

    snapshot = control._webllm_snapshot()
    by_id = {entry["id"]: entry for entry in snapshot["models"]}

    assert snapshot["models_dir"] == str(portable.webllm_models_dir())
    custom = by_id["Custom-Local-Translator-MLC"]
    assert custom["local"] is True
    assert custom["label"] == "Custom Local Translator"
    # A local copy of a shipped model keeps its shipped label/note.
    for model_id, label in (
        ("Index-Translate-2B-q4f16_1-MLC", "Index-Translate 2B (translation)"),
        ("Qwen2.5-3B-Instruct-q4f16_1-MLC", "Qwen2.5 3B Instruct"),
    ):
        entry = by_id[model_id]
        assert entry["local"] is True
        assert entry["label"] == label
    assert by_id["Qwen2.5-3B-Instruct-q4f16_1-MLC"]["model"].endswith(
        "/Qwen2.5-3B-Instruct-q4f16_1-MLC/resolve/main/")


def test_host_scan_reports_manifest_metadata(data_dir):
    _make_local_model("Hy-MT2-1.8B-q4f16_1-MLC",
                      manifest={"label": "Hy-MT2 1.8B", "note": "translator",
                                "model_lib": "model_lib.wasm"})
    found = webllm_models.scan()
    assert [info["id"] for info in found] == ["Hy-MT2-1.8B-q4f16_1-MLC"]
    assert found[0]["label"] == "Hy-MT2 1.8B"


# -- downloader -------------------------------------------------------------
def _load_fetcher():
    path = REPO_ROOT / "host" / "packaging" / "fetch_webllm_model.py"
    spec = importlib.util.spec_from_file_location("fetch_webllm_model_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FileServer(BaseHTTPRequestHandler):
    files: dict[str, bytes] = {}
    hits: list[str] = []

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        type(self).hits.append(path)
        data = type(self).files.get(path)
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # noqa: D102 - silence test server
        pass


@pytest.fixture()
def file_server():
    server = HTTPServer(("127.0.0.1", 0), _FileServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _FileServer.hits = []
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_downloader_fetches_weights_and_wasm_and_writes_manifest(file_server, tmp_path):
    _FileServer.files = {
        "/repo/resolve/main/mlc-chat-config.json":
            json.dumps({"tokenizer_files": ["tokenizer.json", "vocab.json"]}).encode(),
        "/repo/resolve/main/tensor-cache.json":
            json.dumps({"records": [{"dataPath": "params_shard_0.bin", "nbytes": 4}]}).encode(),
        "/repo/resolve/main/tokenizer.json": b"tokenizer",
        "/repo/resolve/main/vocab.json": b"vocab",
        "/repo/resolve/main/params_shard_0.bin": b"ABCD",
        "/libs/model-webgpu.wasm": b"\x00asm",
    }
    fetcher = _load_fetcher()
    model = {
        "id": "Tiny-MLC",
        "label": "Tiny model",
        "model": f"{file_server}/repo",
        "model_lib": f"{file_server}/libs/model-webgpu.wasm",
    }

    folder = fetcher.download(model, tmp_path)

    assert (folder / "params_shard_0.bin").read_bytes() == b"ABCD"
    assert (folder / "tokenizer.json").read_bytes() == b"tokenizer"
    assert (folder / "model_lib.wasm").read_bytes() == b"\x00asm"
    manifest = json.loads((folder / "webllm-model.json").read_text(encoding="utf-8"))
    assert manifest["id"] == "Tiny-MLC"
    assert manifest["label"] == "Tiny model"
    assert manifest["model_lib"] == "model_lib.wasm"
    assert manifest["tensor_cache"] == "tensor-cache.json"
    assert manifest["upstream"]["model"].endswith("/repo")
    assert {item["path"] for item in manifest["files"]} == {
        "mlc-chat-config.json", "tensor-cache.json", "tokenizer.json",
        "vocab.json", "params_shard_0.bin", "model_lib.wasm",
    }

    # Re-running skips files that are already complete.
    _FileServer.hits = []
    fetcher.download(model, tmp_path)
    assert "/repo/resolve/main/params_shard_0.bin" not in _FileServer.hits
    assert "/libs/model-webgpu.wasm" not in _FileServer.hits


def test_downloader_follows_a_model_manifest(file_server, tmp_path):
    _FileServer.files = {
        "/mrepo/resolve/main/mlc-model-manifest.json": json.dumps({
            "chat_config": "chat-custom.json",
            "weights": {"manifest": "tensor-custom.json"},
        }).encode(),
        "/mrepo/resolve/main/chat-custom.json":
            json.dumps({"tokenizer_files": ["tokenizer.json"]}).encode(),
        "/mrepo/resolve/main/tensor-custom.json":
            json.dumps({"records": [{"dataPath": "shard.bin", "nbytes": 2}]}).encode(),
        "/mrepo/resolve/main/tokenizer.json": b"tok",
        "/mrepo/resolve/main/shard.bin": b"XY",
        "/libs/model-webgpu.wasm": b"\x00asm",
    }
    fetcher = _load_fetcher()
    model = {
        "id": "Manifest-MLC",
        "model": f"{file_server}/mrepo",
        "model_lib": f"{file_server}/libs/model-webgpu.wasm",
        "model_manifest": "mlc-model-manifest.json",
    }

    folder = fetcher.download(model, tmp_path)

    manifest = json.loads((folder / "webllm-model.json").read_text(encoding="utf-8"))
    assert manifest["model_manifest"] == "mlc-model-manifest.json"
    assert manifest["tensor_cache"] == "tensor-custom.json"
    assert (folder / "chat-custom.json").is_file()
    assert (folder / "shard.bin").read_bytes() == b"XY"


def test_cli_url_mode_prints_urls_for_manual_download(file_server, tmp_path, capsys):
    _FileServer.files = {
        "/repo/resolve/main/mlc-chat-config.json":
            json.dumps({"tokenizer_files": ["tokenizer.json"]}).encode(),
        "/repo/resolve/main/tensor-cache.json":
            json.dumps({"records": [{"dataPath": "params_shard_0.bin", "nbytes": 4}]}).encode(),
        "/repo/resolve/main/tokenizer.json": b"tokenizer",
        "/repo/resolve/main/params_shard_0.bin": b"ABCD",
    }
    fetcher = _load_fetcher()
    code = fetcher.main([
        "--url", f"{file_server}/repo",
        "--model-lib", f"{file_server}/libs/model-webgpu.wasm",
        "--out", str(tmp_path),
        "--print-urls",
    ])

    assert code == 0
    printed = capsys.readouterr().out
    assert "/repo/resolve/main/params_shard_0.bin" in printed
    assert "/libs/model-webgpu.wasm" in printed
    assert not (tmp_path / "repo").exists()


def test_runtime_prebuilt_urls_are_extracted_from_the_bundle():
    if not REPO_ROOT.joinpath("App", "static", "vendor", "webllm", "web-llm.js").is_file():
        pytest.skip("vendored WebLLM runtime is not present")

    fetcher = _load_fetcher()
    prebuilt = fetcher.runtime_prebuilt(fetcher.DEFAULT_RUNTIME)
    entry = prebuilt["Qwen2.5-3B-Instruct-q4f16_1-MLC"]
    assert entry["model"] == "https://huggingface.co/mlc-ai/Qwen2.5-3B-Instruct-q4f16_1-MLC"
    assert entry["model_lib"].endswith("Qwen2.5-3B-Instruct-q4f16_1_cs1k-webgpu.wasm")
