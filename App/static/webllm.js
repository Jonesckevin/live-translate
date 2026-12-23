/* WebLLM provider – translation that runs in this browser tab.
 *
 * WebLLM executes a quantised LLM with WebGPU, so the words never leave the
 * machine and no server, install or account is involved. The runtime is served
 * from /static/vendor/webllm (vendored, cached by the service worker) and the
 * weights are downloaded once into the browser's Cache Storage, where they
 * survive reloads, restarts and going offline.
 *
 * This file is deliberately independent of app.js: it knows how to load a
 * model and translate a string, and app.js decides when to call it. That keeps
 * the "in-browser or server-side?" branch in one place.
 *
 * window.WebLLM API
 *   support()                     -> {supported, reason, adapter}
 *   catalog()                     -> [{id, label, size_gb, note, cached}]
 *   modelsInRuntime()             -> Promise<string[]> ids this runtime ships
 *   scanCache(force?)             -> Promise<string[]> cached ids
 *   load(modelId, onEvent?)       -> Promise<snapshot>
 *   translate(options)            -> Promise<{success, translated_text, error, engine}>
 *   cancel()                      -> interrupt a running generation
 *   unload()                      -> free GPU memory (weights stay cached)
 *   remove(modelId)               -> delete downloaded weights
 *   snapshot()                    -> current state for the UI
 */
(function () {
    'use strict';

    const RUNTIME_PATH = '/static/vendor/webllm/web-llm.js';
    const CACHE_PREFIXES = ['webllm', 'mlc', 'tvm'];

    // Versioned so a new vendored runtime is fetched after an ASSET_VERSION bump
    // instead of being served from the HTTP cache. The version comes from a meta
    // tag: the app's CSP forbids inline scripts.
    function runtimeUrl() {
        const meta = document.querySelector('meta[name="lt-asset-version"]');
        const version = meta ? meta.getAttribute('content') : '';
        return RUNTIME_PATH + (version ? '?v=' + encodeURIComponent(version) : '');
    }

    const state = {
        lib: null,
        libPromise: null,
        engine: null,
        model: '',          // loaded model id
        loading: '',        // model id being downloaded/loaded
        status: 'idle',     // idle | unsupported | loading | ready | error
        progress: 0,        // 0..100
        line: '',           // WebLLM's own progress text
        error: '',
        cached: null,       // ids known to be downloaded (null = not scanned)
        support: null,
    };

    let supportPromise = null;
    let scanPromise = null;

    function emit(onEvent) {
        if (typeof onEvent === 'function') {
            try { onEvent(snapshot()); } catch (e) { /* a listener must not break loading */ }
        }
    }

    function snapshot() {
        return {
            status: state.status,
            model: state.model,
            loading: state.loading,
            progress: state.progress,
            line: state.line,
            error: state.error,
            cached: state.cached ? state.cached.slice() : null,
            supported: state.support ? !!state.support.supported : null,
            reason: state.support ? state.support.reason : '',
        };
    }

    function configDoc() {
        return window.WebLLM_CONFIG || window.appConfig || {};
    }

    function entries() {
        const provider = configDoc().llm?.providers?.webllm;
        const models = provider?.models;
        return Array.isArray(models) ? models.filter((m) => m && m.id) : [];
    }

    function catalog() {
        const cached = state.cached || [];
        return entries().map((m) => Object.assign({}, m, {
            cached: cached.indexOf(m.id) !== -1,
        }));
    }

    function labelFor(id) {
        const entry = entries().find((m) => m.id === id);
        return entry?.label || id;
    }

    // Relative model/model_lib URLs resolve against the page so the same
    // catalogue works on localhost, a LAN address or a public hostname.
    function absoluteUrl(url) {
        if (!url) { return url; }
        try { return new URL(url, document.baseURI).href; } catch (e) { return url; }
    }

    // Catalogue entries that carry `model` + `model_lib` override a model
    // shipped by the runtime (same id, e.g. a locally hosted copy) or add one
    // the runtime does not ship at all (community MLC builds).
    function appConfigFor(mod) {
        const prebuilt = mod?.prebuiltAppConfig || { model_list: [] };
        const base = Array.isArray(prebuilt.model_list) ? prebuilt.model_list : [];
        const overrides = new Map();
        for (const m of entries()) {
            if (m.model && m.model_lib) { overrides.set(m.id, m); }
        }
        if (!overrides.size) { return prebuilt; }

        const list = base.map((item) => {
            const local = overrides.get(item.model_id);
            if (!local) { return item; }
            const patched = Object.assign({}, item, {
                model: absoluteUrl(local.model),
                model_lib: absoluteUrl(local.model_lib),
            });
            if (local.model_manifest) { patched.model_manifest = local.model_manifest; }
            if (local.overrides) { patched.overrides = local.overrides; }
            return patched;
        });
        const known = new Set(list.map((m) => m.model_id));
        for (const m of overrides.values()) {
            if (known.has(m.id)) { continue; }
            const extra = {
                model: absoluteUrl(m.model),
                model_id: m.id,
                model_lib: absoluteUrl(m.model_lib),
                vram_required_MB: Number(m.vram_required_MB) || 0,
                low_resource_required: false,
                overrides: m.overrides || { context_window_size: 4096 },
            };
            if (m.model_manifest) { extra.model_manifest = m.model_manifest; }
            list.push(extra);
        }
        return Object.assign({}, prebuilt, { model_list: list });
    }

    /* ------------------------------------------------------------ config */
    /** Accept the app's config document (app.js calls this after /api/config). */
    function configure(config) {
        if (config && typeof config === 'object') {
            window.WebLLM_CONFIG = config;
            void scanCache();
        }
        return entries().length;
    }

    /* ------------------------------------------------------------ WebGPU */
    async function detect() {
        const gpu = typeof navigator !== 'undefined' ? navigator.gpu : null;
        if (!gpu) {
            return {
                supported: false,
                reason: 'This browser has no WebGPU. Use Chrome, Edge or Chromium 113+, or pick a server-side provider.',
            };
        }
        try {
            const adapter = await gpu.requestAdapter();
            if (!adapter) {
                return {
                    supported: false,
                    reason: 'WebGPU is present but no GPU adapter was offered. Check that hardware acceleration is enabled in the browser settings.',
                };
            }
            let info = null;
            try {
                info = adapter.info || (adapter.requestAdapterInfo ? await adapter.requestAdapterInfo() : null);
            } catch (e) { info = null; }
            const name = [info?.vendor, info?.architecture || info?.description]
                .filter(Boolean).join(' ').trim();
            return { supported: true, reason: '', adapter: name };
        } catch (e) {
            return { supported: false, reason: 'WebGPU could not be initialised: ' + (e?.message || e) };
        }
    }

    function support() {
        if (!supportPromise) {
            supportPromise = detect().then((result) => {
                state.support = result;
                if (!result.supported && state.status === 'idle') {
                    state.status = 'unsupported';
                    state.error = result.reason;
                }
                return result;
            });
        }
        return supportPromise;
    }

    /* ---------------------------------------------------- runtime + cache */
    async function lib() {
        if (state.lib) { return state.lib; }
        if (!state.libPromise) {
            state.libPromise = import(runtimeUrl())
                .then((mod) => { state.lib = mod?.CreateMLCEngine ? mod : (mod?.default || mod); return state.lib; })
                .catch((error) => {
                    state.libPromise = null;
                    throw new Error('The WebLLM runtime could not be loaded: ' + (error?.message || error));
                });
        }
        return state.libPromise;
    }

    /** True when this browser already holds WebLLM weights (any model). */
    async function runtimeCacheExists() {
        try {
            if (typeof caches === 'undefined') { return false; }
            const keys = await caches.keys();
            return keys.some((key) => CACHE_PREFIXES.some((p) => key.toLowerCase().includes(p)));
        } catch (e) {
            return false;
        }
    }

    async function hasModel(id, libModule) {
        const mod = libModule || await lib();
        if (typeof mod.hasModelInCache !== 'function') { return false; }
        try {
            return !!(await mod.hasModelInCache(id, appConfigFor(mod)));
        } catch (e) {
            return false;
        }
    }

    async function modelsInRuntime() {
        const mod = await lib();
        const list = appConfigFor(mod).model_list || [];
        return list.map((m) => m.model_id || m.model || m.id).filter(Boolean);
    }

    /** Which catalog entries are already downloaded. Cheap when nothing is cached. */
    function scanCache(force) {
        if (state.cached && !force) { return Promise.resolve(state.cached.slice()); }
        if (scanPromise && !force) { return scanPromise; }
        scanPromise = (async () => {
            if (!state.lib && !(await runtimeCacheExists())) {
                state.cached = [];
                return [];
            }
            const mod = await lib();
            const found = [];
            const runtimeIds = await modelsInRuntime();
            for (const entry of entries()) {
                if (runtimeIds.length && runtimeIds.indexOf(entry.id) === -1) { continue; }
                if (await hasModel(entry.id, mod)) { found.push(entry.id); }
            }
            state.cached = found;
            return found.slice();
        })().catch(() => {
            state.cached = [];
            return [];
        }).finally(() => { scanPromise = null; });
        return scanPromise;
    }

    /* ------------------------------------------------------------ loading */
    async function load(modelId, onEvent) {
        const id = (modelId || '').trim();
        if (!id) { throw new Error('Choose a model first.'); }

        const ready = await support();
        if (!ready.supported) {
            state.status = 'unsupported';
            state.error = ready.reason;
            emit(onEvent);
            throw new Error(ready.reason);
        }
        if (state.engine && state.model === id) {
            state.status = 'ready';
            emit(onEvent);
            return snapshot();
        }

        state.status = 'loading';
        state.loading = id;
        state.progress = 0;
        state.line = 'preparing';
        state.error = '';
        emit(onEvent);

        try {
            const mod = await lib();
            const runtimeIds = await modelsInRuntime();
            if (runtimeIds.length && runtimeIds.indexOf(id) === -1) {
                throw new Error('The bundled WebLLM runtime does not ship ' + labelFor(id) +
                    '. Update the runtime with host/packaging/fetch_webllm.py.');
            }
            if (state.engine) { unload(); }

            const engine = await mod.CreateMLCEngine(id, {
                appConfig: appConfigFor(mod),
                initProgressCallback: (report) => {
                    const ratio = typeof report?.progress === 'number' ? report.progress : 0;
                    state.progress = Math.max(0, Math.min(100, Math.round(ratio * 100)));
                    state.line = String(report?.text || '').trim();
                    emit(onEvent);
                },
            });
            state.engine = engine;
            state.model = id;
            state.status = 'ready';
            state.progress = 100;
            state.line = 'ready';
            state.loading = '';
            if (!state.cached) { state.cached = []; }
            if (state.cached.indexOf(id) === -1) { state.cached = state.cached.concat(id); }
            emit(onEvent);
            return snapshot();
        } catch (error) {
            state.status = 'error';
            state.error = error?.message || String(error);
            state.loading = '';
            emit(onEvent);
            throw error;
        }
    }

    function unload() {
        const engine = state.engine;
        state.engine = null;
        state.model = '';
        state.status = 'idle';
        state.progress = 0;
        state.line = '';
        if (engine && typeof engine.unload === 'function') {
            try { engine.unload(); } catch (e) { /* already gone */ }
        }
    }

    function cancel() {
        if (state.engine && typeof state.engine.interruptGenerate === 'function') {
            try { state.engine.interruptGenerate(); } catch (e) { /* nothing running */ }
        }
    }

    async function remove(modelId) {
        const id = (modelId || '').trim();
        if (!id) { return false; }
        const mod = await lib();
        if (typeof mod.deleteModelAllInfoInCache !== 'function') { return false; }
        if (state.model === id) { unload(); }
        try {
            await mod.deleteModelAllInfoInCache(id, appConfigFor(mod));
        } catch (e) {
            return false;
        }
        state.cached = (state.cached || []).filter((x) => x !== id);
        return true;
    }

    /* -------------------------------------------------------- translation */
    function buildPrompt(options) {
        const target = options.targetLabel || options.targetLanguage || 'the target language';
        const source = options.sourceLabel || '';
        const lines = [
            'You are a professional translator. Translate the user text into ' + target + '.',
            source ? 'The text is written in ' + source + '.' : '',
            'Rules:',
            options.includePhonetics
                ? '- Output the translation first. If the translation or source text contains non-Latin characters, append on separate lines "Pronunciation: <Latin-letter reading>" for the translation and "Source pronunciation: <Latin-letter reading>" for the source. Use Hepburn romaji for Japanese including Kanji, and Hanyu Pinyin with tone marks for Chinese. Add no other notes.'
                : '- Output only the translation. No notes, labels, quotes or explanation.',
            '- Keep numbers, names, formatting and line breaks as they are.',
            '- Match the tone of the original.',
            options.aiAutoCorrect === false ? '' : '- Silently fix obvious spelling and typing mistakes.',
        ];
        if (options.glossaryTerms?.length) {
            const terms = options.glossaryTerms.slice(0, 40).map((t) => {
                const src = (t.source_term || '').trim();
                const tgt = (t.target_term || '').trim();
                return src && tgt ? '- "' + src + '" must be translated as "' + tgt + '"' : '';
            }).filter(Boolean);
            if (terms.length) {
                lines.push('Required terminology (binding):', ...terms);
            }
        }
        if (options.context?.length) {
            const pairs = options.context.slice(-6).map((item) => {
                const src = (item.source_text || item.source || '').trim();
                const tgt = (item.translated_text || item.translated || '').trim();
                return src && tgt ? src + '  =>  ' + tgt : '';
            }).filter(Boolean);
            if (pairs.length) {
                lines.push('Recent conversation (keep terminology consistent):', ...pairs);
            }
        }
        return lines.filter(Boolean).join('\n');
    }

    function clean(text) {
        let out = String(text || '').trim();
        out = out.replace(/<think>[\s\S]*?<\/think>/gi, '');
        out = out.replace(/<\|?im_(?:start|end)\|?>/g, '');
        out = out.replace(/^\s*(?:translation|translated text)\s*[:：]\s*/i, '');
        out = out.replace(/^```[a-z]*\n?([\s\S]*?)```$/i, '$1');
        return out.trim();
    }

    async function complete(options) {
        const opts = options || {};
        const model = String(opts.model || state.model || '').trim();
        if (!model) {
            return { success: false, error: 'Choose a WebLLM model in Settings → Translation.' };
        }
        try {
            if (!state.engine || state.model !== model) {
                await load(model, opts.onEvent);
            }
            const response = await state.engine.chat.completions.create({
                messages: [
                    { role: 'system', content: String(opts.systemPrompt || '') },
                    { role: 'user', content: String(opts.userPrompt || '') },
                ],
                temperature: Number.isFinite(opts.temperature) ? opts.temperature : 0.2,
                max_tokens: Math.min(8192, Math.max(256, Number(opts.maxTokens) || 2048)),
                stream: false,
            });
            const content = clean(response?.choices?.[0]?.message?.content);
            if (!content) {
                return { success: false, error: 'The in-browser model returned no text.' };
            }
            return { success: true, content, engine: 'llm:webllm' };
        } catch (error) {
            const message = error?.message || String(error);
            state.status = state.engine ? 'ready' : 'error';
            state.error = message;
            return { success: false, error: message };
        }
    }

    async function translate(options) {
        const opts = options || {};
        const text = (opts.text || '').trim();
        if (!text) { return { success: true, translated_text: '', engine: 'llm:webllm' }; }
        const model = (opts.model || state.model || '').trim();
        if (!model) {
            return { success: false, error: 'No in-browser model is loaded. Choose one in Settings → Translation.', engine: 'llm:webllm' };
        }
        try {
            if (!state.engine || state.model !== model) {
                await load(model, opts.onEvent);
            }
            const prompt = buildPrompt(opts);
            const response = await state.engine.chat.completions.create({
                messages: [
                    { role: 'system', content: prompt },
                    { role: 'user', content: text },
                ],
                temperature: 0.2,
                max_tokens: Math.min(4096, Math.max(256, text.length * 4 + (opts.includePhonetics ? 160 : 0))),
                stream: false,
            });
            let content = clean(response?.choices?.[0]?.message?.content);
            let translatedPhonetic = '';
            let sourcePhonetic = '';
            if (content && opts.includePhonetics && window.Phonetics) {
                const parsed = window.Phonetics.split(content);
                content = parsed.text || content;
                translatedPhonetic = parsed.translatedPhonetic || '';
                sourcePhonetic = parsed.sourcePhonetic || '';
            }
            if (!content) {
                return { success: false, error: 'The in-browser model returned no text.', engine: 'llm:webllm' };
            }
            return {
                success: true,
                translated_text: content,
                translated_phonetic: translatedPhonetic,
                source_phonetic: sourcePhonetic,
                engine: 'llm:webllm',
            };
        } catch (error) {
            const message = error?.message || String(error);
            state.status = state.engine ? 'ready' : 'error';
            state.error = message;
            return { success: false, error: message, engine: 'llm:webllm' };
        }
    }

    window.WebLLM = {
        configure,
        support,
        catalog,
        modelsInRuntime,
        scanCache,
        load,
        unload,
        cancel,
        remove,
        complete,
        translate,
        snapshot,
        labelFor,
        isClientSide: true,
    };

    // Warm the cache scan so the settings panel can label downloaded models
    // without making the user wait when they open it.
    if (configDoc().llm) { void scanCache(); }
}());
