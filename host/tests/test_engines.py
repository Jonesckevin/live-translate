"""Local engine wiring: the Ollama catalog, its model store and the WebLLM list."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from host import config, engines, portable  # noqa: E402


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_TRANSLATE_ROOT", str(tmp_path))
    monkeypatch.setenv("LIVE_TRANSLATE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("OLLAMA_MODELS", raising=False)
    portable.ensure_dirs()
    config.reset()
    yield tmp_path
    config.reset()


# -- curated catalog --------------------------------------------------------
def test_catalog_offers_multilingual_translation_models():
    names = {entry["name"] for entry in engines.catalog()}
    # aya is the reason the catalog exists: broad coverage beyond English.
    assert "aya:8b" in names
    assert "translategemma:4b" in names
    assert len(names) >= 10


def test_catalog_entries_carry_what_the_page_shows():
    for entry in engines.catalog():
        assert entry["name"] and entry["label"]
        assert isinstance(entry["size_gb"], (int, float))
        assert entry["note"]


def test_annotate_matches_tags_without_the_latest_suffix():
    installed = [{"name": "tinyllama:latest"}, {"name": "qwen2.5:7b"}]
    annotated = {entry["name"]: entry["installed"]
                 for entry in engines._annotate(installed)}
    assert annotated["tinyllama:latest"] is True
    # qwen2.5:7b is installed, so the 3b tag must not be marked as well.
    assert annotated["qwen2.5:7b"] is True
    assert annotated["qwen2.5:3b"] is False
    assert annotated["aya:8b"] is False


# -- model store ------------------------------------------------------------
def test_models_stay_inside_the_portable_folder_by_default(data_dir):
    path = engines.models_path(config.all())
    assert path == portable.data_dir() / "ollama" / "models"


def test_store_can_point_at_ollamas_own_folder(data_dir):
    config.update({"ollama_store": "system"})
    assert engines.models_path(config.all()) == Path.home() / ".ollama" / "models"


def test_explicit_ollama_models_wins(data_dir, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODELS", str(data_dir / "elsewhere"))
    assert engines.models_path(config.all()) == data_dir / "elsewhere"


# -- status ---------------------------------------------------------------
def test_status_reports_a_missing_install_without_raising(data_dir, monkeypatch):
    monkeypatch.setattr(engines, "find_ollama", lambda: None)
    monkeypatch.setattr(engines, "_is_running", lambda *_a, **_k: False)
    status = engines.OllamaEngine().status()
    assert status["installed"] is False
    assert status["running"] is False
    assert "ollama.com/download" in status["error"]
    # The catalog is still offered, so the page can explain what could be installed.
    assert any(entry["name"] == "aya:8b" for entry in status["catalog"])
    assert str(portable.data_dir() / "ollama" / "models") == status["models_dir"]


def test_start_refuses_when_ollama_is_not_installed(data_dir, monkeypatch):
    monkeypatch.setattr(engines, "find_ollama", lambda: None)
    with pytest.raises(RuntimeError, match="not installed"):
        engines.OllamaEngine().start(timeout=0.1)


def test_portable_copy_in_bin_wins_over_the_system_install(data_dir, monkeypatch):
    monkeypatch.delenv("OLLAMA_EXE", raising=False)
    monkeypatch.setattr(engines.shutil, "which", lambda _name: r"C:\Program Files\Ollama\ollama.exe")
    local = portable.bin_dir() / ("ollama.exe" if _is_windows() else "ollama")
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(b"stub")
    assert engines.find_ollama() == str(local)


def test_app_gets_a_full_ollama_url(data_dir):
    # requests raises "No scheme supplied" for a bare host:port, so the value the
    # app receives must keep http://.
    full = engines.ollama_env("http://127.0.0.1:11434")
    assert full["OLLAMA_HOST"] == "http://127.0.0.1:11434"
    assert full["OLLAMA_MANAGE_ENABLED"] == "1"
    # The portable binary/model folders are handed to the app's Local Ollama panel.
    assert full["LT_BIN_DIR"] == str(portable.bin_dir())
    assert engines.ollama_env("127.0.0.1:11500/")["OLLAMA_HOST"] == "http://127.0.0.1:11500"
    assert engines.ollama_env("") == {}
    # A deployment that must not start the backend leaves management out.
    assert "OLLAMA_MANAGE_ENABLED" not in engines.ollama_env("http://x:1", manage=False)
    assert engines.ollama_env("http://x:1", models_dir=Path("d"))["LT_OLLAMA_MODELS"] == "d"


def test_service_environment_carries_the_ollama_url(data_dir, monkeypatch):
    from host import env as env_module

    built = env_module.build_service_env(
        extra=engines.ollama_env("http://127.0.0.1:11434"))
    assert built["OLLAMA_HOST"].startswith("http://")


def test_engine_device_choice_maps_to_ollama_variables(data_dir):
    cpu = engines.device_env("cpu")
    assert cpu["OLLAMA_NUM_GPU"] == "0"
    # Hiding the accelerators is what actually keeps Ollama off the GPU.
    assert cpu["CUDA_VISIBLE_DEVICES"] == "-1"
    assert cpu["HIP_VISIBLE_DEVICES"] == "-1"
    # Auto and GPU rely on Ollama's own detection.
    assert engines.device_env("auto") == {}
    assert engines.device_env("gpu") == {}
    assert engines.device_env("nonsense") == {}


def test_engine_keeps_a_valid_device(data_dir, monkeypatch):
    monkeypatch.setattr(engines, "find_ollama", lambda: None)
    engine = engines.OllamaEngine(device="cpu")
    assert engine.status()["device"] == "cpu"
    engine.set_device("bogus")
    assert engine.device == "auto"


def test_gpu_detection_returns_a_list():
    assert isinstance(engines.detect_gpus(), list)


def test_gguf_catalog_is_complete_and_unique():
    models = json.loads((REPO_ROOT / "host" / "models.json").read_text(encoding="utf-8"))
    entries = models["models"]
    assert len(entries) >= 12, "the GGUF catalog should offer a real choice"
    ids = [entry["id"] for entry in entries]
    files = [entry["file"] for entry in entries]
    assert len(ids) == len(set(ids)), "duplicate model ids"
    assert len(files) == len(set(files)), "two entries would share a file"
    for entry in entries:
        assert entry["repo"] and entry["file"].endswith(".gguf")
        assert isinstance(entry["approx_gb"], (int, float)) and entry["approx_gb"] > 0
        assert entry["note"].strip()
    # Translation-specialised and Japanese options are the reason for the list.
    assert any("translategemma" in entry["id"] for entry in entries)
    assert any("jpn" in entry["id"] for entry in entries)


class _FakeProc:
    def poll(self):
        return None


def test_restart_leaves_a_foreign_instance_alone(data_dir, monkeypatch):
    engine = engines.OllamaEngine()
    monkeypatch.setattr(engines, "_is_running", lambda *_a, **_k: True)
    result = engine.restart(timeout=0.1)
    assert result["restarted"] is False
    assert "outside Live Translate" in result["note"]


def test_restart_replaces_a_process_we_started(data_dir, monkeypatch):
    engine = engines.OllamaEngine()
    engine._proc = _FakeProc()
    calls = []
    monkeypatch.setattr(engines.OllamaEngine, "stop",
                        lambda self: calls.append("stop") or {})
    monkeypatch.setattr(engines.OllamaEngine, "start",
                        lambda self, timeout=40: calls.append("start") or {"running": True})
    result = engine.restart()
    assert result["restarted"] is True
    assert calls == ["stop", "start"]


def test_app_gets_the_device_policy(data_dir):
    env = engines.ollama_env("http://127.0.0.1:11434", device="cpu")
    assert env["LT_OLLAMA_DEVICE"] == "cpu"
    # The default is explicit ("auto"), so a backend started from the app uses
    # the same policy the host page shows.
    assert engines.ollama_env("http://x:1")["LT_OLLAMA_DEVICE"] == "auto"


# -- in-browser (WebLLM) ----------------------------------------------------
def _app_config() -> dict:
    return json.loads((REPO_ROOT / "App" / "config.json").read_text(encoding="utf-8"))


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def test_webllm_is_a_client_side_provider_without_a_key():
    provider = _app_config()["llm"]["providers"]["webllm"]
    assert provider["client_side"] is True
    assert provider["requires_key"] is False
    assert provider["default_model"] in {m["id"] for m in provider["models"]}


def test_webllm_catalog_only_lists_models_the_bundled_runtime_ships():
    runtime = REPO_ROOT / "App" / "static" / "vendor" / "webllm" / "web-llm.js"
    if not runtime.is_file():
        pytest.skip("vendored WebLLM runtime is not present")
    bundle = runtime.read_text(encoding="utf-8", errors="replace")
    models = _app_config()["llm"]["providers"]["webllm"]["models"]
    # Community MLC builds carry their own model/model_lib URLs in the catalog;
    # the frontend appends them to the runtime's prebuilt model list. Everything
    # else still has to be shipped by the bundled runtime.
    custom = {m["id"]: m for m in models if m.get("model") and m.get("model_lib")}
    assert {
        "Index-Translate-2B-q4f16_1-MLC",
        "Hy-MT2-1.8B-q4f16_1-MLC",
        "Hy-MT2-7B-q4f16_1-MLC",
        "Index-Translate-9B-q4f16_1-MLC",
    } <= set(custom)
    for entry in custom.values():
        assert entry["model"].startswith("https://")
        assert entry["model_lib"].startswith("https://")
    ids = [m["id"] for m in models if m["id"] not in custom]
    missing = [model for model in ids if f'"{model}"' not in bundle]
    assert missing == [], f"not shipped by the runtime: {missing}"
