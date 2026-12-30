/* Curated OPUS-MT offline translation manager (Transformers.js + ONNX WASM).
 *
 * Works identically on the Docker server edition, Desktop Host edition and the
 * Online Version PWA. Requires no GPU, no COOP/COEP headers and no
 * backend: the runtime is vendored under static/vendor/transformers/ and each
 * curated bidirectional language pair is downloaded once into Cache Storage
 * ("transformers-cache") so it keeps working offline.
 *
 * window.OpusMT API
 *   support()                                        -> { supported, reason }
 *   pairs()                                          -> curated pair list with cache/load flags
 *   pairForLanguages(src, tgt)                       -> best matching pair id (defaults to 'en-ja')
 *   normalizeLanguage(code)                          -> base 2-letter code or ''
 *   resolveSourceLanguage(text, src, tgt, counter)   -> resolved source language code
 *   resolveSteps(src, tgt, options?)                 -> [{ id, pairId, prefix, from, to }] | null
 *   canTranslate(src, tgt, options?)                 -> Promise<boolean>
 *   scanCache(force?)                                -> Promise<string[]>
 *   downloadPair(pairId, onEvent?)                   -> Promise<snapshot>
 *   translate(options)                               -> Promise<{ success, translated_text, ... }>
 *   unload()                                         -> void
 *   removePair(pairId)                               -> Promise<boolean>
 *   snapshot()                                       -> current UI state
 */
(function () {
    'use strict';

    const WORKER_PATH = 'static/opus-mt-worker.js';
    const VENDOR_BASE = 'static/vendor/transformers/';
    const VENDOR_FILES = [
        'transformers.min.js',
        'ort-wasm-simd-threaded.jsep.mjs',
        'ort-wasm-simd-threaded.jsep.wasm',
    ];
    const HF_CACHE_NAME = 'transformers-cache';

    // Every pair below has been verified on Hugging Face with both
    // onnx/encoder_model_quantized.onnx and
    // onnx/decoder_model_merged_quantized.onnx publicly accessible.
    // Notes:
    //  - en->ja uses Kadonox/fugumt-en-ja-onnx because Xenova/opus-mt-en-jap
    //    produces garbled Bible-corpus output in Transformers.js WASM testing.
    //  - Xenova/opus-mt-en-pt and pt-en returned HTTP 401 and are excluded.
    const PAIRS = [
        {
            id: 'en-ja',
            label: 'English \u2194 Japanese',
            a: 'en',
            b: 'ja',
            forwardModel: 'Kadonox/fugumt-en-ja-onnx',
            reverseModel: 'Xenova/opus-mt-ja-en',
            approxMb: 242,
            forwardPrefix: '',
            reversePrefix: '',
        },
        {
            id: 'en-es',
            label: 'English \u2194 Spanish',
            a: 'en',
            b: 'es',
            forwardModel: 'Xenova/opus-mt-en-es',
            reverseModel: 'Xenova/opus-mt-es-en',
            approxMb: 216,
            forwardPrefix: '',
            reversePrefix: '',
        },
        {
            id: 'en-fr',
            label: 'English \u2194 French',
            a: 'en',
            b: 'fr',
            forwardModel: 'Xenova/opus-mt-en-fr',
            reverseModel: 'Xenova/opus-mt-fr-en',
            approxMb: 205,
            forwardPrefix: '',
            reversePrefix: '',
        },
        {
            id: 'en-de',
            label: 'English \u2194 German',
            a: 'en',
            b: 'de',
            forwardModel: 'Xenova/opus-mt-en-de',
            reverseModel: 'Xenova/opus-mt-de-en',
            approxMb: 202,
            forwardPrefix: '',
            reversePrefix: '',
        },
        {
            id: 'en-it',
            label: 'English \u2194 Italian',
            a: 'en',
            b: 'it',
            forwardModel: 'Xenova/opus-mt-en-it',
            reverseModel: 'Xenova/opus-mt-it-en',
            approxMb: 245,
            forwardPrefix: '',
            reversePrefix: '',
        },
        {
            id: 'en-ru',
            label: 'English \u2194 Russian',
            a: 'en',
            b: 'ru',
            forwardModel: 'Xenova/opus-mt-en-ru',
            reverseModel: 'Xenova/opus-mt-ru-en',
            approxMb: 211,
            forwardPrefix: '',
            reversePrefix: '',
        },
        {
            id: 'en-uk',
            label: 'English \u2194 Ukrainian',
            a: 'en',
            b: 'uk',
            forwardModel: 'Xenova/opus-mt-en-uk',
            reverseModel: 'Xenova/opus-mt-uk-en',
            approxMb: 209,
            forwardPrefix: '',
            reversePrefix: '',
        },
        {
            id: 'en-zh',
            label: 'English \u2194 Chinese (Simplified)',
            a: 'en',
            b: 'zh',
            forwardModel: 'Xenova/opus-mt-en-zh',
            reverseModel: 'Xenova/opus-mt-zh-en',
            approxMb: 216,
            forwardPrefix: '>>cmn_Hans<< ',
            reversePrefix: '',
        },
        {
            id: 'en-ar',
            label: 'English \u2194 Arabic',
            a: 'en',
            b: 'ar',
            forwardModel: 'Xenova/opus-mt-en-ar',
            reverseModel: 'Xenova/opus-mt-ar-en',
            approxMb: 211,
            forwardPrefix: '>>ara<< ',
            reversePrefix: '',
        },
        {
            id: 'en-hi',
            label: 'English \u2194 Hindi',
            a: 'en',
            b: 'hi',
            forwardModel: 'Xenova/opus-mt-en-hi',
            reverseModel: 'Xenova/opus-mt-hi-en',
            approxMb: 209,
            forwardPrefix: '',
            reversePrefix: '',
        },
    ];

    const PAIR_BY_ID = {};
    const MODELS = {};
    PAIRS.forEach((pair) => {
        PAIR_BY_ID[pair.id] = pair;
        MODELS[`${pair.a}-${pair.b}`] = {
            id: pair.forwardModel,
            pairId: pair.id,
            prefix: pair.forwardPrefix || '',
            from: pair.a,
            to: pair.b,
        };
        MODELS[`${pair.b}-${pair.a}`] = {
            id: pair.reverseModel,
            pairId: pair.id,
            prefix: pair.reversePrefix || '',
            from: pair.b,
            to: pair.a,
        };
    });

    const state = {
        status: 'idle',     // idle | unsupported | loading | ready | error
        activePair: '',
        loadingPair: '',
        progress: 0,
        line: '',
        error: '',
        cachedModels: null, // string[] | null (null = not scanned yet)
        loadedModels: [],
        supported: null,
        reason: '',
    };

    let worker = null;
    let reqSeq = 0;
    const pending = new Map();
    let scanPromise = null;

    function emit(onEvent) {
        if (typeof onEvent === 'function') {
            try { onEvent(snapshot()); } catch (_e) { /* listener must not break flow */ }
        }
    }

    function snapshot() {
        return {
            status: state.status,
            activePair: state.activePair,
            loadingPair: state.loadingPair,
            progress: state.progress,
            line: state.line,
            error: state.error,
            cachedModels: state.cachedModels ? state.cachedModels.slice() : null,
            loadedModels: state.loadedModels.slice(),
            supported: state.supported,
            reason: state.reason,
        };
    }

    function support() {
        const hasWasm = typeof WebAssembly === 'object' && typeof WebAssembly.instantiate === 'function';
        const hasWorker = typeof Worker === 'function';
        if (!hasWasm) {
            state.supported = false;
            state.reason = 'WebAssembly is not available in this browser.';
        } else if (!hasWorker) {
            state.supported = false;
            state.reason = 'Web Workers are not available in this browser.';
        } else {
            state.supported = true;
            state.reason = '';
        }
        if (!state.supported && state.status === 'idle') {
            state.status = 'unsupported';
            state.error = state.reason;
        }
        return { supported: state.supported, reason: state.reason };
    }

    function assetVersion() {
        if (typeof document === 'undefined') return '';
        const meta = document.querySelector('meta[name="lt-asset-version"]');
        return meta ? (meta.getAttribute('content') || '') : '';
    }

    function resolvedUrl(relPath) {
        const base = typeof document !== 'undefined' ? document.baseURI : self.location.href;
        const url = new URL(relPath, base).href;
        const ver = assetVersion();
        return ver ? `${url}?v=${encodeURIComponent(ver)}` : url;
    }

    function normalizeLanguage(code) {
        const raw = String(code || '').trim().toLowerCase().replace(/_/g, '-');
        if (!raw || raw === 'auto') return '';
        const base = raw.split('-')[0];
        if (base === 'jpn' || base === 'jap') return 'ja';
        if (base === 'cmn' || base === 'yue' || base === 'zho') return 'zh';
        if (base === 'eng') return 'en';
        return base;
    }

    function resolveSourceLanguage(text, srcLang, tgtLang, counterpartLang) {
        const src = normalizeLanguage(srcLang);
        if (src) return src;
        const tgt = normalizeLanguage(tgtLang);
        const other = normalizeLanguage(counterpartLang);
        const sample = String(text || '');

        if (/[\u3040-\u30ff]/.test(sample)) return 'ja';
        if (/[\uac00-\ud7af]/.test(sample)) return 'ko';
        if (/[\u4e00-\u9fff]/.test(sample)) {
            if (tgt !== 'ja' && other === 'ja') return 'ja';
            if (tgt !== 'zh' && other === 'zh') return 'zh';
            const cache = cachedSet();
            if (tgt !== 'ja' && cache.has(MODELS['ja-en'].id) && !cache.has(MODELS['zh-en'].id)) {
                return 'ja';
            }
            return 'zh';
        }
        if (/[\u0400-\u04ff]/.test(sample)) {
            if (/[іїєґІЇЄҐ]/.test(sample)) return 'uk';
            if (tgt !== 'uk' && other === 'uk') return 'uk';
            return 'ru';
        }
        if (/[\u0600-\u06ff]/.test(sample)) return 'ar';
        if (/[\u0900-\u097f]/.test(sample)) return 'hi';

        if (other && other !== tgt && /^[A-Za-z0-9\s.,!?;:'"()\-]+$/.test(sample)) {
            // If the user explicitly paired e.g. French <-> Japanese and left
            // French on Auto Detect, prefer the counterpart language over 'en'.
            if (other !== 'ja' && other !== 'zh' && other !== 'ar' && other !== 'hi' && other !== 'ru' && other !== 'uk') {
                return other;
            }
        }
        if (tgt !== 'en') return 'en';
        return other || 'en';
    }

    function cachedSet() {
        return new Set(state.cachedModels || []);
    }

    function resolveSteps(srcLang, tgtLang, options) {
        const opts = options || {};
        const cachedOnly = !!opts.cachedOnly;
        const src = normalizeLanguage(srcLang);
        const tgt = normalizeLanguage(tgtLang);
        if (!src || !tgt || src === tgt) return null;

        const cache = cachedOnly ? cachedSet() : null;
        const isUsable = (step) => !!step && (!cache || cache.has(step.id));

        const direct = MODELS[`${src}-${tgt}`];
        if (isUsable(direct)) return [direct];

        if (src !== 'en' && tgt !== 'en') {
            const first = MODELS[`${src}-en`];
            const second = MODELS[`en-${tgt}`];
            if (isUsable(first) && isUsable(second)) {
                return [first, second];
            }
        }
        return null;
    }

    function pairForLanguages(srcLang, tgtLang) {
        const a = normalizeLanguage(srcLang);
        const b = normalizeLanguage(tgtLang);
        for (const pair of PAIRS) {
            if ((a === pair.a && b === pair.b) || (a === pair.b && b === pair.a)) {
                return pair.id;
            }
        }
        for (const pair of PAIRS) {
            if (a === pair.b || b === pair.b) {
                return pair.id;
            }
        }
        return PAIRS[0].id;
    }

    function pairs() {
        const cache = cachedSet();
        const loadedSet = new Set(state.loadedModels);
        return PAIRS.map((pair) => {
            const forwardCached = cache.has(pair.forwardModel);
            const reverseCached = cache.has(pair.reverseModel);
            return Object.assign({}, pair, {
                forwardCached,
                reverseCached,
                cached: forwardCached && reverseCached,
                loaded: loadedSet.has(pair.forwardModel) || loadedSet.has(pair.reverseModel),
            });
        });
    }

    function labelForPair(pairId) {
        const pair = PAIR_BY_ID[pairId];
        return pair ? pair.label : pairId;
    }

    function isModelCompleteInUrls(modelId, urls) {
        const needle = `/${modelId}/`;
        let hasEncoder = false;
        let hasDecoder = false;
        for (const url of urls) {
            if (url.indexOf(needle) === -1) continue;
            if (/\/onnx\/encoder_model[^/]*\.onnx(?:[?#]|$)/.test(url)) hasEncoder = true;
            if (/\/onnx\/decoder_model[^/]*\.onnx(?:[?#]|$)/.test(url)) hasDecoder = true;
            if (hasEncoder && hasDecoder) return true;
        }
        return false;
    }

    function scanCache(force) {
        if (state.cachedModels && !force) {
            return Promise.resolve(state.cachedModels.slice());
        }
        if (scanPromise && !force) return scanPromise;

        scanPromise = (async () => {
            const found = [];
            try {
                if (typeof caches === 'undefined') {
                    state.cachedModels = [];
                    return [];
                }
                const keys = await caches.keys();
                if (!keys.includes(HF_CACHE_NAME)) {
                    state.cachedModels = [];
                    return [];
                }
                const cache = await caches.open(HF_CACHE_NAME);
                const requests = await cache.keys();
                const urls = requests.map((req) => req.url || '');
                const allModelIds = new Set(Object.values(MODELS).map((m) => m.id));
                allModelIds.forEach((modelId) => {
                    if (isModelCompleteInUrls(modelId, urls)) {
                        found.push(modelId);
                    }
                });
            } catch (_e) {
                /* private browsing / blocked storage */
            }
            state.cachedModels = found;
            return found.slice();
        })().finally(() => {
            scanPromise = null;
        });

        return scanPromise;
    }

    async function canTranslate(srcLang, tgtLang, options) {
        const opts = options || {};
        if (!support().supported) return false;
        if (opts.cachedOnly && !state.cachedModels) {
            await scanCache();
        }
        const src = resolveSourceLanguage(opts.text || '', srcLang, tgtLang, opts.counterpartLang || '');
        const tgt = normalizeLanguage(tgtLang);
        if (!tgt || src === tgt) return false;
        return !!resolveSteps(src, tgt, { cachedOnly: !!opts.cachedOnly });
    }

    function applyGlossarySubstitution(text, glossaryTerms) {
        const terms = Array.isArray(glossaryTerms) ? glossaryTerms : [];
        let out = String(text || '');
        const placeholders = [];
        terms.forEach((term, index) => {
            const from = term && term.source_term ? String(term.source_term).trim() : '';
            const to = term && term.target_term ? String(term.target_term).trim() : '';
            if (!from || !to || !out.includes(from)) return;
            const token = `__GLOSS_${index}__`;
            out = out.split(from).join(token);
            placeholders.push([token, to]);
        });
        return { text: out, placeholders };
    }

    function restoreGlossarySubstitution(text, placeholders) {
        let out = String(text || '');
        if (!Array.isArray(placeholders) || !placeholders.length) return out;
        placeholders.forEach(([token, to]) => {
            out = out.split(token).join(to);
        });
        return out.replace(/__GLOSS_\d+__/g, '').trim();
    }

    function ensureWorker() {
        if (worker) return worker;
        const sup = support();
        if (!sup.supported) {
            throw new Error(sup.reason || 'OPUS-MT is not supported in this browser.');
        }
        worker = new Worker(resolvedUrl(WORKER_PATH), { type: 'module' });
        worker.addEventListener('message', (event) => {
            const msg = event.data || {};
            const entry = pending.get(msg.id);
            if (!entry) return;
            if (msg.type === 'progress') {
                if (typeof entry.onProgress === 'function') {
                    entry.onProgress(msg);
                }
                return;
            }
            if (msg.type === 'result') {
                pending.delete(msg.id);
                if (Array.isArray(msg.loadedModels)) {
                    state.loadedModels = msg.loadedModels.slice();
                }
                if (msg.ok) {
                    entry.resolve(msg);
                } else {
                    entry.reject(new Error(msg.error || 'OPUS-MT worker error.'));
                }
            }
        });
        worker.addEventListener('error', (event) => {
            const err = new Error((event && event.message) || 'OPUS-MT worker failed to load.');
            pending.forEach((entry) => entry.reject(err));
            pending.clear();
            worker = null;
            state.loadedModels = [];
            state.status = 'error';
            state.error = err.message;
        });
        return worker;
    }

    function callWorker(payload, onProgress) {
        const w = ensureWorker();
        const id = ++reqSeq;
        return new Promise((resolve, reject) => {
            pending.set(id, { resolve, reject, onProgress });
            w.postMessage(Object.assign({ id }, payload));
        });
    }

    // Touch the vendored runtime files once through fetch() so the Service
    // Worker caches them immediately for offline PWA reloads.
    async function warmVendorRuntime() {
        if (typeof fetch !== 'function') return;
        const base = typeof document !== 'undefined' ? document.baseURI : self.location.href;
        for (const name of VENDOR_FILES) {
            const url = new URL(VENDOR_BASE + name, base).href;
            try {
                const res = await fetch(url, { cache: 'default' });
                if (res.ok && res.body && typeof res.body.cancel === 'function') {
                    await res.body.cancel();
                }
            } catch (_e) {
                /* worker import will surface any real failure */
            }
        }
    }

    function makeAggregateProgress(stepIndex, totalSteps, onEvent) {
        const fileProgress = new Map();
        return (info) => {
            if (!info) return;
            const file = info.file || '';
            if (file && typeof info.progress === 'number') {
                fileProgress.set(file, Math.max(0, Math.min(100, info.progress)));
            } else if (info.status === 'ready' && file) {
                fileProgress.set(file, 100);
            }
            let stepPct = 0;
            if (fileProgress.size) {
                let sum = 0;
                fileProgress.forEach((v) => { sum += v; });
                stepPct = sum / fileProgress.size;
            } else if (info.status === 'ready') {
                stepPct = 100;
            }
            const totalPct = Math.round(((stepIndex * 100) + stepPct) / totalSteps);
            state.progress = Math.max(state.progress, Math.min(99, totalPct));
            const label = info.file
                ? `${info.status === 'done' ? 'Cached' : 'Downloading'} ${info.file}`
                : (info.status || 'Loading model…');
            state.line = `[${stepIndex + 1}/${totalSteps}] ${label}`;
            emit(onEvent);
        };
    }

    async function downloadPair(pairId, onEvent) {
        const pair = PAIR_BY_ID[pairId];
        if (!pair) {
            throw new Error('Unknown OPUS-MT language pair: ' + String(pairId));
        }
        const sup = support();
        if (!sup.supported) {
            state.status = 'unsupported';
            state.error = sup.reason;
            emit(onEvent);
            throw new Error(sup.reason);
        }

        state.status = 'loading';
        state.loadingPair = pairId;
        state.progress = 1;
        state.line = 'Preparing local WASM runtime…';
        state.error = '';
        emit(onEvent);

        try {
            await warmVendorRuntime();
            const models = [pair.forwardModel, pair.reverseModel];
            for (let i = 0; i < models.length; i++) {
                state.line = `[${i + 1}/2] Loading ${models[i]}…`;
                emit(onEvent);
                await callWorker(
                    { type: 'load', modelId: models[i] },
                    makeAggregateProgress(i, models.length, onEvent)
                );
            }
            await scanCache(true);
            state.status = 'ready';
            state.activePair = pairId;
            state.loadingPair = '';
            state.progress = 100;
            state.line = `${pair.label} ready offline.`;
            state.error = '';
            emit(onEvent);
            return snapshot();
        } catch (error) {
            state.status = 'error';
            state.loadingPair = '';
            state.error = (error && error.message) ? error.message : String(error);
            state.line = state.error;
            emit(onEvent);
            throw error;
        }
    }

    async function translate(options) {
        const opts = options || {};
        const text = String(opts.text || '').trim();
        if (!text) {
            return { success: false, error: 'No text to translate.', engine: 'opus_mt' };
        }
        const sup = support();
        if (!sup.supported) {
            return { success: false, error: sup.reason, engine: 'opus_mt' };
        }

        const src = resolveSourceLanguage(text, opts.sourceLanguage, opts.targetLanguage, opts.counterpartLanguage);
        const tgt = normalizeLanguage(opts.targetLanguage);
        if (!tgt) {
            return { success: false, error: 'Target language is required.', engine: 'opus_mt' };
        }
        if (src === tgt) {
            return {
                success: true,
                translated_text: text,
                source_language: src,
                target_language: tgt,
                engine: 'opus_mt',
            };
        }

        if (opts.cachedOnly && !state.cachedModels) {
            await scanCache();
        }
        const steps = resolveSteps(src, tgt, { cachedOnly: !!opts.cachedOnly });
        if (!steps) {
            return {
                success: false,
                error: `No offline OPUS-MT model is available for ${src} \u2192 ${tgt}. Download a matching pair in Settings \u2192 Translation.`,
                engine: 'opus_mt',
            };
        }

        const prepared = applyGlossarySubstitution(text, opts.glossaryTerms);
        let current = prepared.text;

        try {
            state.status = 'loading';
            state.error = '';
            for (let i = 0; i < steps.length; i++) {
                const step = steps[i];
                const res = await callWorker(
                    {
                        type: 'translate',
                        modelId: step.id,
                        text: current,
                        prefix: step.prefix || '',
                    },
                    (info) => {
                        if (typeof opts.onProgress === 'function') {
                            opts.onProgress(info);
                        }
                    }
                );
                current = res.translated_text || '';
                state.activePair = step.pairId;
            }
            const finalText = restoreGlossarySubstitution(current, prepared.placeholders);
            state.status = 'ready';
            state.progress = 100;
            state.line = '';
            void scanCache(true);
            return {
                success: true,
                translated_text: finalText,
                source_language: src,
                target_language: tgt,
                engine: 'opus_mt',
            };
        } catch (error) {
            const msg = (error && error.message) ? error.message : String(error);
            state.status = 'error';
            state.error = msg;
            return {
                success: false,
                error: msg,
                source_language: src,
                target_language: tgt,
                engine: 'opus_mt',
            };
        }
    }

    function unload() {
        if (worker) {
            const w = worker;
            worker = null;
            try { w.postMessage({ id: ++reqSeq, type: 'unload' }); } catch (_e) { /* ignore */ }
            // Terminate immediately so WASM linear memory is released on mobile/iOS.
            try { w.terminate(); } catch (_e) { /* ignore */ }
        }
        pending.forEach((entry) => entry.reject(new Error('OPUS-MT model unloaded.')));
        pending.clear();
        state.loadedModels = [];
        state.loadingPair = '';
        state.progress = 0;
        state.line = '';
        if (state.status !== 'unsupported') {
            state.status = 'idle';
        }
    }

    async function removePair(pairId) {
        const pair = PAIR_BY_ID[pairId];
        if (!pair) return false;

        if (state.activePair === pairId
            || state.loadedModels.includes(pair.forwardModel)
            || state.loadedModels.includes(pair.reverseModel)) {
            unload();
        }

        let removed = false;
        try {
            if (typeof caches !== 'undefined') {
                const keys = await caches.keys();
                if (keys.includes(HF_CACHE_NAME)) {
                    const cache = await caches.open(HF_CACHE_NAME);
                    const requests = await cache.keys();
                    const needles = [`/${pair.forwardModel}/`, `/${pair.reverseModel}/`];
                    for (const req of requests) {
                        const url = req.url || '';
                        if (needles.some((needle) => url.indexOf(needle) !== -1)) {
                            const ok = await cache.delete(req);
                            if (ok) removed = true;
                        }
                    }
                }
            }
        } catch (_e) {
            /* ignore storage errors */
        }

        if (state.activePair === pairId) state.activePair = '';
        await scanCache(true);
        return removed;
    }

    window.OpusMT = {
        PAIRS,
        support,
        pairs,
        pairForLanguages,
        labelForPair,
        normalizeLanguage,
        resolveSourceLanguage,
        resolveSteps,
        canTranslate,
        scanCache,
        downloadPair,
        translate,
        unload,
        removePair,
        snapshot,
        _test: {
            applyGlossarySubstitution,
            restoreGlossarySubstitution,
            isModelCompleteInUrls,
        },
    };
})();
