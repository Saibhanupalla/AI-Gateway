"""
Response caching with exact-match hash lookups and configurable TTL.

Entries hold the *masked* response and are keyed by the caller's scope (user or API key), the
model, sampling parameters and the masked messages, so one caller never receives another's
cached answer. Placeholders in a hit are restored with the current request's own PII map.
"""
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import select

from database import CacheEntry, get_session

logger = logging.getLogger("ai_gateway.cache")


def cache_key(scope: str, model: str, messages: list[dict], params: Optional[dict] = None) -> str:
    raw = json.dumps(
        {"scope": scope, "model": model, "messages": messages, "params": params or {}},
        sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def get_cached_response(key: str, ttl_seconds: int = 3600) -> Optional[dict]:
    """Return the cached entry for `key`, or None on miss/expiry."""
    session = get_session()
    try:
        entry = session.exec(select(CacheEntry).where(CacheEntry.cache_key == key)).first()
        if entry is None:
            return None
        if entry.created_at:
            created = datetime.fromisoformat(entry.created_at)
            if datetime.now(timezone.utc) - created > timedelta(seconds=ttl_seconds):
                session.delete(entry)
                session.commit()
                return None
        logger.info(f"Cache HIT for key={key[:12]}")
        return {
            "llm_response": entry.response_text,
            "model": entry.model,
            "tokens_used": entry.tokens_used or 0,
            "provider": entry.provider or "cache",
        }
    finally:
        session.close()


def store_cached_response(key: str, model: str, response_text: str, tokens_used: int = 0,
                          provider: str = "") -> None:
    session = get_session()
    try:
        existing = session.exec(select(CacheEntry).where(CacheEntry.cache_key == key)).first()
        if existing:
            session.delete(existing)
            session.flush()
        session.add(CacheEntry(
            cache_key=key, model=model, prompt_hash=key, response_text=response_text,
            tokens_used=tokens_used, cost_usd=None, provider=provider,
            created_at=datetime.now(timezone.utc).isoformat(),
        ))
        session.commit()
    finally:
        session.close()
