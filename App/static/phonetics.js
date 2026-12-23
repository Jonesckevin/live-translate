/* Live Translate - optional phonetic readings for non-Latin scripts.
 *
 * LLM translation prompts can append "Pronunciation:" / "Source pronunciation:"
 * lines when the user enables pronunciation guides. This module removes those
 * lines from the translation and exposes an offline fallback for Japanese
 * (kana + Kanji romaji), Chinese (Hanyu Pinyin, including common polyphonic
 * phrases), Korean Hangul, Cyrillic and Greek when the engine cannot provide
 * one. Kanji/Han data lives in phonetics-kanji.js.
 */
(function () {
    'use strict';

    const NON_LATIN_LANGUAGES = new Set([
        'ja', 'zh', 'ko', 'ar', 'hi', 'th', 'ru', 'uk', 'bg', 'sr', 'mk', 'be',
        'kk', 'ky', 'mn', 'el', 'he', 'yi', 'fa', 'ur', 'ps', 'bn', 'ta', 'te',
        'ml', 'kn', 'gu', 'pa', 'mr', 'ne', 'si', 'my', 'km', 'lo', 'ka', 'hy',
        'am', 'ti', 'bo', 'dz', 'ug', 'sd',
    ]);

    const PRONUNCIATION_LINE = /^\s*\**\s*(?:pronunciation|romaji|romanization|pinyin|reading|phonetic)\s*[:：]\s*\**\s*(.+?)\s*\**\s*$/i;
    const SOURCE_PRONUNCIATION_LINE = /^\s*\**\s*(?:source|original)\s+(?:pronunciation|romaji|romanization|pinyin|reading|phonetic)\s*[:：]\s*\**\s*(.+?)\s*\**\s*$/i;

    function cleanValue(value) {
        return String(value || '')
            .trim()
            .replace(/^\*+|\*+$/g, '')
            .replace(/^[`"'“”‘’]+|[`"'“”‘’]+$/g, '')
            .trim();
    }

    function split(content) {
        const raw = String(content || '')
            .replace(/<think>[\s\S]*?<\/think>/gi, '')
            .trim();
        if (!raw) return { text: '', translatedPhonetic: '', sourcePhonetic: '' };

        const lines = raw.split(/\r?\n/);
        const kept = [];
        let translatedPhonetic = '';
        let sourcePhonetic = '';
        let found = false;

        for (const line of lines) {
            const sourceMatch = line.match(SOURCE_PRONUNCIATION_LINE);
            if (sourceMatch) {
                if (!sourcePhonetic) sourcePhonetic = cleanValue(sourceMatch[1]);
                found = true;
                continue;
            }
            const match = line.match(PRONUNCIATION_LINE);
            if (match) {
                if (!translatedPhonetic) translatedPhonetic = cleanValue(match[1]);
                found = true;
                continue;
            }
            kept.push(line);
        }

        const text = kept.join('\n').replace(/^\s+|\s+$/g, '').replace(/\n{3,}/g, '\n\n');
        return {
            text: found ? text : raw,
            translatedPhonetic,
            sourcePhonetic,
        };
    }

    function normalizeLanguage(langCode) {
        return String(langCode || '').trim().toLowerCase().split(/[-_]/)[0];
    }

    function needs(langCode) {
        return NON_LATIN_LANGUAGES.has(normalizeLanguage(langCode));
    }

    const KANA = {
        'あ': 'a', 'い': 'i', 'う': 'u', 'え': 'e', 'お': 'o',
        'か': 'ka', 'き': 'ki', 'く': 'ku', 'け': 'ke', 'こ': 'ko',
        'さ': 'sa', 'し': 'shi', 'す': 'su', 'せ': 'se', 'そ': 'so',
        'た': 'ta', 'ち': 'chi', 'つ': 'tsu', 'て': 'te', 'と': 'to',
        'な': 'na', 'に': 'ni', 'ぬ': 'nu', 'ね': 'ne', 'の': 'no',
        'は': 'ha', 'ひ': 'hi', 'ふ': 'fu', 'へ': 'he', 'ほ': 'ho',
        'ま': 'ma', 'み': 'mi', 'む': 'mu', 'め': 'me', 'も': 'mo',
        'や': 'ya', 'ゆ': 'yu', 'よ': 'yo',
        'ら': 'ra', 'り': 'ri', 'る': 'ru', 'れ': 're', 'ろ': 'ro',
        'わ': 'wa', 'ゐ': 'wi', 'ゑ': 'we', 'を': 'wo', 'ん': 'n',
        'が': 'ga', 'ぎ': 'gi', 'ぐ': 'gu', 'げ': 'ge', 'ご': 'go',
        'ざ': 'za', 'じ': 'ji', 'ず': 'zu', 'ぜ': 'ze', 'ぞ': 'zo',
        'だ': 'da', 'ぢ': 'ji', 'づ': 'zu', 'で': 'de', 'ど': 'do',
        'ば': 'ba', 'び': 'bi', 'ぶ': 'bu', 'べ': 'be', 'ぼ': 'bo',
        'ぱ': 'pa', 'ぴ': 'pi', 'ぷ': 'pu', 'ぺ': 'pe', 'ぽ': 'po',
        'ぁ': 'a', 'ぃ': 'i', 'ぅ': 'u', 'ぇ': 'e', 'ぉ': 'o',
        'ゃ': 'ya', 'ゅ': 'yu', 'ょ': 'yo', 'ゎ': 'wa', 'ゔ': 'vu',
    };

    const KANA_DIGRAPHS = {
        'きゃ': 'kya', 'きゅ': 'kyu', 'きょ': 'kyo',
        'しゃ': 'sha', 'しゅ': 'shu', 'しょ': 'sho',
        'ちゃ': 'cha', 'ちゅ': 'chu', 'ちょ': 'cho',
        'にゃ': 'nya', 'にゅ': 'nyu', 'にょ': 'nyo',
        'ひゃ': 'hya', 'ひゅ': 'hyu', 'ひょ': 'hyo',
        'みゃ': 'mya', 'みゅ': 'myu', 'みょ': 'myo',
        'りゃ': 'rya', 'りゅ': 'ryu', 'りょ': 'ryo',
        'ぎゃ': 'gya', 'ぎゅ': 'gyu', 'ぎょ': 'gyo',
        'じゃ': 'ja', 'じゅ': 'ju', 'じょ': 'jo',
        'びゃ': 'bya', 'びゅ': 'byu', 'びょ': 'byo',
        'ぴゃ': 'pya', 'ぴゅ': 'pyu', 'ぴょ': 'pyo',
        'てぃ': 'ti', 'でぃ': 'di', 'とぅ': 'tu', 'どぅ': 'du',
        'ふぁ': 'fa', 'ふぃ': 'fi', 'ふぇ': 'fe', 'ふぉ': 'fo',
        'うぃ': 'wi', 'うぇ': 'we', 'うぉ': 'wo',
        'ゔぁ': 'va', 'ゔぃ': 'vi', 'ゔぇ': 've', 'ゔぉ': 'vo',
    };

    function katakanaToHiragana(text) {
        return Array.from(String(text || '')).map((ch) => {
            const code = ch.codePointAt(0);
            if (code >= 0x30A1 && code <= 0x30F6) return String.fromCodePoint(code - 0x60);
            return ch;
        }).join('');
    }

    let hanDataCache = null;

    function isHan(ch) {
        return /^[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]$/.test(ch);
    }

    function isKana(ch) {
        return /^[\u3040-\u30FF]$/.test(ch);
    }

    function commonPrefix(a, b) {
        let count = 0;
        const limit = Math.min(a.length, b.length);
        while (count < limit && a[count] === b[count]) count += 1;
        return count;
    }

    const PHONETIC_PUNCTUATION = {
        '，': ',', '、': ',', '。': '.', '！': '!', '？': '?', '；': ';', '：': ':',
        '（': '(', '）': ')', '【': '[', '】': ']', '「': '"', '」': '"',
        '『': '"', '』': '"', '《': '"', '》': '"', '〈': '"', '〉': '"',
        '～': '~', '・': ' ',
    };

    function phoneticPunctuation(ch) {
        return Object.prototype.hasOwnProperty.call(PHONETIC_PUNCTUATION, ch)
            ? PHONETIC_PUNCTUATION[ch]
            : ch;
    }

    function hanData() {
        if (hanDataCache) return hanDataCache;
        const raw = window.PhoneticsKanjiData || {};
        const data = {
            pinyinChars: new Map(),
            pinyinPhrases: new Map(),
            pinyinPhraseMax: 0,
            jaKanji: new Map(),
            jaPhrases: new Map(),
            jaPhraseMax: 0,
        };

        String(raw.pinyin || '').split('|').forEach((entry) => {
            const splitAt = entry.indexOf(':');
            if (splitAt <= 0) return;
            const reading = entry.slice(0, splitAt);
            for (const ch of Array.from(entry.slice(splitAt + 1))) {
                if (!data.pinyinChars.has(ch)) data.pinyinChars.set(ch, reading);
            }
        });

        String(raw.pinyinPhrases || '').split('|').forEach((entry) => {
            const splitAt = entry.indexOf(':');
            if (splitAt <= 0) return;
            const phrase = entry.slice(0, splitAt);
            const reading = entry.slice(splitAt + 1).trim();
            if (!phrase || !reading) return;
            data.pinyinPhrases.set(phrase, reading);
            data.pinyinPhraseMax = Math.max(data.pinyinPhraseMax, Array.from(phrase).length);
        });

        String(raw.jaKanji || '').split('|').forEach((entry) => {
            if (!entry) return;
            const ch = entry.charAt(0);
            const rest = entry.slice(1);
            const [onPart, kunPart] = rest.split(';');
            const on = String(onPart || '').split(',').filter(Boolean);
            const kun = String(kunPart || '').split(',').filter(Boolean).map((item) => {
                const splitAt = item.indexOf('~');
                if (splitAt === -1) return { stem: item, okuri: '' };
                return { stem: item.slice(0, splitAt), okuri: item.slice(splitAt + 1) };
            });
            data.jaKanji.set(ch, { on, kun });
        });

        String(raw.jaPhrases || '').split('|').forEach((entry) => {
            const splitAt = entry.indexOf(':');
            if (splitAt <= 0) return;
            const phrase = entry.slice(0, splitAt);
            const reading = entry.slice(splitAt + 1).trim();
            if (!phrase || !reading) return;
            data.jaPhrases.set(phrase, reading);
            data.jaPhraseMax = Math.max(data.jaPhraseMax, Array.from(phrase).length);
        });

        hanDataCache = data;
        return data;
    }

    function romanizeKana(text) {
        const kana = katakanaToHiragana(text);
        const chars = Array.from(kana);
        let out = '';
        let doubleNext = false;
        for (let i = 0; i < chars.length; i += 1) {
            const ch = chars[i];
            if (ch === 'っ') {
                doubleNext = true;
                continue;
            }
            if (ch === 'ー') {
                const match = out.match(/[aeiou](?=[^aeiou]*$)/);
                if (match) out += match[0];
                continue;
            }
            const pair = ch + (chars[i + 1] || '');
            let romanized = KANA_DIGRAPHS[pair] || '';
            if (romanized) {
                i += 1;
            } else {
                romanized = KANA[ch];
            }
            if (romanized === undefined) {
                if (/[\u3041-\u30FF]/.test(ch)) return '';
                out += ch;
                continue;
            }
            if (doubleNext && /^[bcdfghjklmnpqrstvwxyz]/i.test(romanized)) {
                out += romanized[0];
            }
            doubleNext = false;
            out += romanized;
        }
        return out.trim();
    }

    function japaneseFallback(text) {
        const chars = Array.from(String(text || '').trim());
        if (!chars.length) return '';
        const hasKana = chars.some(isKana);
        const hasKanji = chars.some(isHan);
        if (!hasKana && !hasKanji) return '';
        if (hasKanji && !hanData().jaKanji.size) return '';

        const data = hasKanji
            ? hanData()
            : { jaKanji: new Map(), jaPhrases: new Map(), jaPhraseMax: 0 };
        let needSpace = false;
        let out = '';

        function addToken(token) {
            const value = String(token || '').trim();
            if (!value) return;
            if (needSpace && out) out += ' ';
            out += value;
            needSpace = true;
        }

        function addPunctuation(ch) {
            const mapped = phoneticPunctuation(ch);
            out = out.replace(/\s+$/, '');
            if (mapped === ' ') {
                needSpace = true;
                return;
            }
            out += mapped;
            needSpace = true;
        }

        let i = 0;
        while (i < chars.length) {
            if (data.jaPhrases.size) {
                const maxLen = Math.min(data.jaPhraseMax, chars.length - i);
                let matched = '';
                for (let len = maxLen; len >= 1; len -= 1) {
                    const candidate = chars.slice(i, i + len).join('');
                    if (data.jaPhrases.has(candidate)) {
                        matched = candidate;
                        break;
                    }
                }
                if (matched) {
                    addToken(data.jaPhrases.get(matched));
                    i += Array.from(matched).length;
                    continue;
                }
            }

            const ch = chars[i];
            if (isHan(ch)) {
                let runEnd = i;
                while (runEnd < chars.length && isHan(chars[runEnd])) runEnd += 1;
                const runLength = runEnd - i;
                if (runLength >= 2) {
                    let reading = '';
                    for (let k = i; k < runEnd; k += 1) {
                        const entry = data.jaKanji.get(chars[k]);
                        if (!entry) {
                            reading += chars[k];
                        } else {
                            const first = entry.on[0] || (entry.kun[0] && entry.kun[0].stem) || '';
                            reading += first || chars[k];
                        }
                    }
                    addToken(reading);
                    i = runEnd;
                    continue;
                }

                const entry = data.jaKanji.get(ch);
                if (!entry) {
                    addToken(ch);
                    i += 1;
                    continue;
                }

                let kanaEnd = i + 1;
                while (kanaEnd < chars.length && isKana(chars[kanaEnd])) kanaEnd += 1;
                const followingKana = chars.slice(i + 1, kanaEnd).join('');
                const followingRomaji = followingKana ? romanizeKana(followingKana) : '';
                if (followingRomaji && entry.kun.length) {
                    let best = null;
                    let bestScore = 0;
                    for (const reading of entry.kun) {
                        if (!reading.okuri) continue;
                        const score = commonPrefix(reading.okuri, followingRomaji);
                        if (score > bestScore) {
                            best = reading;
                            bestScore = score;
                        }
                    }
                    if (best) {
                        addToken(best.stem + followingRomaji);
                        i = kanaEnd;
                        continue;
                    }
                }

                const standalone = entry.kun.length
                    ? (entry.kun[0].stem || entry.kun[0].okuri)
                    : (entry.on[0] || '');
                addToken(standalone || ch);
                i += 1;
                continue;
            }

            if (isKana(ch)) {
                let end = i;
                while (end < chars.length && isKana(chars[end])) end += 1;
                const kanaText = chars.slice(i, end).join('');
                let kanaReading = romanizeKana(kanaText) || kanaText;
                if (kanaText === 'は') kanaReading = 'wa';
                else if (kanaText === 'へ') kanaReading = 'e';
                else if (kanaText === 'を') kanaReading = 'o';
                addToken(kanaReading);
                i = end;
                continue;
            }

            if (/\s/.test(ch)) {
                needSpace = true;
            } else if (/[A-Za-z0-9]/.test(ch)) {
                addToken(ch);
            } else {
                addPunctuation(ch);
            }
            i += 1;
        }
        return out.trim();
    }

    function chineseFallback(text) {
        const data = hanData();
        if (!data.pinyinChars.size) return '';
        const chars = Array.from(String(text || '').trim());
        let out = '';
        let sawHan = false;

        function appendReading(reading) {
            const syllables = String(reading || '').trim().split(/\s+/).filter(Boolean);
            for (const syllable of syllables) {
                if (out && !/[\s([{'"“‘（【「『]$/.test(out.slice(-1))) out += ' ';
                out += syllable;
            }
        }

        let i = 0;
        while (i < chars.length) {
            if (data.pinyinPhrases.size) {
                const maxLen = Math.min(data.pinyinPhraseMax, chars.length - i);
                let matched = '';
                for (let len = maxLen; len >= 2; len -= 1) {
                    const candidate = chars.slice(i, i + len).join('');
                    if (data.pinyinPhrases.has(candidate)) {
                        matched = candidate;
                        break;
                    }
                }
                if (matched) {
                    appendReading(data.pinyinPhrases.get(matched));
                    sawHan = true;
                    i += Array.from(matched).length;
                    continue;
                }
            }

            const ch = chars[i];
            if (data.pinyinChars.has(ch)) {
                appendReading(data.pinyinChars.get(ch));
                sawHan = true;
                i += 1;
                continue;
            }
            if (isHan(ch)) {
                sawHan = true;
                if (out && !/\s$/.test(out)) out += ' ';
                out += ch;
                i += 1;
                continue;
            }
            if (/\s/.test(ch)) {
                if (out && !/\s$/.test(out)) out += ' ';
            } else if (/[A-Za-z0-9]/.test(ch)) {
                if (out && !/\s$/.test(out)) out += ' ';
                out += ch;
            } else {
                out = out.replace(/\s+$/, '');
                out += phoneticPunctuation(ch);
            }
            i += 1;
        }

        if (!sawHan) return '';
        return out.trim().replace(/\s+([,.;:!?])/g, '$1');
    }

    const HANGUL_INITIAL = ['g', 'kk', 'n', 'd', 'tt', 'r', 'm', 'b', 'pp', 's', 'ss', '', 'j', 'jj', 'ch', 'k', 't', 'p', 'h'];
    const HANGUL_MEDIAL = ['a', 'ae', 'ya', 'yae', 'eo', 'e', 'yeo', 'ye', 'o', 'wa', 'wae', 'oe', 'yo', 'u', 'wo', 'we', 'wi', 'yu', 'eu', 'ui', 'i'];
    const HANGUL_FINAL = ['', 'k', 'k', 'ks', 'n', 'nj', 'nh', 't', 'l', 'lk', 'lm', 'lb', 'ls', 'lt', 'lp', 'lh', 'm', 'p', 'bs', 't', 't', 'ng', 't', 't', 'k', 't', 'p', 't'];

    function koreanFallback(text) {
        let sawHangul = false;
        let out = '';
        for (const ch of Array.from(String(text || ''))) {
            const code = ch.codePointAt(0);
            if (code >= 0xAC00 && code <= 0xD7A3) {
                sawHangul = true;
                const offset = code - 0xAC00;
                const initial = Math.floor(offset / 588);
                const medial = Math.floor((offset % 588) / 28);
                const final = offset % 28;
                out += HANGUL_INITIAL[initial] + HANGUL_MEDIAL[medial] + HANGUL_FINAL[final];
            } else if (code >= 0x1100 && code <= 0x11FF) {
                sawHangul = true;
            } else {
                out += ch;
            }
        }
        return sawHangul ? out.trim() : '';
    }

    const CYRILLIC = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo',
        'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
        'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
        'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch',
        'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
        'і': 'i', 'ї': 'yi', 'є': 'ye', 'ґ': 'g', 'ў': 'u',
        'ј': 'j', 'љ': 'lj', 'њ': 'nj', 'ћ': 'c', 'ђ': 'dj', 'џ': 'dz',
    };

    const GREEK = {
        'α': 'a', 'β': 'v', 'γ': 'g', 'δ': 'd', 'ε': 'e', 'ζ': 'z', 'η': 'i',
        'θ': 'th', 'ι': 'i', 'κ': 'k', 'λ': 'l', 'μ': 'm', 'ν': 'n', 'ξ': 'x',
        'ο': 'o', 'π': 'p', 'ρ': 'r', 'σ': 's', 'ς': 's', 'τ': 't', 'υ': 'y',
        'φ': 'f', 'χ': 'ch', 'ψ': 'ps', 'ω': 'o',
    };

    function mapAlphabetFallback(text, map, rangeRe) {
        if (!rangeRe.test(text)) return '';
        let out = '';
        let source = String(text || '');
        try {
            source = source.normalize('NFD').replace(/[\u0300-\u036f]/g, '');
        } catch (e) { /* String.normalize is optional */ }
        for (const ch of Array.from(source)) {
            const lower = ch.toLowerCase();
            if (Object.prototype.hasOwnProperty.call(map, lower)) {
                const mapped = map[lower];
                const isUpper = ch !== lower && ch === ch.toUpperCase() && ch !== ch.toLowerCase();
                out += isUpper && mapped ? mapped[0].toUpperCase() + mapped.slice(1) : mapped;
            } else {
                out += ch;
            }
        }
        return out.trim();
    }

    function fallback(text, langCode) {
        const content = String(text || '').trim();
        if (!content) return '';
        const lang = normalizeLanguage(langCode);
        if (lang === 'ja') return japaneseFallback(content);
        if (lang === 'zh' || lang === 'yue') return chineseFallback(content);
        if (lang === 'ko') return koreanFallback(content);
        if (['ru', 'uk', 'bg', 'sr', 'mk', 'be', 'kk', 'ky', 'mn'].includes(lang)) {
            return mapAlphabetFallback(content, CYRILLIC, /[\u0400-\u04FF]/);
        }
        if (lang === 'el') return mapAlphabetFallback(content, GREEK, /[\u0370-\u03FF]/);
        return '';
    }

    function forMessage(text, langCode, phonetic) {
        const provided = String(phonetic || '').trim();
        if (provided) return provided;
        return fallback(text, langCode);
    }

    function promptRules() {
        return [
            '- Output the translated text first',
            '- If the translated text contains non-Latin characters, add a line after the translation exactly like: Pronunciation: <pronunciation written in Latin letters>',
            '- Use Hepburn romaji for Japanese (including Kanji), Hanyu Pinyin with tone marks for Chinese, and Revised Romanization for Korean',
            '- If the source text contains non-Latin characters, add a line after that exactly like: Source pronunciation: <pronunciation written in Latin letters>',
            '- Do not add any other notes, labels, or explanations',
        ];
    }

    window.Phonetics = {
        needs,
        split,
        fallback,
        forMessage,
        promptRules,
    };
})();
