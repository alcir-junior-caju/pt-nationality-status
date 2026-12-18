# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Two independent tools. The main one, a single-file CLI, `consulta_nacionalidade.py`, checks the status of a Portuguese nationality case on the IRN "Meu Registo" portal. It drives a Camoufox browser, gets past the site's hCaptcha with `hcaptcha-challenger` (backed by Gemini), and sends the query from inside the page. The CRECISP real-estate broker lookup (see its own section below) has a CLI, `consulta_creci.py`, and an HTTP service, `servico_creci.py`, packaged in Docker. Code identifiers, comments, user-facing messages and the README are in Brazilian Portuguese. Keep new code and messages in the same language and style.

## Commands

The project uses `uv` with Python 3.13 (`.python-version`; `pyproject.toml` allows `>=3.12,<3.15`).

```bash
uv sync                                          # install dependencies
uv run camoufox fetch                            # download the Camoufox browser (first run does this too)
uv run consulta_nacionalidade.py                 # query using SENHA_ACESSO from .env
uv run consulta_nacionalidade.py 1234-5678-9012  # query a specific access code (dashes optional)
uv run consulta_nacionalidade.py --headless      # --no-headless overrides HEADLESS=true
uv run consulta_creci.py 055771-F 229701         # CRECISP broker lookup (no Gemini needed)
uv run servico_creci.py                          # CRECI HTTP service on :8080 (GET /creci/{numero}, /saude)
docker build -t consulta-creci .                 # image with only the CRECI service
```

The project has no test suite, linter config or build step. Every real run hits the live government site (it has a WAF, so don't run queries back to back) and uses Gemini API quota.

Exit codes: `0` success, `1` query or browser error, `2` config or argument error (including a model Gemini rejects), `130` interrupted.

## Configuration

Settings live in `.env` (template in `.env.example`); values already set in the environment win over `.env`. Required: `GEMINI_API_KEY`. Optional: `SENHA_ACESSO`, `HEADLESS`, `GEMINI_MODELOS` (comma-separated fallback chain, default `gemini-3.8-flash,gemini-3.1-flash-lite`). `main()` copies the first model into the hcaptcha-challenger per-task model vars (`CHALLENGE_CLASSIFIER_MODEL` etc.) unless they're already set. The `gemini-2.5-*` defaults that ship with hcaptcha-challenger no longer accept new API keys.

## Architecture (flow in `main()` → `executar()`)

1. **Preflight**: `verificar_gemini` sends a tiny request to every configured model before the browser opens, so a rejected model fails fast (exit 2). A 429 only prints a warning, and 5xx errors are ignored.
2. **Browser**: `AsyncCamoufox` with a persistent profile in `tmp/camoufox` (keeps cookies between runs), `os=` set to the host OS so the faked fingerprint matches the real fonts and screen scale. `AgentV` must be created **before** `page.goto` because it listens to hCaptcha API responses.
3. **Dynamic action discovery** (`descobrir_acao`): the OutSystems action URL and the `moduleVersion`/`apiVersion` are read live from `/Pedidos/moduleservices/moduleversioninfo`, `moduleinfo` and the screen's `.mvc.js` (regex on `callServerAction("GetPedidoData_New", ...)`). Never hardcode them: they change every time the site is republished, and a stale version comes back as `hasApiVersionChanged`.
4. **hCaptcha** (`resolver_hcaptcha`): clicks the checkbox, then races two tasks: polling the `h-captcha-response` DOM field (covers instant approval with no challenge, which the agent alone would wait on forever, and manual solving in the visible window) and `agente.wait_for_challenge()`. Camoufox runs `page.evaluate` in an isolated world, so `window.hcaptcha` isn't reachable and the token is read from the DOM.
5. **Query** (`consultar`): the POST to `ActionGetPedidoData_New` runs through `fetch` inside the page (`POST_NA_PAGINA`), so it carries the browser's cookies. `X-CSRFToken` comes from the `crf` value in the `nr2*` cookie, falling back to the OutSystems anonymous token `CSRF_ANONIMO`. `Pedidos.NotAllowed` means the hCaptcha token was invalid or expired.
6. **Output**: the raw `data` goes to `saida/<senha>_<YYYYmmdd-HHMMSS>.json`. Before writing, the latest previous file for the same access code is loaded and `imprimir_comparativo` prints a `rich` table (current vs previous). `campos_alterados` diffs the whole flattened response, including fields the table doesn't show. OutSystems lists arrive as `{"List": [...]}` (see `itens`).

### Monkeypatches and import-order constraints

- `matplotlib.use("Agg")` must run **before** `hcaptcha_challenger` is imported. The macOS backend renders at 2x on Retina screens and breaks the package with "cannot reshape array".
- `GeminiProvider.generate_with_images` is replaced by `_gerar_trocando_de_modelo`. It wraps each call in a `TEMPO_MAXIMO_CHAMADA` timeout and, on a tenacity `RetryError` from a Gemini `APIError` or on a timeout, moves that provider to the next model in the module-level `modelos_gemini` list (filled in by `main()`).
- `AgentConfig(DISABLE_BEZIER_TRAJECTORY=True)`: Camoufox's `humanize` already handles mouse movement.

## CRECI lookup (CRECISP): `creci.py`, `consulta_creci.py`, `servico_creci.py`

Shares no code with the IRN script (importing it would pull in matplotlib and hcaptcha-challenger). `creci.py` is the core (`numero_creci`, `consultar`, `montar_retorno`, `OPCOES_NAVEGADOR`) and must only import camoufox/playwright, because it is what the Docker image ships. The CLI (`consulta_creci.py`: rich table, `.env`, history in `saida/creci/`) and the service import it.

- The search page uses reCAPTCHA Enterprise v3 (invisible, score-based), so there's no solver: the script waits for `.grecaptcha-badge`, types the number and clicks the page's own `button.g-recaptcha`, whose callback fills `ReCAPTCHAToken` and submits. Clicking before the badge loads submits without a token. A rejected token sends the browser back to `/cidadao/buscaporcorretores` instead of `/cidadao/listadecorretores`.
- Details (`POST /cidadao/corretordetalhes?registerNumber=…`) are fetched in-page and parsed with `DOMParser`. They need the session opened by the search: without it, the site redirects to the search page.
- The user wants only nome, situação, data de inscrição, data de afastamento, foto and site. `LER_DETALHES` collects every `label[for]` block generically (inactive brokers get "Data de afastamento" with different markup), and `montar_retorno` picks the fields by label text into a fixed-key JSON (`null` when absent; dates kept as `dd/mm/aaaa`). Missing nome or situação raises "o site mudou". Emails, phones and addresses come masked with `*`; revealing them needs a reCAPTCHA v2 image challenge (`/api/details/broker`), which is out of scope.
- Not used on purpose: `/processos/consultacorretor` (broker processes). It works only inside the search session too, and without one it shows a captcha `.alert-danger` along with a misleading "não possui processos".
- Only `-F` (individual) CRECIs; input is normalized to 6 digits + `-F` (`numero_creci` raises `ValueError`; the CLI wraps it in `ArgumentTypeError` so argparse keeps the message). CLI profile in `tmp/camoufox-creci`, output in `saida/creci/`. CLI exit code `3` means some CRECI wasn't found.
- Retries live in `creci.com_tentativas` (attempts, `ESPERAS_ENTRE_TENTATIVAS` = 5 s then 15 s, an `avisar` callback, and a `temporario` predicate). `ErroConsulta(temporario=True)` marks retryable site errors (search sent back to the form, details page without data). `creci.erro_temporario` also counts any Playwright error. Not retried: invalid CRECI, not found, and "o site mudou". The CLI (`--tentativas`/`TENTATIVAS`) excludes "has been closed" errors (window closed or Ctrl+C) and reuses the page, opening a new one if it was closed. A Playwright error that survives the retries becomes a per-CRECI error, so the run continues.
- `OPCOES_NAVEGADOR` excludes the uBlock Origin addon, which Camoufox would otherwise download on first launch (inside the container, on every start).

### `servico_creci.py` (Starlette + uvicorn, one process)

- One shared non-persistent Camoufox opened in the lifespan; an `asyncio.Lock` runs one lookup at a time, with `PAUSA_ENTRE_CONSULTAS` between them. Each attempt uses `browser.new_page()` (a fresh context and Camoufox identity) and closes it.
- Retries (`TENTATIVAS`) run inside the lock. The service retries every failure except a non-temporary `ErroConsulta`. In `_tentar`, an error other than `ErroConsulta` or a Playwright timeout closes the browser, and the next attempt reopens it. Tested by killing processes mid-lookup: when the browser dies, Playwright raises "has been closed"; when the Playwright **driver** (node) dies, the pending call hangs forever with no error. `TEMPO_MAXIMO_TENTATIVA` (45 s, `_tentar_com_limite`) exists for that case. An attempt cancelled from outside (overall timeout or shutdown) sets `_reabrir`. Cleanup goes through `calado()` (suppresses errors, 10 s cap), because closing a dead browser can raise or hang.
- Status codes: 200 found, 404 not found (same JSON with `encontrado: false`), 400 invalid CRECI, 401 bad/missing `TOKEN_API` bearer, 502 `ErroConsulta`/browser error/unexpected exception (logged with traceback, still JSON), 503 queue over `FILA_MAXIMA`, 504 over `TEMPO_MAXIMO_CONSULTA` (includes queue wait and retries). `/saude` never touches the site.
- Config is env-only (no python-dotenv in the image). Must run with a single uvicorn worker.

### Docker (`Dockerfile`, `.dockerignore`, `requirements-creci.*`, `deploy/kubernetes.yaml`)

- `.dockerignore` whitelists only `creci.py`, `servico_creci.py`, `requirements-creci.txt`. Image deps come from `requirements-creci.txt`, compiled from `requirements-creci.in` with `uv.lock` versions as constraints (commands at the top of the `.in`). Regenerate it after changing dependency versions.
- Build stage: uv venv in `/opt/venv`, `camoufox fetch` into `XDG_CACHE_HOME=/opt/cache`, then deletes the font groups not in `fonts/groups.json` `readBy.lin` (M, MW, W): the bundle ships ~2 GB of fonts for all OSes. Don't prune Linux fonts further: the Linux identity declares 274 "essential" fonts (CJK included), and missing ones would make the fingerprint inconsistent.
- `/opt/cache` is copied `--chown=app`: Camoufox writes a runtime fontconfig there at every launch. Runtime apt deps: `libgtk-3-0t64 libasound2t64 libx11-xcb1 libdbus-glib-1-2` (Debian trixie names). The `not found` libs in `ldd camoufox-bin` are bundled next to it.
- Measured: ~710 MB compressed, ~2.5 GB unpacked, ~480 MiB RAM, ~4 s per lookup. Needs `--shm-size=1g` (Kubernetes: memory `emptyDir` on `/dev/shm`). Magalu Cloud targets are x86_64: build with `--platform linux/amd64` (tested under emulation on Apple Silicon). Magalu registry: `container-registry.br-se1.magalu.cloud/<registro>/...`; the push steps in the README come from Magalu's docs and are untested.

## Git-ignored paths

`.env`, `tmp/` (browser profile, hcaptcha-challenger logs and screenshots), `saida/` (query history used for comparisons), `.venv/`.
