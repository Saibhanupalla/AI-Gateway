"""Public demo: disposable fixtures, passwordless sessions and a deny-by-default write gate."""
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool
from sqlmodel import select

from auth import User, check_admin_role, create_access_token, create_user_in_db, get_user
from config import settings
from database import ApiKey, Guardrail, RateLimit, get_session

DEMO_USERS = {
    "admin": {"username": "demo-admin", "full_name": "Ada Admin", "department": "platform"},
    "user": {"username": "demo-user", "full_name": "Uma User", "department": "support"},
}


DEMO_POSTS = {"/demo/login", "/demo/setup", "/prompt", "/v1/chat/completions", "/admin/guardrails/test"}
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


class DemoSetup(BaseModel):
    model_config = {"extra": "forbid", "frozen": True}
    limit: Literal[10, 50, 100]
    protected: StrictBool


_settings: dict[str, tuple[float, DemoSetup]] = {}
_lock = threading.Lock()


def setup(req: DemoSetup, user: User = Depends(check_admin_role)):
    now = time.monotonic()
    with _lock:
        for key in [k for k, (expiry, _) in _settings.items() if expiry <= now]:
            del _settings[key]
        if len(_settings) >= 4096 and user.visitor_id not in _settings:
            raise HTTPException(429, "Demo setup capacity reached")
        _settings[user.visitor_id] = (now + settings.access_token_expire_minutes * 60, req)
    return req


def session_rules(user: User):
    with _lock:
        _, config = _settings.get(user.visitor_id, (None, None))
    rules = []
    if user.role == "user" or (config and config.protected):
        rules.append(Guardrail(name="Protect Project Lantern", stage="pre", check_type="prohibited_topics",
                               config_json='{"topics":["Project Lantern"]}', action="block"))
    return config.limit if config else None, rules


def seed_demo():
    if not settings.demo_mode:
        raise RuntimeError("Demo fixtures require an isolated demo database")
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=30)).isoformat()
    with get_session() as session:
        if session.exec(select(RateLimit.id)).first() is not None:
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
        session.commit()
