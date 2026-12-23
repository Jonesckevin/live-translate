"""Gemma-family models echo long system prompts; translate() retries compactly."""

from __future__ import annotations

import os
import sys

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from llm_manager import LLMManager  # noqa: E402


def test_prompt_echo_detection():
    assert LLMManager._looks_like_prompt_echo("You are an expert translator.\n**Your Task:** ...")
    assert LLMManager._looks_like_prompt_echo("Output Requirements:\n- Only the text")
    assert not LLMManager._looks_like_prompt_echo("おはようございます。駅はどこですか？")
    assert not LLMManager._looks_like_prompt_echo("")


def test_long_system_prompt_is_retried_as_one_user_turn(monkeypatch):
    calls = []

    def fake_chat(provider, messages, model, api_key=None, custom_config=None,
                  temperature=0.7, max_tokens=2000):
        calls.append(messages)
        if messages[0]['role'] == 'system':
            # What TranslateGemma did: repeat the instruction block back.
            return {'success': True,
                    'content': "You are an expert translator.\n**Your Task:** Translate ..."}
        return {'success': True, 'content': 'おはようございます。駅はどこですか？'}

    monkeypatch.setattr(LLMManager, 'chat', staticmethod(fake_chat))
    result = LLMManager.translate(
        'Good morning. Where is the train station?', 'Japanese', 'lmstudio', 'translategemma.gguf',
        source_language='English',
    )

    assert result['success'] is True
    assert result['content'] == 'おはようございます。駅はどこですか？'
    assert result.get('prompt_style') == 'compact'
    assert len(calls) == 2
    retry = calls[1]
    assert len(retry) == 1 and retry[0]['role'] == 'user'
    assert 'English to Japanese' in retry[0]['content']
    assert retry[0]['content'].rstrip().endswith('Where is the train station?')


def test_a_good_translation_is_not_retried(monkeypatch):
    calls = []

    def fake_chat(provider, messages, model, api_key=None, custom_config=None,
                  temperature=0.7, max_tokens=2000):
        calls.append(messages)
        return {'success': True, 'content': 'おはようございます。'}

    monkeypatch.setattr(LLMManager, 'chat', staticmethod(fake_chat))
    result = LLMManager.translate('Good morning', 'Japanese', 'lmstudio', 'qwen.gguf')
    assert result['content'] == 'おはようございます。'
    assert 'prompt_style' not in result
    assert len(calls) == 1


def test_glossary_terms_survive_the_compact_retry(monkeypatch):
    calls = []

    def fake_chat(provider, messages, model, api_key=None, custom_config=None,
                  temperature=0.7, max_tokens=2000):
        calls.append(messages)
        if messages[0]['role'] == 'system':
            return {'success': True, 'content': 'Quality Standards: ...'}
        return {'success': True, 'content': '翻訳'}

    monkeypatch.setattr(LLMManager, 'chat', staticmethod(fake_chat))
    LLMManager.translate(
        'the platform', 'Japanese', 'lmstudio', 'translategemma.gguf',
        source_language='English',
        glossary_terms=[{'source_term': 'platform', 'target_term': 'プラットフォーム'}],
    )
    assert 'プラットフォーム' in calls[1][0]['content']
