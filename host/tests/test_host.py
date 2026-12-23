"""The host layer: certificates, settings, app config and the control API."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from host import appconfig, config, control, https, portable  # noqa: E402


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_TRANSLATE_ROOT", str(tmp_path))
    monkeypatch.setenv("LIVE_TRANSLATE_DATA_DIR", str(tmp_path / "data"))
    portable.ensure_dirs()
    config.reset()
    yield tmp_path
    config.reset()


# -- settings ---------------------------------------------------------------
def test_config_defaults_and_updates(data_dir):
    assert config.get("app_port") == 8443
    # 5000 is LibreTranslate's default and is frequently taken.
    assert config.get("app_port") != 5000
    assert config.get("tls") is True
    assert config.get("lan_enabled") is False

    config.update({"app_port": 9443, "left_lang": "ja"})
    assert config.get("app_port") == 9443
    assert json.loads(config.path().read_text(encoding="utf-8"))["left_lang"] == "ja"


def test_config_survives_a_corrupt_file(data_dir):
    config.path().write_text("{not json", encoding="utf-8")
    # Defaults are returned, and writing recovers the file.
    assert config.get("app_port") == 8443
    config.set("app_port", 9500)
    assert json.loads(config.path().read_text(encoding="utf-8"))["app_port"] == 9500


def test_qt_preferences_are_migrated_once(data_dir, monkeypatch):
    legacy = portable.data_dir() / "gui-preferences.json"
    legacy.write_text(json.dumps({
        "left_lang": "en", "right_lang": "ja", "lan_enabled": True,
        "provider": "lmstudio", "libretranslate_url": "http://127.0.0.1:5000",
    }), encoding="utf-8")

    result = config.migrate_from_gui_preferences()
    assert result is not None
    assert config.get("right_lang") == "ja"
    assert config.get("lan_enabled") is True
    assert config.get("migrated_from_qt") is True
    # A legacy key with no host equivalent is simply not carried over.
    assert "provider" not in config.all()


def test_migration_is_a_no_op_without_the_old_file(data_dir):
    assert config.migrate_from_gui_preferences() is None


# -- app config copy --------------------------------------------------------
def test_host_config_carries_the_language_pair(data_dir):
    config.update({"left_lang": "en", "right_lang": "ja"})
    path = appconfig.sync(config.all())
    assert path is not None and path.is_file()
    document = json.loads(path.read_text(encoding="utf-8"))
    translation = document["translation"]
    assert translation["default_source_language"] == "en"
    assert translation["default_target_language"] == "ja"
    # The shipped language list is preserved untouched.
    assert len(translation["available_languages"]) > 10


def test_host_config_is_not_rewritten_when_unchanged(data_dir):
    config.update({"left_lang": "en", "right_lang": "ja"})
    path = appconfig.sync(config.all())
    stamp = path.stat().st_mtime_ns
    appconfig.sync(config.all())
    assert path.stat().st_mtime_ns == stamp


# -- certificates -----------------------------------------------------------
def test_certificate_covers_names_and_addresses(data_dir):
    cert_path, key_path = https.ensure_server_certificate()
    assert cert_path.is_file() and key_path.is_file()

    identities = set(https.required_identities())
    # 127.0.0.1 and localhost are what the browser and the host itself use.
    assert {"localhost", "127.0.0.1"} <= identities

    x509 = pytest.importorskip("cryptography.x509")
    leaf = x509.load_pem_x509_certificate(cert_path.read_bytes())
    ca = x509.load_pem_x509_certificate(https.paths()["ca_cert"].read_bytes())
    assert leaf.issuer == ca.subject
    leaf.verify_directly_issued_by(ca)

    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    covered = set(san.get_values_for_type(x509.DNSName))
    covered |= {str(value) for value in san.get_values_for_type(x509.IPAddress)}
    assert "localhost" in covered
    assert "127.0.0.1" in covered


def test_certificate_is_reused_then_reissued_for_new_addresses(data_dir, monkeypatch):
    cert_path, _ = https.ensure_server_certificate()
    stamp = cert_path.stat().st_mtime_ns
    https.ensure_server_certificate()
    assert cert_path.stat().st_mtime_ns == stamp, "certificate should be reused"

    # A new address (DHCP change) must force a reissue so phones keep working.
    monkeypatch.setattr(https, "required_identities",
                        lambda: ["localhost", "127.0.0.1", "10.9.9.9"])
    renewed, _ = https.ensure_server_certificate()
    assert renewed.stat().st_mtime_ns != stamp
    assert "10.9.9.9" in https.status()["identities"]


def test_ca_is_created_once_and_stable(data_dir):
    https.ensure_ca()
    fingerprint = https.ca_fingerprint()
    https.ensure_ca()
    assert https.ca_fingerprint() == fingerprint


def test_ssl_context_is_a_cert_key_pair(data_dir):
    cert, key = https.ssl_context()
    assert Path(cert).is_file() and Path(key).is_file()
    assert Path(cert).name == "server.crt"


# -- control API ------------------------------------------------------------
@pytest.fixture()
def client(data_dir):
    from host import sidecar as sidecar_module

    server = sidecar_module.SidecarServer(
        sidecar_module.free_port(5443), api_port=5001, llama_port=8080, tls=False)
    control.attach(sidecar=server, config=config, https=https)
    control.register_routes(server.app)
    https.ensure_server_certificate()
    control.state().update({
        "app_url": "https://localhost:8443", "control_url": "https://localhost:5443/host",
        "lan_urls": ["https://localhost:8443"], "tls": True, "lan": False,
        "first_run": True, "app_port": 8443, "control_port": 5443, "started_at": 0,
    })
    return server.app.test_client()


def test_control_page_is_served(client):
    page = client.get("/host")
    assert page.status_code == 200
    assert b"Host settings" in page.data
    css = client.get("/host/host.css")
    assert css.status_code == 200 and b"--accent-primary" in css.data
    js = client.get("/host/host.js")
    assert js.status_code == 200 and b"api/host/status" in js.data


def test_control_status_reports_the_host(client):
    payload = client.get("/api/host/status").get_json()
    assert payload["app_url"] == "https://localhost:8443"
    assert payload["tls"] is True
    assert payload["first_run"] is True
    assert "ollama" in payload["engines"]
    assert payload["certificate"]["ca_present"] is True


def test_control_config_roundtrip_and_language_sync(client):
    response = client.put("/api/host/config",
                          json={"left_lang": "ja", "right_lang": "en"})
    assert response.status_code == 200
    body = response.get_json()
    assert body["config"]["left_lang"] == "ja"
    # A language change rewrites the app config and needs a restart to be read.
    assert "languages" in body["restart_required"]
    document = json.loads(appconfig.host_config().read_text(encoding="utf-8"))
    assert document["translation"]["default_source_language"] == "ja"


def test_control_config_flags_port_changes_for_restart(client):
    body = client.put("/api/host/config", json={"app_port": 9443}).get_json()
    assert "app_port" in body["restart_required"]


def test_control_logs_and_unknown_log(client):
    (portable.log_dir() / "service.log").write_text("line one\nline two\n",
                                                    encoding="utf-8")
    payload = client.get("/api/host/logs?name=service&lines=10").get_json()
    assert "line two" in payload["text"]
    assert client.get("/api/host/logs?name=../etc/passwd").status_code == 400


def test_control_qr_returns_svg(client):
    pytest.importorskip("qrcode")
    response = client.get("/api/host/qr?text=https://localhost:8443")
    assert response.status_code == 200
    assert response.mimetype == "image/svg+xml"


def test_control_shutdown_sets_the_flag(client):
    control._shutdown.clear()
    assert client.post("/api/host/shutdown").get_json()["stopping"] is True
    assert control._shutdown.is_set()
    control._shutdown.clear()


def test_control_network_endpoint(client):
    payload = client.get("/api/host/network").get_json()
    assert payload["join_base"].endswith("/join/")
    assert payload["lan"] is False


class _FakeOllama:
    def __init__(self):
        self.device = "auto"
        self.restarts = 0

    def set_device(self, device):
        self.device = device

    def restart(self):
        self.restarts += 1
        return {"restarted": True, "note": "", "device": self.device, "running": False}

    def status(self):
        return {"device": self.device, "running": False, "installed": False,
                "models": [], "catalog": []}


def test_control_ollama_device_switch_restarts_the_engine(client):
    engine = _FakeOllama()
    control.attach(ollama=engine)
    response = client.post("/api/host/ollama/device", json={"device": "cpu"})
    assert response.status_code == 200
    body = response.get_json()
    assert body["device"] == "cpu"
    assert body["restarted"] is True
    assert engine.device == "cpu" and engine.restarts == 1
    # The choice is persisted so the next launch starts the same way.
    assert config.get("ollama_device") == "cpu"


def test_control_ollama_device_rejects_unknown_values(client):
    control.attach(ollama=_FakeOllama())
    assert client.post("/api/host/ollama/device",
                       json={"device": "tpu"}).status_code == 400


def test_control_engines_expose_device_and_webllm_catalog(client):
    engine = _FakeOllama()
    control.attach(ollama=engine)
    payload = client.get("/api/host/engines").get_json()
    assert payload["ollama"]["device"] == "auto"
    assert "gpus" in payload["ollama"]
    webllm = payload["webllm"]
    assert webllm["runtime"] is True
    ids = {m["id"] for m in webllm["models"]}
    assert "gemma-2-2b-jpn-it-q4f16_1-MLC" in ids
    assert webllm["default_model"] in ids


def test_ca_download(client):
    response = client.get("/ca.crt")
    assert response.status_code == 200
    assert b"BEGIN CERTIFICATE" in response.data


def test_bundled_bin_is_seeded_once(tmp_path, monkeypatch):
    bundled = tmp_path / "bundle" / "host" / "bin"
    bundled.mkdir(parents=True)
    (bundled / "llama-server.exe").write_bytes(b"bundled")
    (bundled / "ggml.dll").write_bytes(b"bundled")

    monkeypatch.setenv("LIVE_TRANSLATE_ROOT", str(tmp_path / "root"))
    monkeypatch.setenv("LIVE_TRANSLATE_DATA_DIR", str(tmp_path / "root" / "data"))
    monkeypatch.setattr(portable, "bundle_bin_dir", lambda: bundled)

    portable.ensure_dirs()
    target = tmp_path / "root" / "bin"
    assert (target / "llama-server.exe").read_bytes() == b"bundled"
    assert (target / "ggml.dll").read_bytes() == b"bundled"

    # A user-supplied binary must not be overwritten on the next start.
    (target / "llama-server.exe").write_bytes(b"local")
    portable.ensure_dirs()
    assert (target / "llama-server.exe").read_bytes() == b"local"

