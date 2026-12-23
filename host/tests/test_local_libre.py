"""The built-in LibreTranslate backend: API shape, routing and error messages."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

os.environ.setdefault("LIVE_TRANSLATE_DATA_DIR", str(REPO_ROOT / "host" / "data-test"))

from host import argos, local_libre  # noqa: E402


class StubEngine:
    """Stands in for TranslationEngine without loading a CTranslate2 model."""

    def __init__(self, pairs=(("en", "es"),), translations=None, fail=None):
        self._pairs = list(pairs)
        self._translations = translations or {}
        self._fail = fail

    def packages(self):
        return {pair: {"size_mb": 91.8, "path": "/tmp"} for pair in self._pairs}

    def languages(self):
        names = {"en": "English", "es": "Spanish", "fr": "French", "de": "German"}
        return {code: names.get(code, code.upper()) for pair in self._pairs for code in pair}

    def pairs(self):
        return [{"from": a, "to": b, "from_name": a.upper(), "to_name": b.upper()}
                for a, b in self._pairs]

    def translate(self, text, source, target):
        if self._fail:
            raise argos.ArgosError(self._fail)
        return {
            "translatedText": self._translations.get(text, f"[{target}] {text}"),
            "detectedLanguage": {"language": source if source != "auto" else "en"},
        }


def client(engine):
    server = local_libre.LocalLibreTranslate(0, engine=engine)
    return server.app.test_client()


# -- packages -------------------------------------------------------------
def test_find_sentencepiece_accepts_both_names(tmp_path):
    # Argos packages ship either name; es_en uses bpe.model, en_es the other.
    first = tmp_path / "a"
    first.mkdir()
    (first / "sentencepiece.model").write_text("x")
    assert argos.find_sentencepiece(first).name == "sentencepiece.model"

    second = tmp_path / "b"
    second.mkdir()
    (second / "bpe.model").write_text("x")
    assert argos.find_sentencepiece(second).name == "bpe.model"

    empty = tmp_path / "c"
    empty.mkdir()
    assert argos.find_sentencepiece(empty) is None


def test_bpe_tokenizer_uses_subword_nmt_continuations(tmp_path):
    codes = tmp_path / "bpe.model"
    codes.write_text("#version: 0.2\na b\nc d</w>\n", encoding="utf-8")
    bpe = argos.BpeTokenizer(codes)

    # "ab" merges into one piece and continues the word with "@@"; "cd" is final.
    assert bpe.EncodeAsPieces("abc") == ["ab@@", "c"]
    assert bpe.EncodeAsPieces("cd") == ["cd"]
    assert argos.detokenize_words(bpe.EncodeAsPieces("abc")) == "abc"


def test_detokenize_rebuilds_punctuation_and_clitics():
    assert argos.detokenize_words(["What", "&apos;s", "up", "?"]) == "What's up?"
    assert argos.detokenize_words(["That", "&apos;s", "all", "."]) == "That's all."
    assert argos.detokenize_words(["noc@@", "hes", ","]) == "noches,"
    assert argos.detokenize_words(['He', 'said', ',', '&quot;', 'hi', '!']) == 'He said, "hi!'


def test_language_labels_cover_index_codes():
    for code in ("de", "zt", "pb", "uk"):
        assert argos.language_label(code) != code.upper()
    assert argos.language_label("zz") == "ZZ"


# -- language pairs and routing ---------------------------------------------
def test_split_sentences_keeps_text_and_order():
    assert argos.split_sentences("Hello there. How are you? Fine!") == [
        "Hello there.", "How are you?", "Fine!",
    ]
    assert argos.split_sentences("") == []
    assert argos.split_sentences("one line\n\nsecond line") == ["one line", "second line"]


def test_cjk_sentences_split_without_spaces_and_join_tightly():
    # Japanese does not put a space after 。 so the terminator must end it.
    assert argos.split_sentences("おはようございます。元気ですか？") == [
        "おはようございます。", "元気ですか？",
    ]
    assert argos.sentence_joiner("ja") == ""
    assert argos.sentence_joiner("es") == " "


def test_short_paragraphs_are_translated_whole():
    # These models translate a full sentence better than isolated fragments.
    assert argos.translation_units("Good morning, how are you?") == [
        ["Good morning, how are you?"],
    ]
    long_paragraph = "Sentence one. " * 40
    groups = argos.translation_units(long_paragraph)
    assert len(groups) == 1 and len(groups[0]) > 1
    assert argos.translation_units("first\n\nsecond") == [["first"], [], ["second"]]


def test_guess_language_uses_script_then_default():
    assert argos.guess_language("Привіт, як справи?", ["en", "uk"]) == "uk"
    assert argos.guess_language("こんにちは", ["en", "ja"]) == "ja"
    assert argos.guess_language("Hello", ["en", "es"]) == "en"


def test_engine_pivots_through_english(monkeypatch):
    engine = argos.TranslationEngine()
    monkeypatch.setattr(
        argos, "installed",
        lambda dest=None: {("de", "en"): {"path": "a"}, ("en", "es"): {"path": "b"}},
    )
    assert engine._route("de", "es") == [("de", "en"), ("en", "es")]
    assert engine._route("de", "de") is None
    assert engine.can_translate("de", "es") is True
    assert engine.can_translate("es", "de") is False


def test_missing_pair_message_names_the_fix(monkeypatch):
    engine = argos.TranslationEngine()
    monkeypatch.setattr(argos, "installed", lambda dest=None: {("en", "es"): {"path": "a"}})
    with pytest.raises(argos.ArgosError) as excinfo:
        engine.translate("Hola", "es", "fr")
    message = str(excinfo.value)
    assert "es -> fr" in message
    assert "Manage language packages" in message


# -- HTTP contract ----------------------------------------------------------
def test_languages_lists_pairs_like_libretranslate():
    response = client(StubEngine()).get("/languages")
    assert response.status_code == 200
    payload = response.get_json()
    by_code = {item["code"]: item for item in payload}
    assert by_code["en"]["name"] == "English"
    assert by_code["en"]["targets"] == ["es"]
    assert by_code["es"]["targets"] == []


def test_translate_returns_libretranslate_payload():
    engine = StubEngine(translations={"Good morning": "Buenos días"})
    response = client(engine).post(
        "/translate",
        json={"q": "Good morning", "source": "en", "target": "es", "format": "text"},
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["translatedText"] == "Buenos días"
    assert payload["detectedLanguage"]["language"] == "en"


def test_translate_accepts_a_batch():
    engine = StubEngine(translations={"a": "A", "b": "B"})
    response = client(engine).post(
        "/translate", json={"q": ["a", "b"], "source": "en", "target": "es"},
    )
    assert response.status_code == 200
    assert response.get_json()["translatedText"] == ["A", "B"]


def test_translate_reports_an_actionable_error():
    response = client(StubEngine(fail="No package for en -> fr")).post(
        "/translate", json={"q": "Hello", "source": "en", "target": "fr"},
    )
    assert response.status_code == 400
    assert "No package" in response.get_json()["error"]


def test_translate_explains_when_nothing_is_installed():
    response = client(StubEngine(pairs=())).post(
        "/translate", json={"q": "Hello", "source": "en", "target": "es"},
    )
    assert response.status_code == 400
    assert "Manage language packages" in response.get_json()["error"]


def test_health_and_status():
    server = local_libre.LocalLibreTranslate(0, engine=StubEngine())
    assert server.app.test_client().get("/health").get_json()["status"] == "ok"
    status = server.status()
    assert status["running"] is False
    assert status["packages"] == [{"from": "en", "to": "es", "size_mb": 91.8}]
    assert status["languages"] == ["en", "es"]


# -- sidecar wiring ---------------------------------------------------------
def test_sidecar_exposes_the_packages_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_TRANSLATE_ROOT", str(tmp_path))
    monkeypatch.setenv("LIVE_TRANSLATE_DATA_DIR", str(tmp_path / "data"))
    from host import portable, sidecar

    portable.ensure_dirs()
    server = sidecar.SidecarServer(sidecar.free_port(), api_port=5001, llama_port=5002,
                                  libre_port=sidecar._sidecar_free_port())
    client_ = server.app.test_client()

    status = client_.get("/api/libretranslate/status").get_json()
    assert status["enabled"] is True
    assert status["packages"] == []
    assert status["jobs"] == []
    assert status["url"].startswith("http://127.0.0.1:")
    assert status["folder"].endswith("libretranslate\\packages") or \
        status["folder"].endswith("libretranslate/packages")

    # The index needs the network, so only the shape of a failed fetch is checked.
    available = client_.get("/api/libretranslate/available?refresh=1").get_json()
    assert "available" in available

    job = client_.post("/api/libretranslate/install",
                       json={"from": "", "to": ""})
    assert job.status_code == 400
