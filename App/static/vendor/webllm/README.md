# Vendored WebLLM runtime

`web-llm.js` is the browser ESM build of [@mlc-ai/web-llm](https://github.com/mlc-ai/web-llm),
vendored so **WebLLM translations work with no network at all**. The app imports this
file instead of fetching the runtime from a CDN, and the service worker caches it like
any other static asset.

| | |
|---|---|
| Package | `@mlc-ai/web-llm` |
| Version | 0.2.89 |
| Source | `https://cdn.jsdelivr.net/npm/@mlc-ai/web-llm@0.2.89/+esm` |
| Licence | Apache-2.0 (see [LICENSE](LICENSE)) |

Model weights are *not* vendored: WebLLM downloads them on first use and keeps them in
the browser's Cache Storage, so they survive reloads and restarts and are shared by
every page on this host.

## Refreshing

```powershell
python host/packaging/fetch_webllm.py            # latest published version
python host/packaging/fetch_webllm.py --version 0.2.89
```

The script rewrites `web-llm.js`, `LICENSE` and the version above. After refreshing,
bump `ASSET_VERSION` in `App/app.py` so browsers and the service worker pick the new
build up, and re-run `python -m pytest host/tests` – the WebLLM model catalog in
`App/config.json` is filtered against the ids the runtime actually ships, so a runtime
upgrade that drops a model will simply hide it.
