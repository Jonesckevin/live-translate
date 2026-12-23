"""Optional phonetic readings for translations in non-Latin scripts."""

from __future__ import annotations

import re

PRONUNCIATION_LINE = re.compile(
    r'^\s*\**\s*(?:pronunciation|romaji|romanization|pinyin|reading|phonetic)'
    r'\s*[:：]\s*\**\s*(.+?)\s*\**\s*$',
    re.IGNORECASE,
)
SOURCE_PRONUNCIATION_LINE = re.compile(
    r'^\s*\**\s*(?:source|original)\s+'
    r'(?:pronunciation|romaji|romanization|pinyin|reading|phonetic)'
    r'\s*[:：]\s*\**\s*(.+?)\s*\**\s*$',
    re.IGNORECASE,
)


def _clean_value(value):
    text = str(value or '').strip()
    text = re.sub(r'^\*+|\*+$', '', text).strip()
    text = re.sub(r'^[`"\'“”‘’]+|[`"\'“”‘’]+$', '', text).strip()
    return text


def split_phonetic_lines(content):
    """Split an LLM response into translation text and phonetic readings.

    Returns a tuple ``(text, translated_phonetic, source_phonetic)``. When no
    pronunciation lines are present the original content is returned unchanged.
    """
    raw = str(content or '').strip()
    if not raw:
        return '', '', ''
    raw = re.sub(r'<think>[\s\S]*?</think>', '', raw, flags=re.IGNORECASE).strip()
    lines = raw.splitlines()
    kept = []
    translated_phonetic = ''
    source_phonetic = ''
    found = False

    for line in lines:
        source_match = SOURCE_PRONUNCIATION_LINE.match(line)
        if source_match:
            if not source_phonetic:
                source_phonetic = _clean_value(source_match.group(1))
            found = True
            continue
        match = PRONUNCIATION_LINE.match(line)
        if match:
            if not translated_phonetic:
                translated_phonetic = _clean_value(match.group(1))
            found = True
            continue
        kept.append(line)

    if not found:
        return raw, '', ''

    text = '\n'.join(kept).strip()
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text, translated_phonetic, source_phonetic


def prompt_rules():
    """Prompt lines that request Latin-letter pronunciations when helpful."""
    return [
        '- Output the translated text first',
        '- If the translated text contains non-Latin characters, add a line after the translation exactly like: Pronunciation: <pronunciation written in Latin letters>',
        '- Use Hepburn romaji for Japanese (including Kanji), Hanyu Pinyin with tone marks for Chinese, and Revised Romanization for Korean',
        '- If the source text contains non-Latin characters, add a line after that exactly like: Source pronunciation: <pronunciation written in Latin letters>',
        '- Do not add any other notes, labels, or explanations',
    ]
