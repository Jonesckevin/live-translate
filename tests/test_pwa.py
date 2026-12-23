import os
import re
import sys
from pathlib import Path

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'App')
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


@pytest.fixture()
def client(monkeypatch):
    import app as app_module

    monkeypatch.setattr(app_module, 'ALLOW_AUTH', False)
    app_module.app.config['TESTING'] = True
    return app_module.app.test_client()


def test_service_worker_targets_this_server_and_caches_pwa_assets(client):
    response = client.get('/sw.js')

    assert response.status_code == 200
    assert response.mimetype == 'application/javascript'
    assert response.headers['Service-Worker-Allowed'] == '/'
    assert response.headers['Cache-Control'] == 'no-cache'

    source = response.get_data(as_text=True)
    assert 'live-translate-v' in source
    assert '__ASSET_VERSION__' not in source
    assert '/static/pwa.js?v=' in source
    assert '/static/icons/apple-touch-icon.png?v=' in source
    assert "'/sw.js'" in source
    assert "type === 'SKIP_WAITING'" in source


def test_service_worker_precache_files_exist():
    root = Path(__file__).resolve().parent.parent / 'App'
    source = (root / 'static' / 'sw.js').read_text(encoding='utf-8')
    urls = re.findall(r"'(/static/[^'?]+)(?:\?[^']*)?'", source)

    assert urls
    missing = [url for url in urls if not (root / url.lstrip('/')).is_file()]
    assert missing == []


def test_index_exposes_install_and_update_controls(client):
    response = client.get('/')

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'rel="manifest"' in html
    assert '/static/pwa.js?v=' in html
    assert '/static/phonetics-kanji.js?v=' in html
    assert 'id="pwaInstallBtn"' in html
    assert 'id="pwaUpdateBtn"' in html
    assert 'name="lt-pwa-update-check"' in html


def test_manifest_is_served_for_pwa_install(client):
    response = client.get('/manifest.json')

    assert response.status_code == 200
    assert response.mimetype == 'application/manifest+json'
    data = response.get_json(force=True)
    assert data['start_url'] == '/'
    assert data['display'] == 'standalone'
    assert any(icon['sizes'] == '192x192' for icon in data['icons'])
    assert any(icon['sizes'] == '512x512' for icon in data['icons'])
