import json
import os
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
APP = REPO / 'App'
PAGES = REPO / 'lt-v1'
APP_DIR = str(APP)


def _read(path):
    return Path(path).read_text(encoding='utf-8')


def _locales():
    source = _read(APP / 'static' / 'i18n-data.js')
    match = re.search(r'window\.LTI18N_LOCALES\s*=\s*(\{.*\});\s*$', source, re.S)
    assert match, 'i18n-data.js must assign window.LTI18N_LOCALES'
    return json.loads(match.group(1))


@pytest.fixture()
def client(monkeypatch):
    if APP_DIR not in sys.path:
        sys.path.insert(0, APP_DIR)
    import app as app_module

    monkeypatch.setattr(app_module, 'ALLOW_AUTH', False)
    app_module.app.config['TESTING'] = True
    return app_module.app.test_client()


def test_i18n_assets_are_identical_in_both_editions():
    for name in ('i18n.js', 'i18n-data.js'):
        assert (APP / 'static' / name).read_bytes() == (PAGES / 'static' / name).read_bytes(), name


def test_locale_tables_cover_every_advertised_language():
    locales = _locales()
    engine = _read(APP / 'static' / 'i18n.js')
    advertised = set(re.findall(r"\{\s*code:\s*'([a-z-]+)'", engine))
    assert advertised
    assert set(locales) == advertised - {'en'}

    base_keys = None
    for code, table in locales.items():
        assert table, code
        assert all(isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in table.items()), code
        if base_keys is None:
            base_keys = set(table)
        else:
            assert set(table) == base_keys, code
        for key in ('Settings', 'Glossary', 'Microphone', 'Session History',
                    'Language', 'Interface Language'):
            assert key in table, (code, key)


def test_index_pages_expose_gui_language_picker_and_engine():
    for path, prefix in ((APP / 'templates' / 'index.html', '/static/'),
                         (PAGES / 'index.html', 'static/')):
        html = _read(path)
        assert 'data-ui-language-picker' in html, path
        assert 'data-ui-language-picker title=' not in html, path
        assert f'{prefix}i18n-data.js' in html, path
        assert f'{prefix}i18n.js' in html, path
        assert 'Interface Language' in html, path


def test_secondary_pages_mount_language_picker():
    for rel in ('templates/docs.html', 'templates/live.html', 'templates/admin-dashboard.html'):
        html = _read(APP / rel)
        assert 'data-ui-language-picker' in html, rel
        assert 'data-ui-language-picker title=' not in html, rel
        assert '/static/i18n-data.js' in html, rel
        assert '/static/i18n.js' in html, rel

    for doc in sorted((PAGES / 'docs').glob('*.html')):
        html = _read(doc)
        assert 'data-ui-language-picker' in html, doc.name
        assert 'data-ui-language-picker title=' not in html, doc.name
        assert '../static/i18n-data.js' in html, doc.name
        assert '../static/i18n.js' in html, doc.name


def test_flask_index_includes_i18n_assets(client):
    html = client.get('/').get_data(as_text=True)
    assert 'data-ui-language-picker' in html
    assert '/static/i18n-data.js?v=' in html
    assert '/static/i18n.js?v=' in html


def test_language_icon_exists_in_both_icon_sets():
    for path in (APP / 'static' / 'icons.js', PAGES / 'static' / 'icons.js'):
        assert re.search(r"\blanguage:\s*'<path", _read(path)), path


def test_service_workers_precache_i18n_assets():
    app_sw = _read(APP / 'static' / 'sw.js')
    pages_sw = _read(PAGES / 'sw.js')
    assert '/static/i18n-data.js?v=__ASSET_VERSION__' in app_sw
    assert '/static/i18n.js?v=__ASSET_VERSION__' in app_sw
    assert 'static/i18n-data.js?v=${VERSION}' in pages_sw
    assert 'static/i18n.js?v=${VERSION}' in pages_sw
