"""
Token-aware rate limiter.

Enforces per-user, per-department, and global token/request budgets
stored in the RateLimit database table.
"""
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional
from sqlmodel import select, col
from database import get_session, RateLimit, RateLimitUsage

logger = logging.getLogger("ai_gateway.rate_limiter")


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
    elif window == "day":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _applies(rule: RateLimit, username: str, department: Optional[str]) -> bool:
    if rule.scope == "user":
        return rule.target == username
    if rule.scope == "department":
        return rule.target == department
    return True  # global


def _window_usage(session, rule: RateLimit, username: Optional[str] = None) -> tuple[int, int]:
    """Tokens and requests counted against a rule in its current window.

    User rules always count only their own user. For department and global
    rules, which are shared pools, pass ``username`` to get one user's share,
    or omit it for the whole pool.
    """
    query = select(RateLimitUsage).where(
        RateLimitUsage.rate_limit_id == rule.id,
        col(RateLimitUsage.timestamp) >= _get_window_start(rule.window).isoformat(),
    )
    if rule.scope == "user":
        query = query.where(RateLimitUsage.username == rule.target)
    elif username is not None:
        query = query.where(RateLimitUsage.username == username)
    usages = session.exec(query).all()
    return sum(u.tokens_used for u in usages), len(usages)


def check_rate_limit(
    username: str,
    department: Optional[str] = None,
) -> None:
    """
    Check all applicable rate limits for a user.
    Raises RateLimitExceeded if any limit is breached.
    """
    session = get_session()
    try:
        for rule in session.exec(select(RateLimit)).all():
            if not _applies(rule, username, department):
                continue
            total_tokens, total_requests = _window_usage(session, rule)

            if rule.max_tokens and total_tokens >= rule.max_tokens:
                raise RateLimitExceeded(
                    f"Token limit exceeded ({total_tokens}/{rule.max_tokens}) "
                    f"for {rule.scope}={rule.target or 'all'} per {rule.window}",
                    retry_after_seconds=_seconds_until_window_end(rule.window),
                )
            if rule.max_requests and total_requests >= rule.max_requests:
                raise RateLimitExceeded(
                    f"Request limit exceeded ({total_requests}/{rule.max_requests}) "
                    f"for {rule.scope}={rule.target or 'all'} per {rule.window}",
                    retry_after_seconds=_seconds_until_window_end(rule.window),
                )
    finally:
        session.close()


def get_limit_status(username: str, department: Optional[str] = None) -> list[dict]:
    """Current-window usage of every limit that applies to a user, counted
    exactly as check_rate_limit counts it."""
    session = get_session()
    try:
        status = []
        for rule in session.exec(select(RateLimit)).all():
            if not _applies(rule, username, department):
                continue
            used_tokens, used_requests = _window_usage(session, rule)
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


def record_usage(
    username: str,
    tokens_used: int,
    department: Optional[str] = None,
):
    """Record a request's token usage against all applicable rate limit rules."""
    session = get_session()
    try:
        for rule in session.exec(select(RateLimit)).all():
            if not _applies(rule, username, department):
                continue

            usage = RateLimitUsage(
                rate_limit_id=rule.id,
                username=username,
                tokens_used=tokens_used,
                timestamp=datetime.now(timezone.utc).isoformat(),
            )
            session.add(usage)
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
