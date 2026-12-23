# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); entries are grouped by date, newest first.

## 2026-12-23 — Interactive demo workspaces

- Replace sample traffic and the modal with role-specific tours across dashboard pages.
- Isolate request history, analytics, sandbox limits and the Project Lantern rule by login.
  Team members and key labels are simulations; guided requests use local echo.

## 2026-12-22 — Live dashboard walkthrough

- Follow a fictional local echo request through actual access checks, masking
  and the full request trace. Pause, step through or replay without resending.

## 2026-12-22 — Optional Gemini demo

- Prefer Gemini 3.1 Flash-Lite in Playground when configured on the backend.
  Show the responding model, local fallback and Google data-use notice.
- Limit Gemini attempts per browser and across the single demo worker.
  Keep echo selectable and avoid caching fallback replies as Gemini answers.

## 2026-12-22 — V2 M4: echo-only demo preparation

- Routed dashboard requests through `/api/gateway` on Vercel. Verified login
  and Playground streaming with direct browser requests to Render blocked.
  Startup stops after 10 checks or 90 seconds, with a manual retry option.
- Added one-click demo roles, a guided Playground, cold-start retry and 500 fictional requests.
- Isolated demo storage and quotas from the normal gateway. Demo requests use
  local echo only; visitors cannot edit shared configuration or issue keys.
- Added a Docker Space template and Vercel instructions. Built the allowlisted
  Linux/amd64 image and verified readiness, both roles, echo-only model listing,
  streaming and masking in the container. Hosted on Render and Vercel.
- Added a free Render Blueprint and tested both roles at 512 MiB and 0.1 CPU
  locally. This is a smoke test, not a concurrency benchmark.

## 2026-12-12 — V2 M3: dashboard rebuild

### Added
- **New dashboard** (Next.js App Router) with real URLs: `/overview`, `/requests`, `/requests/[id]`,
  `/playground`, `/keys`, `/limits`, `/guardrails`, `/policies`, `/users`, `/settings`, `/login`,
  `/setup`. The 995-line single page is replaced by pages, shared components and one design system
  (`app/globals.css`): warm grey ground, white panels, near-black type, one signal orange, Geist and
  Geist Mono via `next/font`, Lucide icons, light and dark themes.
- **Overview:** month-to-date spend against a budget with a progress line, a hand-built SVG spend
  chart (24h/7d/30d, "Today" marker, keyboard-readable values), the request pipeline strip (Auth →
  Budget → Guardrails → PII masking → Cache → Provider with per-stage counts; each stage links to the
  matching requests) and the last 10 requests.
- **Requests:** server-side pagination, search and filters (status, model, user, key, PII, cache,
  dates) kept in the URL, CSV export, and a detail page with a step-by-step trace (decision and timing
  per stage, provider attempts), the masked messages the model saw, and cost.
- **Playground:** streaming chat with history, system prompt, temperature and max tokens; models
  without a key are greyed out and listed last. An inspector shows what you sent vs what the model
  saw (placeholder chips), entity counts, provider/fallback, tokens, cost, latency, cache and the
  full trace. "Copy as code" for Python, JavaScript and curl, labelled with one of your keys.
- **Keys** (create → shown once with copy and a ready-to-run snippet; revoke with confirm; usage),
  **Limits** (edit, toggle, delete with confirm; budget card), **Guardrails** (structured fields per
  check, presets, "test this rule"), **Policies**, **Users** (create, edit role/department, disable,
  usage) and **Settings** (theme, provider status, stored provider keys, routing, cache/PII, audit log).
- Usage meter in the sidebar with a hover/focus breakdown; skeletons, empty states with a next step,
  error states with retry, toasts; 401 redirects to `/login` with "Session expired" and returns you
  to the page you were on. A "waking the gateway up" screen while the backend is unreachable.
- Mobile: the sidebar becomes a `<dialog>` drawer, tables become stacked rows, the playground stacks.
  Accessibility: links for navigation, native modal `<dialog>`s (focus trap, Escape, focus returns),
  labelled inputs, skip link, AA contrast in both themes, reduced motion.
- Backend for the dashboard: `GET /analytics/overview`, paginated and filterable
  `GET /analytics/requests`, `GET /analytics/requests.csv`, `GET /analytics/requests/{id}`,
  `GET /analytics/filters` (non-admins see only their own requests), a `budget.monthly_usd` config
  value (`MONTHLY_BUDGET_USD` overrides), and `masked_prompt` in the `gateway` metadata.
- The dashboard reads the backend URL at runtime from `API_URL` (`/api/config`).

### Fixed (from M1/M2 review notes)
- A client that disconnects mid-stream is now stored as `status=cancelled` with the partial masked
  reply and estimated tokens, and its reserved rate-limit usage is finalized, so token limits no longer
  undercount.
- `POST /keys` builds its response from the key it just created instead of the newest row.
- `/setup` stays closed while any admin account exists, even if every admin is disabled.
- The login throttle drops idle usernames instead of keeping an entry per name tried.

### Security
- The login page's `next` redirect only accepts same-origin paths. It resolves the value and compares
  origins, so `/\host` and `//host` can't bounce users to another site. Covered by `npm test`
  (Node's built-in test runner).

### Removed
- Recharts, the create-next-app leftovers (template README, `public/*.svg`, `page.module.css`) and
  the old admin-only `/analytics/requests` list (replaced by the paginated endpoint).

## 2026-12-08 — V2 M2: developer API

### Added
- **`POST /v1/chat/completions`**, OpenAI-compatible: `messages` (system/developer/user/assistant,
  string or text parts), `model`, `temperature`, `max_tokens`/`max_completion_tokens`, `stream`,
  `stream_options.include_usage`. The full pipeline runs on every message, including system prompts
  and assistant history (which may contain restored PII from earlier turns).
- **Streaming** as SSE in OpenAI chunk format ending with `data: [DONE]`. PII placeholders are
  restored on the fly; a placeholder split across chunks is held back until complete. Routing
  failures before the first token still return a 502 JSON error; a failure mid-stream sends an
  `error` event and is stored with `status=error`. When output guardrails are active the response
  is buffered and checked before anything is sent, because streamed text cannot be withdrawn.
  The final chunk carries a `gateway` object (request id, provider, fallback, entity counts, cost,
  trace) for the playground.
- **`GET /v1/models`** lists configured models with `owned_by`, `available` (key present),
  `default` and price; filtered by the key's allowed models.
- **Per-app API keys** (`gk_live_…`): `POST /keys` returns the key once; only a SHA-256 hash, a
  display prefix and the last 4 characters are stored. Optional allowed models, rate limit
  (a `key`-scoped limit) and expiry; `DELETE /keys/{id}` revokes (then 401). `GET /keys` shows
  per-key usage (requests, tokens, cost) and last use; admins can list all keys. Keys are accepted as
  `Authorization: Bearer gk_…` on `/v1/*` and `/prompt` and act as their owner (disabled owner → 401).
- **Response headers** `X-Gateway-Request-Id`, `X-Gateway-Cache`, `X-Gateway-Masked`,
  `X-Gateway-Cost-USD` (non-streamed), exposed via CORS.
- README: "Use it from your code" (openai SDK, curl) and a free local setup with Ollama.

### Verification
- `pytest`: 81 tests. New: the official `openai` SDK (`base_url` → the app) streamed and
  non-streamed, PII restoration across split chunks, stream cache hits, 502 before streaming,
  buffered output guardrails, `/v1/models`, key create → use → revoke → 401, hashed at rest, allowed
  models, key rate limit, expiry, per-key cache scope, ownership; the OpenAI/OpenAI-compatible
  adapter against a local fake upstream (usage parsing, stream chunks, keyless servers).
- Live on port 8100 with the `openai` SDK over HTTP: `demo/echo` streamed 58 chunks, first after
  44 ms, last after 954 ms (incremental, not buffered).

## 2026-12-08 — V2 M1: safe and correct

### Security
- **Original PII is never stored.** Masking is now per request and in memory (`PII.PIIMasker`); the
  global `pii_mapping.json` is gone and untracked (`git rm --cached`; history kept, contents were
  test data). The audit log records entity types and counts only (`pii=EMAIL_ADDRESS:1`).
  Presidio's own DEBUG logger, which printed the words around detected entities, is pinned to WARNING.
- **Numbered placeholders and restoration.** Each distinct value gets its own placeholder
  (`<EMAIL_1>`, `<EMAIL_2>`; repeats reuse theirs), overlapping detections keep the longest span,
  and placeholders are restored in the response returned to the caller (`pii.restore_pii`, default
  on). Stored responses stay masked.
- **Cache scoped per caller.** Keys hash the caller scope (user, later API key), model, sampling
  parameters and masked messages. A hit is restored with the current request's own values.
- **No default credentials.** `JWT_SECRET_KEY` is required at startup (clear error with a generate
  command) unless `DEMO_MODE=true`, which generates one per process. Users are seeded only in demo
  mode, with random passwords. A fresh install reports `needs_setup` and the dashboard shows a
  "Create your admin" screen (`GET /setup/status`, `POST /setup`, works once).
- **Login throttling** (5 failures per username+IP in 5 minutes → 429 with `Retry-After`);
  disabled users are rejected at login and with existing tokens.
- **CORS allow-list** from `CORS_ORIGINS`; credentials are never allowed (bearer tokens only).
- `/admin/prompt` (skipped masking, guardrails and limits) **removed**. `/ready` returns status
  only. Provider keys moved to `/admin/provider-keys`, always encrypted (derived from the JWT secret
  if `ENCRYPTION_KEY` is unset; never plaintext) and listed with the last 4 characters only.

### Fixed
- **Errors are errors.** All providers failing → HTTP 502 JSON (`error.code=provider_error`), not
  costed, stored with `status=error`. Rate limit → 429, guardrail block → 422 with the rule name,
  masking failure → 503, policy deny → 403, unknown model → 404. Every request (including blocked
  ones) is stored once with a status and a per-stage trace.
- **Async all the way.** Providers use `AsyncOpenAI`, `AsyncAnthropic` and `google-genai`
  (replacing the deprecated `google-generativeai`); retry backoff uses `asyncio.sleep`; masking runs
  in a worker thread. A slow provider no longer blocks other requests.
- **Real costs.** Provider-reported token usage is used when available; prices moved to
  `gateway_config.yaml` (USD per 1M tokens); a model without a price is recorded with cost `null`
  instead of being priced as gpt-4o-mini. Cache hits cost $0.
- **Honest fallback.** Fallback goes only to equivalent models mapped in `routing.fallbacks` and
  records `fallback_from`; a model without a mapping fails instead of being silently swapped.
  Non-retryable provider errors (400/401/403/404/422) skip straight to the next candidate.
- Model IDs updated (`claude-sonnet-4-5`, `claude-haiku-4-5`, `gemini-2.5-flash`, ...).
- **Atomic rate limits.** `reserve()` checks and records in one locked transaction (10 concurrent
  requests against a limit of 3 → exactly 3 pass); tokens are added when the request finishes.
- **Post-response guardrails enforce.** Rules can `block` (response withheld, 422), `redact`
  (matches replaced with `[REDACTED]`) or `warn`, on both stages. Rules are validated on save.

### Added
- `pipeline.py`: one request pipeline (policy → budget → guardrails → PII → cache → provider →
  output guardrails → cost → storage) shared by `/prompt` and the upcoming `/v1` API.
- Provider types `openai_compatible` (Groq, Ollama, vLLM, OpenRouter) and `demo` (`demo/echo`,
  no key, deterministic reply describing what the gateway did).
- Edit and toggle endpoints (`PUT`) for policies, rate limits and guardrails; `POST
  /admin/guardrails/test`; `PATCH /users/{id}` (role, department, disable).
- `DATABASE_URL`, and a versioned schema init (`schema_version`) replacing runtime `ALTER` hacks.
- Pinned `requirements.txt` / `requirements-dev.txt`, `pyproject.toml` (pytest + ruff config).

### Verification
- `pytest`: 58 tests, run against a temporary database with fake providers and blank provider
  keys (`tests/conftest.py` asserts the DB is the temp one). New tests cover every SEC/COR item,
  including a check that no original PII appears anywhere in the database or logs.
- `ruff check .` clean; dashboard `tsc` and `next build` pass (lint has 6 errors that already exist
  on `main`; the M3 rebuild replaces that file).
- Live smoke on port 8100: setup → `/prompt` with `demo/echo` masked 2 entities and returned the
  `X-Gateway-*` headers; a model with no key returned 502 naming the missing variables.

## 2026-12-07

### Fixed
- **Regular users saw six errors after signing in.** The dashboard always opened on the admin
  Dashboard page and loaded admin-only endpoints, which correctly return 403 for the `user` role.
  The dashboard is now role-aware: it reads the role from `/users/me/`, non-admins see only the
  Playground, and opening an admin page directly shows a "requires admin" card instead of firing
  requests. The sidebar shows the real role instead of a hardcoded "Admin".

### Added
- **`GET /users/me/usage`** — available to any signed-in user. Returns every rate limit that applies
  to them (user, department and global scope) with current usage in the active window, their own
  share of shared pools, time until reset, the fullest limit as a percentage, and request/token/cost
  totals for today (UTC) and all time.
- **Usage meter in the sidebar.** A progress bar with the percentage of the user's tightest limit
  (green under 70%, amber under 90%, red above). Hovering or focusing it shows tokens and requests
  used against each cap, the reset time, and today/all-time totals — no tab switch needed. It
  refreshes every 30 s and right after each Playground prompt.

### Changed
- `rate_limiter.py`: window and scope logic factored into `_applies()` and `_window_usage()` so
  enforcement and the new usage endpoint compute usage identically (behaviour unchanged).

## 2026-11-30

### Fixed
- **Presidio engines rebuilt on every request.** `PII.anonymize_text` constructed a new
  `AnalyzerEngine` (which loads the spaCy `en_core_web_lg` model) and `AnonymizerEngine` per call.
  They are now built once, lazily and thread-safely (`PII.get_engines()`), and reused. A FastAPI
  lifespan hook warms them at startup so the first request doesn't pay the load.
  - Masking time per call (50 calls, same prompt): **371.6 ms p50 / 484.4 ms p95 → 2.8 ms p50 / 3.1 ms p95**.
  - Earlier end-to-end benchmark with a mock provider: the gateway added 390 ms p50 / 513 ms p95 per
    request as shipped, about 95% of it from engine construction. With the analyzer built once it
    added 9.1 ms p95. Cache hits benefit too, because masking runs before the cache lookup (an order
    kept on purpose so raw PII never becomes a cache key).
- **PII masking failed open.** If masking raised, `/prompt` logged a warning and sent the *raw*
  prompt to the provider, cache, DB, and audit log. It now fails closed: the request is rejected
  with HTTP 503, nothing is cached, routed, or stored, and the audit log records only the error type.

### Added
- Tests: a Presidio failure returns 503 and neither the cache nor the provider is called; the
  Presidio engines are constructed once across repeated `anonymize_text` calls (23 tests total).

### Audit notes (known issues, not yet fixed)
- **9 routable models**, not 11: 5 OpenAI (`gpt-4o`, `gpt-4o-mini`, `gpt-3.5-turbo`, `gpt-4`,
  `gpt-4-turbo`), 2 Anthropic (`claude-sonnet-4`, `claude-haiku-4`), 2 Google (`gemini-2.0-flash`,
  `gemini-2.5-pro`) in `gateway_config.yaml` / `config.py`. The README does not state a model count.
- **Virtual keys are stored but never used.** `/admin/keys` saves Fernet-encrypted keys (plaintext
  if `ENCRYPTION_KEY` is unset), but the router reads provider keys only from environment variables;
  `get_active_key` and `rotate_virtual_key` have no callers, and the dashboard has no keys UI.
- **Audit logs are not immutable.** `AuditLog` is an ordinary SQLite table with no append-only
  constraint, hash chain, or tamper detection. There is no delete API, but rows can be edited or
  deleted directly in the database.
- **No PII restore step on responses.** `PIIMapper` keeps a reverse mapping, but
  `get_original_value` is never called, so responses come back with placeholders such as
  `<PERSON>` rather than the original values.
- **Guardrails are empty by default.** Nothing is seeded; pre/post checks run only after an admin
  creates rules via `/admin/guardrails`.
- **Cache is exact-match only.** The key is SHA-256 of `model::masked_prompt` with a 1-hour TTL
  (`ttl_seconds: 3600`); expired entries are only removed when looked up.
- **Token usage is estimated, not provider-reported.** `cost.estimate_cost` counts tokens with
  tiktoken (`cl100k_base` fallback for Anthropic/Google). The OpenAI and Anthropic adapters keep
  the raw response, including the provider's usage block, in `LLMResponse.raw`, but nothing reads it.

## 2026-04-24

### Changed
- Removed the README note about the deprecated Streamlit app, since the app itself was already gone. (`bd85433`)

### Added
Enterprise upgrade (`487f1dd`):
- Multi-provider routing (`providers/` adapters for OpenAI, Anthropic, Google; `router.py`) with
  config-driven fallback chain, retry with exponential backoff, and a per-provider circuit breaker;
  configured via `gateway_config.yaml` / `config.py`.
- Rate limiting per user, department, and global (`rate_limiter.py`), returning 429 with `Retry-After`.
- Exact-match response cache with TTL (`cache.py`, `CacheEntry` table).
- Pre/post guardrails: max/min length, prohibited topics, regex filter, JSON output (`guardrails.py`).
- Encrypted virtual key storage and `/admin/keys` CRUD (`key_manager.py`).
- Prompt templates with `{{variable}}` substitution and a render preview endpoint.
- Admin CRUD for rate limits, guardrails, and templates; analytics endpoints (`/analytics/summary`,
  `/analytics/requests`, `/analytics/users`); `/gateway/config`; `/health` and `/ready` probes.
- Structured JSON logging and request-timing middleware; CORS for the dashboard.
- Next.js dashboard (`dashboard/`) with KPI charts, request explorer, admin pages, and a playground.
- `Dockerfile` and `docker-compose.yml`; complete `requirements.txt`; `claude.md` project notes.
- Test suite expanded to 21 tests covering auth, health, prompt, admin CRUD, analytics, audit logs, and config.

### Changed
- `cost.py` is now the single source of token counting and pricing (tiktoken), used by `main.py`.
- `PII.py` mapping now uses the anonymizer's own item offsets instead of the original text indices;
  dead code removed.
- JWT secret is read from `JWT_SECRET_KEY` instead of being hardcoded (a dev-only fallback remains).
- Database models extended (provider, cache hit, and latency on prompts; structured audit fields;
  user department) with lightweight SQLite column migrations.

### Removed
- Streamlit frontend (`streamlit_app.py`) and `PII_edge_test.py`.

## 2025-11-13

### Added
Initial MVP (`e83d187`):
- FastAPI gateway with OAuth2 password login and JWT auth (`auth.py`), seeded `admin` and `user`
  accounts, and admin-only role checks.
- `/prompt` endpoint that masks PII with Microsoft Presidio (`PII.py`, persisted `pii_mapping.json`)
  before calling OpenAI, and stores prompts in SQLite via SQLModel (`database.py`).
- `/admin/prompt` (no masking), a DB-backed allow/deny policy engine with `/admin/policies` CRUD,
  `/users` creation, and `/audit_logs`.
- Token and cost estimation (inline in `main.py`; a separate `cost.py` helper existed but was not yet wired in).
- Streamlit frontend (`streamlit_app.py`) and initial pytest suite (8 tests).
