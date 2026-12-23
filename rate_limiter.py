"""
Token-aware rate limiter.

Enforces per-user, per-department, per-API-key and global token/request budgets stored in the
RateLimit table. `reserve()` checks every applicable rule and records the request in one locked
transaction, so concurrent requests cannot both pass a limit with one slot left; `finalize()`
adds the token count once the response is known.
"""
import logging
import threading
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import delete
from sqlmodel import col, select

from database import RateLimit, RateLimitUsage, get_session

logger = logging.getLogger("ai_gateway.rate_limiter")

# One process serves the gateway (SQLite), so a process lock makes check+record atomic.
_lock = threading.Lock()


class RateLimitExceeded(Exception):
    """Raised when a rate limit is hit."""
    def __init__(self, message: str, retry_after_seconds: int = 60):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


def _get_window_start(window: str) -> datetime:
    """Return the start-of-window datetime for 'minute', 'hour', or 'day'."""
    now = datetime.now(timezone.utc)
    if window == "minute":
        return now.replace(second=0, microsecond=0)
    elif window == "hour":
        return now.replace(minute=0, second=0, microsecond=0)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _applies(rule: RateLimit, username: str, department: Optional[str],
             api_key_id: Optional[int] = None) -> bool:
    if rule.scope == "user":
        return rule.target == username
    if rule.scope == "department":
        return department is not None and rule.target == department
    if rule.scope == "key":
        return api_key_id is not None and rule.target == str(api_key_id)
    return True  # global


def _active_rules(session) -> list[RateLimit]:
    return [r for r in session.exec(select(RateLimit)).all() if r.is_active is not False]


def _window_usage(session, rule: RateLimit, username: Optional[str] = None) -> tuple[int, int]:
    """Tokens and requests counted against a rule in its current window.

    User and key rules always count only their own subject. For department and global rules,
    which are shared pools, pass ``username`` to get one user's share, or omit it for the pool.
    """
    query = select(RateLimitUsage).where(
        RateLimitUsage.rate_limit_id == rule.id,
        col(RateLimitUsage.timestamp) >= _get_window_start(rule.window).isoformat(),
    )
    if rule.scope == "user":
        query = query.where(RateLimitUsage.username == rule.target)
    elif rule.scope == "visitor":
        # In the demo the subject is the signed session id, not the shared account name.
        query = query.where(RateLimitUsage.username == username)
    elif rule.scope == "key":
        query = query.where(RateLimitUsage.api_key_id == int(rule.target or 0))
    elif username is not None:
        query = query.where(RateLimitUsage.username == username)
    usages = session.exec(query).all()
    return sum(u.tokens_used or 0 for u in usages), len(usages)


def _describe(rule: RateLimit) -> str:
    return f"{rule.scope}={rule.target or 'all'} per {rule.window}"


def reserve(username: str, department: Optional[str] = None,
            api_key_id: Optional[int] = None, *, demo_session=None, session_limit=None) -> list[int]:
    """Check all applicable limits and count this request against them, atomically.

    Returns the usage row ids to pass to `finalize()`. Raises RateLimitExceeded.
    """
    with _lock:
        session = get_session()
        try:
            rules = [r for r in _active_rules(session) if _applies(r, username, department, api_key_id)]
            if demo_session:
                session.execute(delete(RateLimitUsage).where(
                    RateLimitUsage.timestamp < _get_window_start("day").isoformat()))
            for rule in rules:
                if session_limit and rule.scope == "global":
                    _, count = _window_usage(session, rule, demo_session)
                    if count >= session_limit:
                        raise RateLimitExceeded(f"Session request limit exceeded ({count}/{session_limit})",
                                                retry_after_seconds=_seconds_until_window_end(rule.window))
                subject = username if rule.scope == "visitor" else None
                total_tokens, total_requests = _window_usage(session, rule, subject)
                if rule.max_tokens and total_tokens >= rule.max_tokens:
                    raise RateLimitExceeded(
                        f"Token limit exceeded ({total_tokens}/{rule.max_tokens}) for {_describe(rule)}",
                        retry_after_seconds=_seconds_until_window_end(rule.window),
                    )
                if rule.max_requests and total_requests >= rule.max_requests:
                    raise RateLimitExceeded(
                        f"Request limit exceeded ({total_requests}/{rule.max_requests}) for {_describe(rule)}",
                        retry_after_seconds=_seconds_until_window_end(rule.window),
                    )
            now = datetime.now(timezone.utc).isoformat()
            rows = [
                RateLimitUsage(rate_limit_id=r.id, api_key_id=api_key_id,
                               username=demo_session if demo_session and r.scope == "global" else username,
                               tokens_used=0, timestamp=now)
                for r in rules
            ]
            session.add_all(rows)
            session.commit()
            return [row.id for row in rows]
        finally:
            session.close()


def finalize(usage_ids: list[int], tokens_used: int) -> None:
    """Record the finished request's tokens on its reserved usage rows."""
    if not usage_ids:
        return
    session = get_session()
    try:
        for row in session.exec(select(RateLimitUsage).where(col(RateLimitUsage.id).in_(usage_ids))).all():
            row.tokens_used = tokens_used or 0
            session.add(row)
        session.commit()
    finally:
        session.close()


def get_limit_status(username: str, department: Optional[str] = None,
                     api_key_id: Optional[int] = None) -> list[dict]:
    """Current-window usage of every limit that applies, counted exactly as reserve() counts it."""
    session = get_session()
    try:
        status = []
        for rule in _active_rules(session):
            if not _applies(rule, username, department, api_key_id):
                continue
            used_tokens, used_requests = _window_usage(session, rule, username if rule.scope == "visitor" else None)
            own_tokens, own_requests = _window_usage(session, rule, username)
            status.append({
                "id": rule.id,
                "scope": rule.scope,
                "target": rule.target,
                "window": rule.window,
                "max_tokens": rule.max_tokens,
                "max_requests": rule.max_requests,
                "used_tokens": used_tokens,
                "used_requests": used_requests,
                "own_tokens": own_tokens,
                "own_requests": own_requests,
                "resets_in_seconds": _seconds_until_window_end(rule.window),
            })
        return status
    finally:
        session.close()


def record_usage(username: str, tokens_used: int, department: Optional[str] = None,
                 api_key_id: Optional[int] = None):
    """Record usage against all applicable rules without checking them (used for seeding/tests)."""
    session = get_session()
    try:
        now = datetime.now(timezone.utc).isoformat()
        for rule in _active_rules(session):
            if _applies(rule, username, department, api_key_id):
                session.add(RateLimitUsage(rate_limit_id=rule.id, username=username,
                                           api_key_id=api_key_id, tokens_used=tokens_used, timestamp=now))
        session.commit()
    finally:
        session.close()


def _seconds_until_window_end(window: str) -> int:
    now = datetime.now(timezone.utc)
    if window == "minute":
        return 60 - now.second
    elif window == "hour":
        return 3600 - (now.minute * 60 + now.second)
    elif window == "day":
        return 86400 - (now.hour * 3600 + now.minute * 60 + now.second)
    return 60
