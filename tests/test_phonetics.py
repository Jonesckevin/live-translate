"""Optional phonetic readings for non-Latin translations."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import phonetics  # noqa: E402
from llm_manager import LLMManager  # noqa: E402
from translation_manager import TranslationManager  # noqa: E402


def test_split_phonetic_lines_extracts_and_removes_readings():
    text, translated, source = phonetics.split_phonetic_lines(
        "こんにちは\nPronunciation: konnichiwa\nSource pronunciation: konnichiwa"
    )
    assert text == "こんにちは"
    assert translated == "konnichiwa"
    assert source == "konnichiwa"


def test_split_phonetic_lines_leaves_plain_translation_unchanged():
    text, translated, source = phonetics.split_phonetic_lines("Bonjour le monde")
    assert text == "Bonjour le monde"
    assert translated == ""
    assert source == ""


def test_llm_translate_requests_and_parses_phonetics(monkeypatch):
    calls = []

    def fake_chat(provider, messages, model, api_key=None, custom_config=None,
                  temperature=0.7, max_tokens=2000):
        calls.append(messages)
        return {
            'success': True,
            'content': 'こんにちは\nPronunciation: konnichiwa\nSource pronunciation: hello',
        }

    monkeypatch.setattr(LLMManager, 'chat', staticmethod(fake_chat))
    result = LLMManager.translate(
        'Hello', 'Japanese', 'openai', 'gpt-4o-mini',
        source_language='English', include_phonetics=True,
    )

    assert result['success'] is True
    assert result['content'] == 'こんにちは'
    assert result['translated_phonetic'] == 'konnichiwa'
    assert result['source_phonetic'] == 'hello'
    system_prompt = calls[0][0]['content']
    assert 'Pronunciation: <pronunciation written in Latin letters>' in system_prompt
    assert 'Hepburn romaji' in system_prompt
    assert 'Hanyu Pinyin' in system_prompt


def test_translation_manager_passes_phonetics_through(monkeypatch):
    captured = {}

    def fake_translate(text, lang_label, provider, model, api_key=None, custom_config=None,
                       ai_auto_correct=True, context=None, glossary_terms=None,
                       source_language=None, include_phonetics=False):
        captured['include_phonetics'] = include_phonetics
        return {
            'success': True,
            'content': 'こんにちは',
            'translated_phonetic': 'konnichiwa',
            'source_phonetic': 'hello',
        }

    monkeypatch.setattr(LLMManager, 'translate', staticmethod(fake_translate))
    result = TranslationManager.translate_llm(
        'Hello', 'en', 'ja', 'openai', 'gpt-4o-mini', include_phonetics=True,
    )

    assert captured['include_phonetics'] is True
    assert result['translated_text'] == 'こんにちは'
    assert result['translated_phonetic'] == 'konnichiwa'
    assert result['source_phonetic'] == 'hello'


def test_rest_translate_forwards_phonetics_option(monkeypatch):
    import app as app_module

    captured = {}

    def fake_translate(**kwargs):
        captured.update(kwargs)
        return {
            'success': True,
            'translated_text': 'こんにちは',
            'translated_phonetic': 'konnichiwa',
            'engine': 'llm:openai',
        }

    monkeypatch.setattr(app_module, 'ALLOW_AUTH', False)
    monkeypatch.setattr(
        app_module,
        'apply_offline_translation_policy',
        lambda engine, provider, model: (engine, provider, model, None, {'offline': False}),
    )
    monkeypatch.setattr(app_module, 'get_api_key', lambda *args, **kwargs: ('test-key', 'client'))
    monkeypatch.setattr(app_module.TranslationManager, 'translate', staticmethod(fake_translate))

    client = app_module.app.test_client()
    response = client.post('/api/translate', json={
        'text': 'Hello',
        'source_language': 'en',
        'target_language': 'ja',
        'engine': 'llm',
        'provider': 'openai',
        'model': 'gpt-4o-mini',
        'include_phonetics': True,
    })

    assert response.status_code == 200
    assert captured['include_phonetics'] is True
    assert response.json['translated_phonetic'] == 'konnichiwa'


def test_kanji_and_han_offline_fallbacks():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is required to exercise the browser phonetics module')
    repo_root = os.path.dirname(APP_DIR)
    script = r'''
const fs = require('fs');
global.window = {};
eval(fs.readFileSync('App/static/phonetics-kanji.js', 'utf8'));
eval(fs.readFileSync('App/static/phonetics.js', 'utf8'));
const P = global.window.Phonetics;
console.log(JSON.stringify({
  zh_bank: P.fallback('\u94f6\u884c', 'zh'),
  zh_sentence: P.fallback('\u4f60\u597d\uff0c\u4e16\u754c\uff01', 'zh'),
  zh_polyphone: P.fallback('\u91cd\u5e86', 'zh'),
  ja_nihongo: P.fallback('\u65e5\u672c\u8a9e', 'ja'),
  ja_taberu: P.fallback('\u98df\u3079\u307e\u3059', 'ja'),
  ja_sentence: P.fallback('\u79c1\u306f\u65e5\u672c\u8a9e\u3092\u52c9\u5f37\u3057\u307e\u3059\u3002', 'ja'),
  ja_tokyo: P.fallback('\u6771\u4eac\u306f\u65e5\u672c\u306e\u9996\u90fd\u3067\u3059\u3002', 'ja'),
  ja_world: P.fallback('\u3053\u3093\u306b\u3061\u306f\u4e16\u754c', 'ja'),
}));
'''
    result = subprocess.run(
        [node, '-e', script],
        cwd=repo_root,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr.decode('utf-8', errors='replace')
    values = json.loads(result.stdout.decode('utf-8'))
    assert values['zh_bank'] == 'yín háng'
    assert values['zh_sentence'] == 'nǐ hǎo, shì jiè!'
    assert values['zh_polyphone'] == 'chóng qìng'
    assert values['ja_nihongo'] == 'nihongo'
    assert values['ja_taberu'] == 'tabemasu'
    assert values['ja_sentence'] == 'watashi wa nihongo o benkyoushimasu.'
    assert values['ja_tokyo'] == 'toukyou wa nihon no shuto desu.'
    assert values['ja_world'] == 'konnichiha sekai'


def test_prompt_rules_name_romaji_and_pinyin():
    rules = "\n".join(phonetics.prompt_rules())
    assert 'Hepburn romaji' in rules
    assert 'Hanyu Pinyin' in rules
