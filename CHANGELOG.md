# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); entries are grouped by date, newest first.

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
