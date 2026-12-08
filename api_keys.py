"""
Gateway API keys (`gk_live_…`) issued to applications.

The full key is returned once at creation; only its SHA-256 hash is stored (keys are 256-bit
random, so a fast hash is sufficient). A key acts as its owner user, optionally restricted to a
list of models, with its own rate limit (a `RateLimit` row of scope `key`) and expiry.
"""
import hashlib
import json
import secrets
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import select

from database import ApiKey, Prompt, RateLimit, get_session

KEY_PREFIX = "gk_live_"


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_key(user_id: int, name: str, allowed_models: Optional[list[str]] = None,
               expires_at: Optional[str] = None, rate_limit: Optional[dict] = None) -> tuple[ApiKey, str]:
    """Create a key. Returns (row, raw_key); the raw key is never retrievable again."""
    raw = KEY_PREFIX + secrets.token_urlsafe(32)
    session = get_session()
    try:
        key = ApiKey(
            name=name, key_hash=hash_key(raw), prefix=raw[:len(KEY_PREFIX) + 4], last4=raw[-4:],
            user_id=user_id, allowed_models=json.dumps(allowed_models) if allowed_models else None,
            expires_at=expires_at, created_at=_now(),
        )
        session.add(key)
        session.commit()
        session.refresh(key)
        if rate_limit and (rate_limit.get("max_requests") or rate_limit.get("max_tokens")):
            rule = RateLimit(scope="key", target=str(key.id), window=rate_limit.get("window", "minute"),
                             max_requests=rate_limit.get("max_requests"), max_tokens=rate_limit.get("max_tokens"),
                             created_at=_now())
            session.add(rule)
            session.commit()
            session.refresh(rule)
            key.rate_limit_id = rule.id
            session.add(key)
            session.commit()
            session.refresh(key)
        return key, raw
    finally:
        session.close()


def lookup(raw: str) -> Optional[ApiKey]:
    """The active key for a raw token, or None if unknown, revoked or expired."""
    if not raw.startswith(KEY_PREFIX):
        return None
    session = get_session()
    try:
        key = session.exec(select(ApiKey).where(ApiKey.key_hash == hash_key(raw))).first()
        if key is None or key.revoked_at:
            return None
        if key.expires_at and key.expires_at <= _now():
            return None
        key.last_used_at = _now()
        session.add(key)
        session.commit()
        return key
    finally:
        session.close()


def revoke(key_id: int) -> Optional[ApiKey]:
    session = get_session()
    try:
        key = session.get(ApiKey, key_id)
        if key is None:
            return None
        if not key.revoked_at:
            key.revoked_at = _now()
            session.add(key)
            if key.rate_limit_id:
                rule = session.get(RateLimit, key.rate_limit_id)
                if rule:
                    rule.is_active = False
                    session.add(rule)
            session.commit()
        return key
    finally:
        session.close()


def allowed_models(key: ApiKey) -> Optional[list[str]]:
    return json.loads(key.allowed_models) if key.allowed_models else None


def key_dict(key: ApiKey, usage: Optional[dict] = None, rule: Optional[RateLimit] = None,
             owner: Optional[str] = None) -> dict:
    return {
        "id": key.id,
        "name": key.name,
        "prefix": key.prefix,
        "last4": key.last4,
        "owner": owner,
        "allowed_models": allowed_models(key),
        "rate_limit": None if rule is None else {
            "window": rule.window, "max_requests": rule.max_requests, "max_tokens": rule.max_tokens,
        },
        "expires_at": key.expires_at,
        "revoked_at": key.revoked_at,
        "last_used_at": key.last_used_at,
        "created_at": key.created_at,
        "status": "revoked" if key.revoked_at else (
            "expired" if key.expires_at and key.expires_at <= _now() else "active"),
        "usage": usage or {"requests": 0, "tokens": 0, "cost_usd": 0.0},
    }


def list_keys(user_id: Optional[int] = None) -> list[dict]:
    """Keys with per-key usage; all keys when user_id is None."""
    from database import User
    session = get_session()
    try:
        query = select(ApiKey).order_by(ApiKey.id.desc())
        if user_id is not None:
            query = query.where(ApiKey.user_id == user_id)
        keys = session.exec(query).all()
        ids = [k.id for k in keys]
        usage: dict[int, dict] = {i: {"requests": 0, "tokens": 0, "cost_usd": 0.0} for i in ids}
        if ids:
            for p in session.exec(select(Prompt).where(Prompt.api_key_id.in_(ids))).all():
                u = usage[p.api_key_id]
                u["requests"] += 1
                u["tokens"] += p.tokens_used or 0
                u["cost_usd"] = round(u["cost_usd"] + (p.cost_usd or 0.0), 8)
        rules = {r.id: r for r in session.exec(select(RateLimit).where(RateLimit.scope == "key")).all()}
        names = {u.id: u.username for u in session.exec(select(User)).all()}
    finally:
        session.close()
    return [key_dict(k, usage[k.id], rules.get(k.rate_limit_id), names.get(k.user_id)) for k in keys]
