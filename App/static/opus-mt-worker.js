/* In-browser OPUS-MT translation Web Worker.
 *
 * Runs @huggingface/transformers + ONNX Runtime Web in single-threaded WASM
 * mode so it works identically on Docker, Desktop Host, the online version, Safari,
 * Firefox and mobile browsers with zero COOP/COEP headers and no GPU needed.
 *
 * Keeps at most MAX_LOADED pipelines resident (enough for both directions of
 * an active conversation, e.g. en->ja and ja->en) to bound mobile RAM usage.
 */
import { env, pipeline } from './vendor/transformers/transformers.min.js';

const MAX_LOADED = 2;
const MAX_CHUNK_CHARS = 380;

env.allowLocalModels = false;
env.allowRemoteModels = true;
env.useBrowserCache = true;
if (env.backends && env.backends.onnx && env.backends.onnx.wasm) {
    env.backends.onnx.wasm.wasmPaths = new URL('./vendor/transformers/', self.location.href).href;
    env.backends.onnx.wasm.numThreads = 1;
    env.backends.onnx.wasm.proxy = false;
}

/** Map<string, { pipe: any, lastUsed: number }> */
const loaded = new Map();
/** Map<string, Promise<any>> */
const loading = new Map();
let tick = 0;

function loadedIds() {
    return Array.from(loaded.keys());
}

function send(message) {
    self.postMessage(message);
}

async function evictIfNeeded(keepModelId) {
    while (loaded.size >= MAX_LOADED) {
        let oldestId = null;
        let oldestTick = Infinity;
        for (const [modelId, entry] of loaded.entries()) {
            if (modelId === keepModelId) continue;
            if (entry.lastUsed < oldestTick) {
                oldestTick = entry.lastUsed;
                oldestId = modelId;
            }
        }
        if (!oldestId) break;
        const entry = loaded.get(oldestId);
        loaded.delete(oldestId);
        try {
            if (entry && entry.pipe && typeof entry.pipe.dispose === 'function') {
                await entry.pipe.dispose();
            }
        } catch (_e) {
            /* best effort cleanup */
        }
    }
}

async function ensurePipeline(modelId, requestId) {
    const existing = loaded.get(modelId);
    if (existing) {
        existing.lastUsed = ++tick;
        return existing.pipe;
    }

    if (loading.has(modelId)) {
        return loading.get(modelId);
    }

    const promise = (async () => {
        await evictIfNeeded(modelId);
        const pipe = await pipeline('translation', modelId, {
            dtype: 'q8',
            device: 'wasm',
            progress_callback: (info) => {
                send({
                    type: 'progress',
                    id: requestId,
                    modelId,
                    status: info && info.status ? String(info.status) : '',
                    file: info && info.file ? String(info.file) : '',
                    progress: typeof (info && info.progress) === 'number' ? info.progress : null,
                    loaded: typeof (info && info.loaded) === 'number' ? info.loaded : null,
                    total: typeof (info && info.total) === 'number' ? info.total : null,
                });
            },
        });
        loaded.set(modelId, { pipe, lastUsed: ++tick });
        return pipe;
    })();

    loading.set(modelId, promise);
    try {
        return await promise;
    } finally {
        loading.delete(modelId);
    }
}

function splitLongSegment(segment, maxChars) {
    const text = segment.trim();
    if (!text) return [];
    if (text.length <= maxChars) return [text];

    // Prefer splitting at sentence boundaries (both Latin and CJK punctuation).
    const parts = text.match(/[^.!?。！？]+[.!?。！？]*\s*/g) || [text];
    const chunks = [];
    let current = '';

    for (const rawPart of parts) {
        const part = rawPart.trim();
        if (!part) continue;
        if (!current) {
            if (part.length <= maxChars) {
                current = part;
            } else {
                // Hard wrap an over-long sentence on whitespace or character count.
                let rest = part;
                while (rest.length > maxChars) {
                    const spaceIdx = rest.lastIndexOf(' ', maxChars);
                    const cut = spaceIdx > maxChars * 0.4 ? spaceIdx : maxChars;
                    chunks.push(rest.slice(0, cut).trim());
                    rest = rest.slice(cut).trim();
                }
                current = rest;
            }
            continue;
        }
        if ((current.length + 1 + part.length) <= maxChars) {
            current += ' ' + part;
        } else {
            chunks.push(current);
            current = part.length <= maxChars ? part : '';
            if (!current) {
                let rest = part;
                while (rest.length > maxChars) {
                    const spaceIdx = rest.lastIndexOf(' ', maxChars);
                    const cut = spaceIdx > maxChars * 0.4 ? spaceIdx : maxChars;
                    chunks.push(rest.slice(0, cut).trim());
                    rest = rest.slice(cut).trim();
                }
                current = rest;
            }
        }
    }
    if (current) chunks.push(current);
    return chunks;
}

async function translateText(modelId, text, prefix, requestId) {
    const pipe = await ensurePipeline(modelId, requestId);
    const lines = String(text || '').split(/\r?\n/);
    const outLines = [];
    const safePrefix = prefix ? String(prefix) : '';

    for (const line of lines) {
        if (!line.trim()) {
            outLines.push('');
            continue;
        }
        const chunks = splitLongSegment(line, MAX_CHUNK_CHARS);
        const translatedChunks = [];
        for (const chunk of chunks) {
            const input = safePrefix ? safePrefix + chunk : chunk;
            const result = await pipe(input, { max_new_tokens: 256 });
            const first = Array.isArray(result) ? result[0] : result;
            const piece = first && typeof first.translation_text === 'string'
                ? first.translation_text.trim()
                : '';
            if (piece) translatedChunks.push(piece);
        }
        outLines.push(translatedChunks.join(' ').trim());
    }

    return outLines.join('\n').trim();
}

async function unloadAll() {
    const entries = Array.from(loaded.values());
    loaded.clear();
    for (const entry of entries) {
        try {
            if (entry && entry.pipe && typeof entry.pipe.dispose === 'function') {
                await entry.pipe.dispose();
            }
        } catch (_e) {
            /* ignore */
        }
    }
}

self.addEventListener('message', async (event) => {
    const msg = event.data || {};
    const { id, type } = msg;
    try {
        if (type === 'load') {
            await ensurePipeline(msg.modelId, id);
            send({ type: 'result', id, ok: true, modelId: msg.modelId, loadedModels: loadedIds() });
        } else if (type === 'translate') {
            const translated = await translateText(msg.modelId, msg.text, msg.prefix || '', id);
            send({
                type: 'result',
                id,
                ok: true,
                modelId: msg.modelId,
                translated_text: translated,
                loadedModels: loadedIds(),
            });
        } else if (type === 'unload') {
            await unloadAll();
            send({ type: 'result', id, ok: true, loadedModels: [] });
        } else {
            throw new Error('Unknown OPUS-MT worker message type: ' + String(type));
        }
    } catch (error) {
        send({
            type: 'result',
            id,
            ok: false,
            error: (error && error.message) ? error.message : String(error),
            loadedModels: loadedIds(),
        });
    }
});
