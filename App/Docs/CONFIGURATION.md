# Configuration Reference

All configuration is via environment variables (see `.env.example`). Values
shown are defaults. Booleans accept `true`/`false`.

## Core / translation

| Variable | Default | Description |
|----------|---------|-------------|
| `LIBRETRANSLATE_LOCAL_ENABLED` | `true` | Run embedded LibreTranslate in-container. |
| `LIBRETRANSLATE_LOCAL_URL` | `http://127.0.0.1:5001` | Embedded LibreTranslate URL. |
| `LIBRETRANSLATE_SERVER_URL` | `http://libretranslate:5000` | External LibreTranslate URL (when local disabled). |
| `OFFLINE_MODE` | `auto` | `auto` probes outbound HTTPS once every 30 s; `online`/`offline` (or `true`/`false`) pins the mode. |
| `OLLAMA_HOST` / `LMSTUDIO_HOST` | host.docker.internal | Local LLM servers. |
| `SESSION_RETENTION_DAYS` | `30` | Auto-purge session files older than this many days. |

## PWA / static assets

| Variable | Default | Description |
|----------|---------|-------------|
| `ASSET_VERSION` | `1.3.14` | Cache-busting version for JS/CSS. It tags every static asset URL in the templates **and** becomes the service worker cache name (`live-translate-v<version>`). **Bump it whenever you ship JS/CSS changes** – the service worker serves static assets cache-first, so without a bump browsers keep running the previous scripts after a rebuild (HTML is network-first and updates immediately). |
| `PWA_UPDATE_CHECK_MINUTES` | `15` | How often an installed PWA checks the server that served it for a new service worker/app shell. Checks also run on load, when the tab becomes visible and when the browser comes back online. |

Installed PWAs update from the same origin that served them – in Docker deployments that is your self-hosted/offline server at `/sw.js`, never GitHub Pages or another host. When a server update is detected, the header shows **Update app**; applying it activates the waiting service worker and reloads into the new version. Offline launches continue from the cached shell and check again when the server is reachable. The service worker never deletes WebLLM's `webllm-*` model caches, so downloaded models remain cached across app updates.

## WebLLM (in-browser models)

| Variable | Default | Description |
|----------|---------|-------------|
| `WEBLLM_MODEL_DIR` | `/data/webllm-models` | Folder scanned for locally hosted WebLLM model folders. Each subfolder is served at `/webllm-models/<id>/...` and listed in Settings → Translation as a "Local copy served by this host". |

The model picker is driven by `llm.providers.webllm.models` in `config.json`
(shared with the desktop host control page and kept identical to
`lt-v1/static/pages-config.js`). Dedicated translation models are listed first:
**Index-Translate 2B/9B** and **Hy-MT2 1.8B/7B**. They use community WebLLM
conversions hosted on Hugging Face and the official MLC WebGPU model libraries –
their entries carry their own `model`/`model_lib` URLs (plus `overrides`), which
the browser appends to the vendored runtime's prebuilt list and downloads on
first use like the built-in models. The remaining entries are models shipped by
the bundled runtime, validated by `host/tests/test_engines.py`.

WebLLM normally downloads its weights from Hugging Face and its compiled `.wasm` model library from the URLs baked into the runtime. To make model files available on a host with no internet:

1. On a machine with internet, download a model folder (weights + `.wasm`) with the bundled helper:

   ```bash
   python host/packaging/fetch_webllm_model.py --list
   python host/packaging/fetch_webllm_model.py --id Index-Translate-2B-q4f16_1-MLC --out data/webllm-models
   ```

   Use `--zip` to produce a single archive for USB transfer, or `--print-urls`
   to list every file URL for a browser/download manager (save them with the same
   relative paths and the `.wasm` as `model_lib.wasm`). The downloader writes
   `webllm-model.json` into the folder; a raw folder copied by hand also works as
   long as it contains `mlc-chat-config.json`, `tensor-cache.json`, the tokenizer
   and shard files and a `.wasm` library (`model_lib.wasm` or anything under
   `libs/`). A manifest is recommended because it preserves the upstream URLs and
   overrides.

2. Copy the `<model-id>` folder into `./data/webllm-models/` (Docker) or `data/webllm-models/` (desktop host) and reload the app. The model appears in the WebLLM model picker and the host control page; its `model`/`model_lib` point at `/webllm-models/<id>/resolve/main` and `/webllm-models/<id>/model_lib.wasm`, so browsers fetch from the host and cache the weights in their own Cache Storage.

3. Connected clients download the model once from the host; after that it works offline like any locally downloaded model. Each browser profile keeps its own copy of the weights.

The route is public (WebLLM's fetches cannot send an `Authorization` header) and is excluded from the service-worker cache so the multi-GB shards are stored only once, by WebLLM.

## Speech-to-text

| Variable | Default | Description |
|----------|---------|-------------|
| `WHISPER_ENABLED` | `true` | Enable server-side Whisper STT. |
| `WHISPER_MODEL` | `tiny` | `tiny` / `base` / `small` / `medium` / `large-v3`. |
| `WHISPER_USE_GPU` | `false` | Use GPU if available. |
| `WHISPER_PRELOAD_ON_STARTUP` | `true` | Pre-load the model at startup (faster first use; delays readiness). |
| `WHISPER_MODEL_DIR` | `/data/whisper-model` | Cache directory for downloaded Whisper models. |
| `STT_DIARIZATION_ENABLED` | `false` | Enable `POST /api/sessions/<id>/diarize`, which attributes speakers in a session **recording** using a diarizing STT model (e.g. `gpt-4o-transcribe-diarize`) and writes the labels back onto the session messages. Not needed for live two-panel conversations: each panel has its own microphone, so the channel already identifies the speaker. |

### Which engine runs

The **STT Engine** setting in the UI picks between three engines:

| Engine | Where it runs | Works offline |
|--------|---------------|---------------|
| Web Speech API (browser) | The browser's **on-device** model where it has one (Chrome/Edge 138+), otherwise the browser vendor's cloud service | Yes, when the on-device model is installed |
| Whisper (server-side) | `whisper_manager.py` in this container | Yes |
| AI Provider (cloud STT) | The selected LLM provider | No |

The browser engine is tried on-device first (`processLocally`), because that is the only way it works without internet. Chrome/Edge expose `SpeechRecognition.available()` / `.install()`; the first microphone click downloads the language pack (once per language, tens of MB – Chromium only allows `install()` from a user gesture, so if the download does not start the app asks you to press the microphone once more). Once installed, Browser recognition works with the network disconnected. Some languages have no on-device pack (Edge reports French as `unavailable`, for example) – Settings → Speech Settings tells you which case you are in.

Where the browser has no on-device model, the engine falls back to the vendor's cloud service – and when that is unreachable, the client switches to **server-side Whisper** for the session (immediately, if the server already reports itself offline). Each switch is announced, and the microphone status line shows `Whisper (local)` while it is recording. Whisper fallback requires `WHISPER_ENABLED=true`; without it the browser engine just keeps retrying.

The saved engine preference is never overwritten by a fallback – pick a different engine in Settings to go back.

## Security

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRET_KEY` | *(persisted)* | Flask signing key. Set a stable random value in production. If unset, the container entrypoint generates one, persists it to `/data/.secrets`, and reuses it on restart. |
| `SECRETS` | *(persisted)* | Key for signing share/session tokens **and encrypting stored API keys** (Fernet). `openssl rand -hex 32`. Keep it stable – if it changes, previously-encrypted keys become unreadable. If unset, the entrypoint persists it to `/data/.secrets` and reuses it on restart, so restarts no longer invalidate stored keys. |
| `REQUIRE_SECRETS` | `true` | When `true`, the entrypoint logs a warning if `SECRET_KEY`/`SECRETS` were auto-generated; set them explicitly for production. |
| `CORS_ALLOWED_ORIGINS` | *(empty = same-origin)* | Empty allows any host the app is served from (localhost, LAN IP, your domain) and denies cross-origin. Provide a comma-separated list to allow extra cross-origins, or `*` (insecure). |
| `TRUST_PROXY` | `false` | Set `true` behind a trusted HTTPS reverse proxy to honor `X-Forwarded-Proto/Host` (needed for same-origin over HTTPS on a domain). |
| `MAX_UPLOAD_MB` | `25` | Max request/upload size in MB (returns 413 beyond). |
| `LOGS_ACCESS_TOKEN` | *(unset)* | If unset, `/api/logs` is disabled (404). If set, requires a matching bearer token. |
| `CONTENT_SECURITY_POLICY` | *(built-in)* | Override the CSP header. |

## WebSocket (Socket.IO)

| Variable | Default | Description |
|----------|---------|-------------|
| `SOCKETIO_CORS_CREDENTIALS` | `true` | Allow cookies with Socket.IO CORS requests. Keep disabled with a wildcard origin. |
| `SOCKETIO_PING_TIMEOUT` | `60` | Socket.IO ping timeout (seconds). |
| `SOCKETIO_PING_INTERVAL` | `25` | Socket.IO ping interval (seconds). |

## Authentication (optional, Phase 2+)

| Variable | Default | Description |
|----------|---------|-------------|
| `ALLOW_AUTH` | `true` | Master switch for accounts. When off, the app is fully anonymous and `/auth/*` returns 404. |
| `REQUIRE_AUTH` | `true` | When `true` (and `ALLOW_AUTH`), anonymous access to functional API routes (translation, sessions, glossaries, settings) is rejected with 401. Public/info/auth endpoints (`/health`, `/docs`, `/static/`, `/join/`, `/auth/*`, `/api/config`, `/api/languages`, `/api/libretranslate/status`, `/api/offline-status`) remain reachable. Guest logins still work when `ALLOW_GUEST_LOGIN=true`. |
| `ALLOW_USER_REGISTRATION` | `true` | Enable `POST /auth/register`. First account becomes admin. |
| `ALLOW_GUEST_LOGIN` | `true` | Allow anonymous guest logins (issues a short-lived token). |
| `GUEST_TTL_HOURS` | `24` | Guest session lifetime (hours). |
| `JWT_TTL_SECONDS` | `86400` | Access-token lifetime. |
| `LOGIN_RATE_MAX` | `5` | Max failed logins per window per IP. |
| `LOGIN_RATE_WINDOW` | `900` | Rate-limit window (seconds). |
| `REGISTER_RATE_MAX` | `3` | Max registrations per window per IP. |
| `REGISTER_RATE_WINDOW` | `3600` | Registration rate-limit window (seconds). |
| `SHARE_CODE_TTL` | `86400` | Session share-code lifetime (seconds). |
| `USERS_DB` | `/data/users.db` | SQLite path for accounts. |
| `ALLOW_CLIENT_API_KEYS` | `true` | Allow clients to supply their own provider API keys via request headers. |

## Analytics (optional, Phase 5)

| Variable | Default | Description |
|----------|---------|-------------|
| `GOOGLE_ANALYTICS_KEY` | *(empty)* | GA measurement ID. Empty = disabled (offline-safe). |
| `ENABLE_SERVER_ANALYTICS` | `true` (Compose) / `false` (code default) | Track aggregate counters (no PII), viewable in the admin panel. When off, counter collection is a no-op. |

## User settings (`/data/settings.json`)

Per-user preferences managed from **Settings** in the UI via `/api/settings`
(not environment variables).

| Key | Default | Description |
|-----|---------|-------------|
| `context_enabled` | `true` | Send recent turns to the LLM as conversation memory so it can resolve pronouns and hold terminology across a conversation. Cleared when switching sessions and re-seeded from session history. **LLM engines only** – LibreTranslate is stateless. |
| `context_max_items` | `6` | How many recent turns to remember. Bounded server-side to 12 items / 4000 characters per request. |
| `context_max_chars` | `1200` | Character budget for remembered turns; oldest turns are dropped first. |
| `glossary_mode` | `prompt` | How AI / LLM engines apply glossary terms: `prompt` (tell the model the required terms and their meanings – most natural wording), `substitute` (pre-replace terms before translating – exact but can read stiffly), or `both`. LibreTranslate always substitutes. |
| `speaker_left_name` | `Speaker 1` | Default display name for the left panel's speaker. Sessions can override it via their own `speaker_names` map (click a speaker label in session history to rename). |
| `speaker_right_name` | `Speaker 2` | Default display name for the right panel's speaker. |
| `stt_diarization` | `false` | Show/enable speaker diarization for recordings. Requires the server flag `STT_DIARIZATION_ENABLED`. |
| `presentation_targets` | `{"left": [], "right": []}` | Extra languages shown as cards on the Presentation Mode board for each speaker. The opposite panel's language is always the primary card; the total is capped by `translation.simultaneous_targets_limit` in `config.json`. Each extra language is translated with its own request. |
| `a11y_announce_translations` | `false` | Announce each **finished** translation to screen readers. Interim word-by-word streaming updates are never announced, so each utterance is spoken once. |
| `a11y_announce_source` | `false` | Include the original spoken text ahead of the translation in announcements. |
| `a11y_announce_mic_state` | `false` | Announce microphone on/off/unavailable transitions (only real transitions, not the initial state). |
| `a11y_announce_toasts` | `false` | Announce status notifications. Errors and warnings are announced assertively, everything else politely. |

Announcements are delivered through the visually hidden `aria-live` regions
`#a11yPoliteRegion` and `#a11yAssertiveRegion`, which sit outside `<main>` so
they keep working while Presentation Mode hides the main content from assistive
technology. Message text is tagged with `lang` and `dir="auto"` so screen
readers pick the correct voice and RTL target languages order correctly.

## Admin runtime settings

Managed from the admin panel (`/admin`) and stored in `ADMIN_SETTINGS_FILE`
(`/data/admin_settings.json`): `allow_public_sessions`, `allow_session_sharing`,
`enable_analytics`, `max_sessions_per_user`, `cache_retention_days`.

## LLM provider keys

Set any of: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY` (Google Gemini),
`DEEPSEEK_API_KEY`, `COHERE_API_KEY`, `GROQ_API_KEY`, `GROK_API_KEY`,
`MISTRAL_API_KEY`, `PERPLEXITY_API_KEY`, `META_API_KEY` (Meta AI). Provide via
environment or a secrets
manager – never commit them. (Note: the Google Gemini provider reads `GOOGLE_API_KEY`.)

### Local providers

`ollama` and `lmstudio` need no key: they talk to a server on the machine
(`OLLAMA_HOST`, `LMSTUDIO_HOST`).

#### Local Ollama control

`ollama` also has a small management API used by Settings → Translation →
**Local Ollama**, so the app can prepare a backend itself:

| Endpoint | Purpose |
|---|---|
| `GET /api/ollama/status` | reachable, binary present, installed models, curated catalog with `installed` flags |
| `POST /api/ollama/start` | start `ollama serve` when allowed and preload `{"model": …}` (`keep_alive=30m`) |
| `POST /api/ollama/pull` | download `{"model": …}`; poll `GET /api/ollama/pull` for progress |
| `POST /api/ollama/remove` | delete `{"model": …}` |

Starting and downloading are gated by `OLLAMA_MANAGE_ENABLED` (set by the
desktop host, never in the Docker image), and the process is located through
`OLLAMA_EXE`, then `LT_BIN_DIR`, then `PATH`. Weights go to `LT_OLLAMA_MODELS`
when set, and `LT_OLLAMA_DEVICE` (`auto`|`cpu`|`gpu`) carries the host page's
compute choice into any backend the app starts.

The host page's WebLLM card uses the same trick for a different reason: browser
weights are per origin, so it lists the catalog and opens
`/?webllm=<model-id>`, where the app preselects that in-browser model, opens
Settings → Translation and starts the download.

#### llama.cpp (GGUF) management

The desktop host owns the GGUF engine (`host/models.py`, `host/llamacpp.py`) and
exposes it on the control port. The app proxies to it server-to-server so the
browser stays same-origin:

| App route | Forwards to |
|---|---|
| `GET /api/gguf/status` | `GET /api/models` (registry, local files, downloads, llama-server) |
| `POST /api/gguf/download` | `POST /api/models/download` |
| `POST /api/gguf/download/stop` | `POST /api/models/download/stop` |
| `POST /api/gguf/start` | `POST /api/llamacpp/start` |
| `POST /api/gguf/stop` | `POST /api/llamacpp/stop` |
| `POST /api/gguf/delete` | `DELETE /api/models/<file>` |

`LT_SIDECAR_URL` points the app at the host's service; without it the routes
answer 503 and `features.local_gguf` is false, so the panel stays hidden in a
Docker deployment. The catalog is `host/models.json` (15 verified models,
including TranslateGemma and a Japanese-tuned Gemma 2).

Gemma-family models served through llama.cpp have no system role, and a long
instruction block can come back echoed instead of translated. `LLMManager`
detects that (the reply contains the prompt's own headings) and retries once with
the instruction folded into a single user turn, which is the shape those models
expect – TranslateGemma translates correctly that way.

The model catalog lives in this file at `llm.providers.ollama.models` and is
shared with the host control page, so both always offer the same list.

The host page's Ollama card also chooses the accelerator (`auto`/`cpu`/`gpu`,
persisted as `ollama_device` in `host.json`) and restarts the backend so it takes
effect; a CPU-only run sets `OLLAMA_NUM_GPU=0` and hides the CUDA/ROCm devices.

`webllm` needs neither a key nor a server. It is marked `client_side` in
`config.json` and runs a quantised model in the browser tab with WebGPU, so the
translation request never reaches the app server. The runtime is vendored at
`static/vendor/webllm/web-llm.js` (Apache-2.0) and served locally; model weights
are downloaded once into the browser's cache and reused offline afterwards
(`llm.providers.webllm.models` in `config.json` is the catalog shown in
Settings). Because it is client-side, glossary terms are fetched from
`/api/glossaries/context` and the finished turn is saved through
`POST /api/sessions/<id>/messages`.

## Paths

| Variable | Default |
|----------|---------|
| `LOG_DIR` | `/data/logs` |
| `SESSION_DIR` | `/data/sessions` |
| `SESSION_ICON_DIR` | `/data/session-icons` |
| `GLOSSARY_DIR` | `/data/glossaries` |
| `HF_HOME` | `/data/cache/huggingface` |
| `RECORDING_DIR` | `/data/output` |
| `SETTINGS_FILE` | `/data/settings.json` |
