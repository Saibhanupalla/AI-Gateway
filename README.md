# AI Gateway

A self-hostable LLM gateway: one OpenAI-compatible endpoint in front of OpenAI, Anthropic, Google and
local models that masks personal data before it leaves, enforces budgets, rate limits and guardrails,
caches, falls back between providers, and shows where every token and dollar went.

## Recruiter demo (local echo or optional Gemini)

Run the API with `DEMO_MODE=true PII_SPACY_MODEL=en_core_web_sm` after installing
the small spaCy model. Use one worker. The dashboard detects demo mode from
`/health`. Without a key, `demo/echo` demonstrates masking and streaming, not AI
inference. Use fictional inputs. Each demo login starts with empty request history.
The admin tour adds fictional members and inert key labels in the browser, then
applies session-only limits and a Project Lantern rule. The user tour starts
with that rule enabled. Guided prompts use echo only. Restarting resets the demo database,
sessions and quotas (20 prompts/session, 300 total per UTC day, 500 input tokens).

Optional: set `GOOGLE_API_KEY` **only on the backend** using an AI Studio
project without billing. Playground then prefers `gemini-3.1-flash-lite`.
Google may use submitted content to improve its products; masking can miss details.
Select `demo/echo` to keep the chat local to the gateway. Gemini falls back to
echo on exhaustion or failure before streaming starts. Limits are 512 output
tokens, 10 Gemini attempts per browser and 20 total (`DEMO_GEMINI_DAILY_LIMIT`)
per UTC day. Browser IDs are resettable and counters restart with the process;
these are demo limits, not billing controls.

### Render backend + Vercel dashboard

[Deploy the demo API to Render](https://render.com/deploy?repo=https://github.com/Saibhanupalla/AI-Gateway/tree/v2)
using the Free plan. The Blueprint builds the demo Dockerfile from `v2` and
checks `/ready`. The free service can sleep when idle.
Verify `/health` returns `demo_mode: true`, then set `API_URL` on the Vercel
Next.js project (`dashboard/`) to the actual `https://…onrender.com` origin.
Set `CORS_ORIGINS` on Render to the exact dashboard production origin if it
differs from the Blueprint default. Redeploy the dashboard after changing its URL.

### Alternative: Hugging Face Docker Space (may require PRO)

1. Create a Hugging Face Docker Space on CPU Basic. From this repository root,
   prepare a clean upload directory with only the demo files:

   ```sh
   python3 - <<'PY'
   from pathlib import Path
   import shutil, tempfile
   target = Path(tempfile.mkdtemp(prefix="gateway-space-"))
   template = Path("deploy/space")
   for name in ("README.md", "Dockerfile", ".dockerignore"):
       shutil.copyfile(template / name, target / name)
   for line in (template / ".dockerignore").read_text().splitlines():
       if line.startswith("!"):
           path = Path(line[1:])
           (target / path).parent.mkdir(exist_ok=True)
           shutil.copyfile(path, target / path)
   print(target)
   PY
   ```

2. Build and test that directory locally with Docker before publishing. Upload
   its contents (including `.dockerignore`) at the Space root, **not** the full
   checkout. Do not add keys. Check `/health` reports `demo_mode: true` and
   `/ready` returns 200 on the direct `https://…hf.space` URL.
3. Deploy `dashboard/` as a Next.js project on Vercel with `API_URL` set to
   that direct HTTPS origin (no trailing slash). Set the Space variable
   `CORS_ORIGINS` to the exact Vercel production origin, without a trailing slash.
4. From a private browser window try both roles, send the masking sample in
   Playground, and confirm only `demo/echo` is available. Never point a public
   demo at a personal gateway. A sleeping Space may take time to wake up.

## Features
- **OpenAI-compatible API** (`/v1/chat/completions`, `/v1/models`) with streaming. Existing code
  works by changing `base_url`.
- **PII masking** with Microsoft Presidio. Names, emails, phone numbers, cards and more are
  replaced with numbered placeholders (`<EMAIL_1>`) before a prompt leaves; originals are restored
  only in the reply to the caller and never stored.
- **Per-app API keys** (`gk_live_…`), hashed at rest, with allowed models, rate limit and expiry.
- **Budgets and rate limits** per user, department, API key or globally (429 with `Retry-After`).
- **Guardrails** before and after the model call that block, redact or warn.
- **Routing** with retries, a circuit breaker and fallback to mapped equivalent models.
- **Caching** scoped per user or key. **Real costs** from provider-reported usage.
- **Dashboard** (Next.js) for spend, requests, playground and admin.

## Run it

1. **Install**
   ```bash
   python -m venv .venv && .venv/bin/pip install -r requirements.txt
   .venv/bin/python -m spacy download en_core_web_lg   # or en_core_web_sm and PII_SPACY_MODEL=en_core_web_sm
   npm ci --prefix dashboard
   ```

2. **Configure** `.env` (at least one provider key, or use Ollama/`demo/echo` for free):
   ```env
   JWT_SECRET_KEY=   # required: python -c "import secrets; print(secrets.token_urlsafe(48))"
   OPENAI_API_KEY=
   ANTHROPIC_API_KEY=
   GOOGLE_API_KEY=
   CORS_ORIGINS=http://localhost:3000
   ```

3. **Start**
   ```bash
   .venv/bin/uvicorn main:app --port 8000
   npm run dev --prefix dashboard
   ```

4. Open `http://localhost:3000`. On first run you create the admin account; there are no default
   credentials.

## Use it from your code

`/v1` is the primary API. Create a key in the dashboard (Keys) or with `POST /keys`, then:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8000/v1", api_key="gk_live_...")
stream = client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[{"role": "user", "content": "Draft a reply to jane@example.com"}],
    stream=True,
)
for chunk in stream:
    print(chunk.choices[0].delta.content or "", end="")
```

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer gk_live_..." -H "Content-Type: application/json" \
  -d '{"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hello"}]}'
```

Every response carries `X-Gateway-Request-Id`, `X-Gateway-Cache: hit|miss`, `X-Gateway-Masked: <count>`
and (non-streamed) `X-Gateway-Cost-USD`. Non-streamed bodies and the final streamed chunk include a
`gateway` object with the provider, fallback, masked entity counts, cost and per-stage trace.

The legacy `POST /prompt` (`{"prompt": "...", "model": "..."}`) still works with the same pipeline.

### Free local models with Ollama

Any OpenAI-compatible server works without new code (Groq, vLLM, OpenRouter, LM Studio):

```bash
ollama pull llama3.2
```

In `gateway_config.yaml`, set `enabled: true` on the `ollama` provider (it reads `OLLAMA_BASE_URL`,
default `http://localhost:11434/v1`), then call the gateway with `model="llama3.2"`. The built-in
`demo/echo` model needs no key at all and replies with what the gateway did to your prompt.

## Tests

```bash
OPENAI_API_KEY= ANTHROPIC_API_KEY= GOOGLE_API_KEY= .venv/bin/python -m pytest -q
```

Tests use a temporary database and fake providers; they never call a real provider.
