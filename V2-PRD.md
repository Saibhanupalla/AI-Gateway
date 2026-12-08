# AI Gateway — V2 PRD

**Status:** Approved for planning, not started · **Owner:** Sai Bhanu Palla · **Written:** 2026-12-08
**Design reference:** [`docs/v2/concept.jpg`](docs/v2/concept.jpg)

---

## 1. Summary

AI Gateway is a self-hostable LLM gateway: one endpoint in front of OpenAI, Anthropic, Google and local models
that masks personal data before it leaves, enforces budgets and rate limits, caches, falls back between providers,
and shows where every token and dollar went.

V2 makes it **demo-able and installable**, not a commercial launch. Running cost must stay at **$0/month**.

| Path | Who | How |
|---|---|---|
| **Try it live** | Recruiters, friends | Open the dashboard link, click "Try as admin" or "Try as user". No sign-up. |
| **Run your own** | Developers | `git clone` → `cp .env.example .env` → add any provider key (or use Ollama for free) → `docker compose up`. Point the official `openai` SDK at it. |

## 2. Goals and non-goals

### Goals
1. Fix the security and correctness problems a code reviewer would spot in a public repo.
2. A drop-in **OpenAI-compatible API** with streaming, so existing code works by changing `base_url`.
3. A Playground that **shows the pipeline working** on each request (masking, guardrails, cache, routing, cost).
4. An award-quality, accessible dashboard that tells a story (spend, pipeline, requests), not a neon template.
5. A one-click live demo with seeded data, a free model, and hard limits.
6. A clean one-command self-install with a first-run setup screen.

### Non-goals (V2)
- Organisations/teams/projects, SSO, dollar billing, invoices.
- Postgres/Redis/Helm/Kubernetes, horizontal scaling.
- More than: OpenAI, Anthropic, Google, plus **OpenAI-compatible** providers (Groq, Ollama, vLLM, OpenRouter).

## 3. Constraints

- **Cost:** $0. Dashboard on **Vercel Hobby**; backend on a **Hugging Face Space** (Docker, free CPU, sleeps after
  inactivity); free model via **Gemini free tier or Groq free tier**; a built-in **demo model** that needs no key.
- **Stack stays:** FastAPI + SQLModel (SQLite), Next.js dashboard in `dashboard/`. SQLite is fine; the demo DB
  is reseeded on start.
- **Tests never call real providers.** Use a fake provider and an isolated temp database.
- **Secrets:** provider keys only via env/host secrets. Never commit or print them.

## 4. Current state (audited 2026-12-08, `main` @ `ad76233`)

Works today: `/prompt` pipeline (policy → rate limit → template → guardrails → Presidio PII masking that fails closed
→ exact-match cache → routing with retry, fallback and circuit breaker → cost → DB → audit), JWT auth, roles,
role-aware dashboard with a usage meter, 27 tests.

Problems:
- **Security**
  - Original PII values are written into `AuditLog.details` (`main.py` ~568 uses `pii_mapping` keys, which contain
    the original value). Defeats the main privacy claim.
  - `pii_mapping.json` (global plaintext original↔masked map) is tracked in the public repo since `e83d187`
    (contents appear to be test data) and is listed in `.gitignore` but still tracked.
  - Cache is keyed on model + masked prompt only → shared across users.
  - JWT secret silently falls back to a hard-coded dev key; `admin/admin123` and `user/user123` re-seeded every
    start and advertised on the login screen; no login throttling; the `disabled` flag is never checked.
  - CORS allows `*` with credentials.
  - `/admin/prompt` skips masking, guardrails, policy and rate limits, and stores raw prompts.
  - `/ready` leaks exception text; provider-key list shows 8 key characters.
- **Correctness**
  - All providers failing → HTTP 200 with `llm_response: "Gateway error…"`, costed and stored.
  - Fallback silently swaps the model. Cost is estimated with tiktoken, unknown models priced as gpt-4o-mini.
  - Sync SDKs and `time.sleep` inside `async def` → one slow call blocks the server.
  - PII mapping is wrong for multiple entities of the same type. Masked placeholders are never restored in responses.
  - Anthropic model IDs (`claude-sonnet-4`) likely invalid; Google uses the deprecated `google-generativeai` SDK.
  - Post-response guardrails only log. Rate limits are check-then-record (not atomic).
- **API gaps:** no `/v1/chat/completions`, no `/v1/models`, no streaming, no per-app API keys (`VirtualKey` stores
  provider keys and is unused by the router), only single-message prompts, 30-minute JWT with no refresh.
- **Dashboard:** one 995-line client component, page switching via `useState` (no URLs), emoji icons, neon/gradient
  palette, render-blocking Google Fonts import, hard-coded Playground model list, errors swallowed to
  `console.error` (Dashboard skeleton forever on error), no mobile nav (sidebar hidden ≤ 768px with no toggle),
  nav items are clickable `<div>`s, modals without focus trap/Escape, unlabeled inputs, no UI for audit logs,
  templates, provider keys or config.
- **Ops:** `docker-compose.yml` references a non-existent `dashboard/Dockerfile`, declares an unused Redis, mounts a
  volume where the DB isn't; no `.dockerignore` (would copy `.env` and the DB into the image); no CI; no LICENSE;
  unpinned deps; stale `claude.md`; create-next-app leftovers.

## 5. Requirements

Priority: **P0** must ship in V2 · **P1** should ship · **P2** nice to have.

### 5.1 Security and correctness (P0)

| ID | Requirement | Acceptance |
|---|---|---|
| SEC-1 | Audit log never contains original PII: record entity **types and counts** only. | Test: prompt with an email → audit row contains `EMAIL_ADDRESS:1`, not the address. |
| SEC-2 | Remove global `pii_mapping.json`. Masking map is **per request, in memory**; placeholders are numbered (`<EMAIL_1>`, `<EMAIL_2>`) so multiple entities of a type map correctly. `git rm --cached pii_mapping.json`. History purge only if the owner confirms real data. | Test with two emails → both restored correctly. |
| SEC-3 | **Restore** original values in the response returned to the caller (configurable `restore_pii: true` default). Stored response stays masked. | Test. |
| SEC-4 | Cache key includes the caller's scope (user or API key). | Test: user B never gets user A's cached response. |
| SEC-5 | `JWT_SECRET_KEY` required at startup (fail fast with a clear message), except in `DEMO_MODE` where it is auto-generated per process. | — |
| SEC-6 | No default credentials. **First-run setup:** if no admin exists, the dashboard shows a "Create your admin" screen. Seeded users exist only in `DEMO_MODE`. Remove credentials from the login screen. | Fresh install → setup screen. |
| SEC-7 | Login throttling (e.g. 5 failures / 5 min per username+IP); `disabled` users rejected. | Tests. |
| SEC-8 | CORS allow-list from `CORS_ORIGINS` env (comma-separated). No `*` with credentials. | — |
| SEC-9 | `/admin/prompt` removed, or kept but audited with a reason and still masked. Recommendation: remove. | — |
| SEC-10 | `/ready` returns status only; key list shows last 4 characters only. | — |
| COR-1 | All providers failed → HTTP **502** with a JSON error; not costed; stored with `status=error`. Rate-limit → 429, guardrail block → 422/400 with reason, masking failure → 503. | Tests for each. |
| COR-2 | **Async providers** (`AsyncOpenAI`, `AsyncAnthropic`, `google-genai`), `asyncio.sleep` backoff; no blocking calls in the event loop. | A slow fake provider doesn't block `/health`. |
| COR-3 | Use provider-reported token usage for cost when available; unknown model → cost `null`, not gpt-4o-mini. Price table in `gateway_config.yaml`. | — |
| COR-4 | Fallback across providers keeps a **mapped equivalent model** from config (or fails) and records `fallback_from` on the request. | — |
| COR-5 | Fix Anthropic model IDs; move Google to `google-genai`. | — |
| COR-6 | Rate-limit check and record atomic (single transaction / lock). Post-response guardrails can **block or redact**, not only log. | Tests. |

### 5.2 Developer API (P0)

| ID | Requirement | Acceptance |
|---|---|---|
| API-1 | `POST /v1/chat/completions`, OpenAI-compatible: `messages` (system/user/assistant), `model`, `temperature`, `max_tokens`, `stream`. Runs the full pipeline on every user/system message. | The official `openai` Python SDK with `base_url` works unchanged, streamed and non-streamed (test with a fake provider). |
| API-2 | **Streaming** via SSE in OpenAI chunk format, ending with `[DONE]`. PII restoration works on streamed output (buffer placeholder tokens). | Test. |
| API-3 | `GET /v1/models` lists configured models. | — |
| API-4 | **Per-app API keys** `gk_live_…`: hashed at rest, shown once on creation, owner user, optional allowed models, rate limit and expiry, revoke. Accepted as `Authorization: Bearer gk_…` on `/v1/*` and `/prompt`. | Create → use → revoke → 401. |
| API-5 | Response headers: `X-Gateway-Request-Id`, `X-Gateway-Cache: hit|miss`, `X-Gateway-Masked: <count>`, `X-Gateway-Cost-USD`. | — |
| API-6 | **OpenAI-compatible provider type** (configurable `base_url`) so Groq, Ollama, vLLM, OpenRouter work without new code. | Ollama example in README. |
| API-7 | Keep `/prompt` for backward compatibility; document `/v1` as primary. | — |

### 5.3 Demo mode (P0)

| ID | Requirement |
|---|---|
| DM-1 | `DEMO_MODE=true` env flag. |
| DM-2 | Login screen shows **"Try as admin"** and **"Try as user"** buttons (one click, no typing). |
| DM-3 | On start, seed realistic data: ~500 requests over 30 days across models, users, keys; some blocked by guardrails, some masked, some cached, a few 429s and one provider fallback. Charts are never empty. |
| DM-4 | Models available: the free model (Gemini free tier or Groq, key in host secrets) **and** a built-in `demo/echo` model that needs no key and returns a deterministic reply describing what the gateway did. If the free model's quota is hit, Playground falls back to `demo/echo` with a notice. |
| DM-5 | Hard limits in demo: per-visitor (per session) 20 prompts/day, global 300/day, max 500 input tokens. Uses the gateway's own rate limiter. |
| DM-6 | Destructive admin actions are disabled in demo (deleting users, changing provider keys, editing CORS); the UI explains why ("Disabled in the live demo — run it yourself to try this"). Creating policies, limits, guardrails and keys works but is reset on restart. |
| DM-7 | A dismissible **"What to try"** panel: (1) send a prompt with an email and phone number and watch them get masked; (2) create a guardrail that blocks "password" and trigger it; (3) set a tiny rate limit and hit it; (4) copy the `openai` SDK snippet. |

### 5.4 Dashboard design and UX (P0) — see `docs/v2/concept.jpg`

**Direction:** calm, precise, Swiss. Light theme first: warm grey `#EDEDEA` background, white panels with hairline
borders, near-black text, **one** accent (signal orange `#FF5B1F`), dark theme as a sibling. A tight grotesk for UI,
a monospace for every number, ID, model name and cost. No emoji, gradients, glows, rainbow KPI cards, or uppercase
micro-labels everywhere.

| ID | Requirement |
|---|---|
| UI-1 | **App Router pages with real URLs:** `/overview`, `/requests`, `/requests/[id]`, `/playground`, `/keys`, `/limits`, `/guardrails`, `/policies`, `/users`, `/settings`, `/setup`, `/login`. Refresh and bookmarks work. Split the 995-line `page.tsx` into components. |
| UI-2 | **Overview:** hero number (spend this month vs budget, with a thin progress line), 30-day spend line chart with "Today" marker, the **pipeline strip** (Auth → Budget → Guardrails → PII → Cache → Provider, each with a count: passed/blocked/masked/hit, p95 latency), and the last 10 requests. Date-range selector (24h/7d/30d). |
| UI-3 | **Requests:** server-side pagination, search, filters (model, user/key, status, cache, PII, date); row → detail page with a **step timeline** (each pipeline stage, timing, decision), masked prompt vs response, provider attempts, cost; CSV export. |
| UI-4 | **Playground:** models from `/v1/models`; streaming chat with history and system prompt; temperature/max tokens; a side panel showing for the last request: entities masked (before/after diff), guardrail results, cache hit/miss, provider and fallback, tokens, cost, latency; **"Copy as curl / Python / JS"** using a selected API key. Optional P1: compare two models side by side. |
| UI-5 | **Keys:** create (shown once with copy button), list (last 4 chars), revoke, per-key usage. |
| UI-6 | **Limits / Guardrails / Policies:** edit and toggle, not just create/delete; inline validation; confirm on delete; guardrail **presets** and a "test this rule" box. |
| UI-7 | **Users (admin):** create, disable, change role; per-user usage. |
| UI-8 | Keep and restyle the **usage meter** (sidebar bar + hover breakdown) for every user. |
| UI-9 | **States everywhere:** skeletons that match the layout, empty states with a next action, error states with retry, toasts for actions. No `console.error`-only failures. 401 → redirect to login with "Session expired". |
| UI-10 | **Mobile:** sidebar becomes a drawer with a toggle; tables become stacked rows; Playground stacks. |
| UI-11 | **Accessibility (WCAG 2.2 AA):** nav is links, modals are `<dialog>` with focus trap and Escape, labels tied to inputs, keyboard-operable rows, AA contrast in both themes, reduced motion. |
| UI-12 | Icon set (e.g. Lucide or Phosphor) instead of emoji; fonts via `next/font` (no render-blocking `@import`); remove create-next-app leftovers and "v2.0 Enterprise". |

### 5.5 Run your own (P0)

| ID | Requirement |
|---|---|
| SH-1 | Working `docker compose up`: backend Dockerfile + **dashboard Dockerfile**, SQLite on a named volume at the real DB path, no Redis, `.dockerignore` excluding `.env`, `*.db`, `.venv`, `node_modules`. Dashboard reads the API URL at runtime (not baked in). |
| SH-2 | `.env.example` with every variable commented: provider keys (OpenAI, Anthropic, Google, Groq), `OLLAMA_BASE_URL`, `JWT_SECRET_KEY` (with a generate command), `CORS_ORIGINS`, `DEMO_MODE`. |
| SH-3 | `DATABASE_URL` env (default SQLite path). Replace runtime `ALTER TABLE` hacks with Alembic migrations or a single versioned schema init. |
| SH-4 | `python -m gateway doctor` (or `make doctor`): checks env, DB, each configured provider with a tiny call, and prints plain-language fixes. |
| SH-5 | README: "Try it live" + GIF; what it is (2 sentences); quick start (3 commands); "Use it from your code" (openai SDK, curl, LangChain); free local setup with Ollama; configuration reference; troubleshooting; architecture diagram. |
| SH-6 | MIT LICENSE, SECURITY.md, repo description/topics/homepage. Update or delete stale `claude.md`. Pin dependencies (lockfile). |

### 5.6 Hosting the demo (P0)

| ID | Requirement |
|---|---|
| HO-1 | Backend image runs on a **Hugging Face Space** (Docker SDK, port 7860, `DEMO_MODE=true`, free model key as a Space secret). Presidio + spaCy model baked into the image (use `en_core_web_md`/`sm` if RAM/time requires; record the accuracy trade-off). |
| HO-2 | Dashboard on **Vercel Hobby**, API URL pointing to the Space; `CORS_ORIGINS` set to the Vercel URL. |
| HO-3 | Cold start: the dashboard pings `/health`; while the Space wakes it shows a designed "Waking the gateway up (~1 min)" screen, with a link to the README video. |

### 5.7 Quality (P0)

| ID | Requirement |
|---|---|
| QA-1 | Tests use a temp database and a fake provider; never the real `ai_gateway.db` or real keys. |
| QA-2 | New tests: routing/fallback/circuit breaker, cache scoping, guardrail enforcement (pre and post), 429 enforcement, cost math, PII masking + restoration, `/v1` (stream and non-stream via the `openai` SDK), API keys, setup flow, demo seeding. |
| QA-3 | GitHub Actions: `ruff`, `pytest`, dashboard `lint` + `tsc` + `next build`, and a `docker compose build` smoke test. |
| QA-4 | Playwright smoke test of the dashboard (login → overview → playground prompt with demo model). |

## 6. Success metrics

- `docker compose up` → first masked, **streamed** response via the official `openai` SDK in under 5 minutes.
- No original PII stored anywhere (DB, logs, files) — verified by a test that greps all stores after a PII prompt.
- Live demo: a recruiter reaches a working Playground response in ≤ 2 clicks.
- Lighthouse Accessibility ≥ 95 on Overview and Playground; dashboard usable at 375px wide.
- CI green.

## 7. Milestones

| # | Milestone | Contents | Estimate |
|---|---|---|---|
| M1 | Safe and correct | SEC-1…10, COR-1…6, QA-1 | 4–5 days |
| M2 | Developer API | API-1…7, QA-2 (API parts) | 4–5 days |
| M3 | Dashboard rebuild | UI-1…12 | 6–7 days |
| M4 | Demo mode + hosting | DM-1…7, HO-1…3 | 2–3 days |
| M5 | Run your own + CI | SH-1…6, QA-3…4, README, portfolio link | 2–3 days |

## 8. Risks

| Risk | Mitigation |
|---|---|
| Free Space RAM/cold start with Presidio + spaCy | Smaller spaCy model; lazy warm-up already exists; designed wake-up screen. |
| Free model quota exhausted by visitors | DM-5 limits; `demo/echo` fallback; gateway's own limiter. |
| Streaming + PII restoration complexity | Buffer around placeholder boundaries; test thoroughly; fall back to non-restored stream if needed (documented). |
| Scope creep in the dashboard | P0 pages first (Overview, Requests, Playground, Keys); others restyled in place. |

## 9. Decisions (2026-12-08)

1. Free model for the demo: **Gemini free tier** (plus the built-in `demo/echo` model).
2. `pii_mapping.json`: **no history purge** (contents are test data). Untrack it on the `v2` branch (SEC-2).
3. Product name stays **AI Gateway**.

## 10. Rules for whoever implements this

- The owner has uncommitted edits to `.gitignore` and `pii_mapping.json`. Do not stage, revert, or commit those
  edits (SEC-2's `git rm --cached` is the only exception, and only after confirming with the owner).
- Work on a branch `v2`; commit by milestone; stage files by explicit path.
- Add a dated entry to `CHANGELOG.md` per milestone (what changed, why, how verified).
- Never print or commit secrets. Tests must not call real providers.
- Do not deploy, force-push, or merge to `main` without the owner's go-ahead.
- The owner's backend often runs on port 8000 and dashboard on 3000; use other ports for your own test servers.
