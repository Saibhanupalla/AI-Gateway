# AI Gateway

A self-hostable LLM gateway: one OpenAI-compatible endpoint in front of OpenAI, Anthropic, Google and
local models that masks personal data before it leaves, enforces budgets, rate limits and guardrails,
caches, falls back between providers, and shows where every token and dollar went.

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
