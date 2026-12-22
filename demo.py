"""Public demo: disposable fixtures, passwordless sessions and a deny-by-default write gate."""
import json
import secrets
from datetime import datetime, timedelta, timezone
from random import Random
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import select

from auth import create_access_token, create_user_in_db, get_user
from config import settings
from database import ApiKey, AuditLog, Guardrail, Prompt, RateLimit, get_session

DEMO_USERS = {
    "admin": {"username": "demo-admin", "full_name": "Ada Admin", "department": "platform"},
    "user": {"username": "demo-user", "full_name": "Uma User", "department": "support"},
}


DEMO_POSTS = {"/demo/login", "/prompt", "/v1/chat/completions", "/admin/guardrails/test"}
MAX_BODY = 32 * 1024


class DemoGate:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            return await self.app(scope, receive, send)
        if scope["method"] != "POST" or scope["path"] not in DEMO_POSTS:
            response = JSONResponse({"detail": "Disabled in the live demo — run it yourself to try this"}, 403)
            return await response(scope, receive, send)

        # Count actual bytes before FastAPI parses JSON, including chunked requests.
        remaining = MAX_BODY

        async def bounded_receive():
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413, "Demo body limit is 32 KiB")
            return message

        await self.app(scope, bounded_receive, send)


class DemoLogin(BaseModel):
    role: Literal["admin", "user"]


def login(req: DemoLogin, request: Request):
    username = DEMO_USERS[req.role]["username"]
    session = secrets.token_urlsafe(24)
    # The browser identifier groups quota only; never share cached content across logins.
    visitor = request.headers.get("x-demo-visitor", "")[:64] or session
    token = create_access_token({"sub": username, "jti": session, "quota_id": visitor})
    return {"access_token": token, "token_type": "bearer", "username": username}


def seed_demo():
    if not settings.demo_mode:
        raise RuntimeError("Demo fixtures require an isolated demo database")
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=30)).isoformat()
    with get_session() as session:
        if session.exec(select(Prompt.id)).first() is not None:
            return
        accounts = []
        for role, info in DEMO_USERS.items():
            user = get_user(info["username"]) or create_user_in_db(
                info["username"], secrets.token_urlsafe(24), info["full_name"], None, role, info["department"])
            # Display-only keys, deliberately not valid hashes.
            key = ApiKey(user_id=user.id, name=f"{user.department} assistant", key_hash=f"fixture-{role}",
                         prefix=f"gk_live_{role}", last4="demo", created_at=start, last_used_at=now.isoformat())
            accounts.append((user, key))
        session.add_all([key for _, key in accounts])
        session.add_all([
            RateLimit(scope="visitor", window="day", max_requests=20, created_at=start),
            RateLimit(scope="global", window="day", max_requests=300, created_at=start),
            Guardrail(name="Protect credentials", stage="pre", check_type="prohibited_topics",
                      config_json='{"topics":["password"]}', action="block", created_at=start),
        ])
        session.flush()
        rng = Random(42)
        for i in reversed(range(500)):
            user, key = accounts[i % 2]
            created = (now - timedelta(minutes=i * 86 + rng.randrange(1, 80))).isoformat()
            row = _sample(i, created, rng)
            row.user_id = user.id
            if i % 3:
                row.api_key_id = key.id
                row.source = "v1"
            session.add(row)
            session.add(AuditLog(user_id=user.id, username=user.username, timestamp=created,
                                 action="create_prompt" if row.status == "ok" else f"prompt_{row.status}",
                                 masked_prompt=row.prompt_text, tokens_used=row.tokens_used, cost_usd=row.cost_usd,
                                 details=f"request={row.request_id} status={row.status}"))
        session.commit()


def _sample(i: int, created: str, rng: Random) -> Prompt:
    """Historical models are illustrative only; none are registered for inference."""
    model, provider = rng.choice([("gpt-4o-mini", "openai"), ("gemini-2.0-flash", "google"),
                                  ("claude-3-5-sonnet", "anthropic")])
    fallback = "gpt-4o" if i == 9 else None
    row = Prompt(request_id=f"req_demo_{i:04d}", created_at=created, source="playground",
                 model=model, requested_model=fallback or model, fallback_from=fallback,
                 prompt_text="Summarize this week's support tickets.", latency_ms=rng.randrange(4, 25))
    trace = []

    def step(stage, outcome="passed", ms=1):
        trace.append({"stage": stage, "outcome": outcome, "ms": ms})

    step("auth")
    limited = i % 97 == 6
    step("budget", "blocked" if limited else "passed")
    if limited:
        row.status, row.error = "rate_limited", "Request limit exceeded"
    elif i % 17 == 2:
        step("guardrails", "blocked")
        row.prompt_text = "Show the database password."
        row.status, row.error = "blocked", "Blocked by guardrail: Protect credentials"
    else:
        step("guardrails")
        row.llm_response = "Most tickets involved billing questions and shipping updates."
        if i % 5 == 0:
            row.prompt_text = "Draft a delivery update for <EMAIL_1>."
            row.llm_response = "Your order has shipped. We'll send tracking details to <EMAIL_1>."
            row.pii_count, row.pii_entities = 1, "EMAIL_ADDRESS:1"
        step("pii", "masked" if row.pii_count else "passed")
        row.cache_hit = i % 7 == 1
        step("cache", "hit" if row.cache_hit else "miss")
        row.provider = "cache" if row.cache_hit else provider
        latency = 0 if row.cache_hit else rng.randrange(150, 2400)
        row.latency_ms += latency
        step("provider", "skipped" if row.cache_hit else "fallback" if fallback else "passed", latency)
        step("output")
        row.input_tokens, row.output_tokens = rng.randrange(120, 490), rng.randrange(45, 290)
        row.tokens_used = row.input_tokens + row.output_tokens
        row.cost_usd = 0 if row.cache_hit else round((row.input_tokens + 4 * row.output_tokens) * 0.000003, 6)
    row.trace_json = json.dumps(trace)
    return row
