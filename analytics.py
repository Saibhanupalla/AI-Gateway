"""
Dashboard analytics: overview (spend, series, pipeline counts), request explorer, request detail
and CSV export. Admins see every request; other users see only their own.
"""
import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_
from sqlmodel import col, select

from auth import User, get_current_user
from config import load_config, settings
from database import ApiKey, Prompt, get_session
from database import User as DBUser

router = APIRouter()

RANGES = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}


def monthly_budget_usd() -> Optional[float]:
    env = os.getenv("MONTHLY_BUDGET_USD", "").strip()
    if env:
        return float(env)
    return load_config().budget_monthly_usd


def _scope(query, user: User):
    if settings.demo_mode:
        return query.where(Prompt.demo_session == user.visitor_id)
    return query if user.role == "admin" else query.where(Prompt.user_id == user.id)


def _trace(p: Prompt) -> list[dict]:
    try:
        return json.loads(p.trace_json) if p.trace_json else []
    except json.JSONDecodeError:
        return []


def _stage(trace: list[dict], name: str) -> Optional[dict]:
    return next((s for s in trace if s.get("stage") == name), None)


def _p95(values: list[float]) -> Optional[float]:
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(round(0.95 * (len(values) - 1))))], 1)


def pipeline_counts(rows: list[Prompt]) -> dict:
    """Per-stage counts in pipeline order, derived from each request's status and trace."""
    counts = {
        "auth": {"passed": 0, "blocked": 0},
        "budget": {"passed": 0, "blocked": 0},
        "guardrails": {"passed": 0, "blocked": 0, "redacted": 0},
        "pii": {"checked": 0, "masked": 0, "entities": 0},
        "cache": {"checked": 0, "hits": 0, "hit_rate": None},
        "provider": {"calls": 0, "errors": 0, "fallbacks": 0, "p95_ms": None},
    }
    provider_ms: list[float] = []
    for p in rows:
        trace = _trace(p)
        status = p.status or "ok"
        if status == "denied":
            counts["auth"]["blocked"] += 1
            continue
        counts["auth"]["passed"] += 1
        if status == "rate_limited":
            counts["budget"]["blocked"] += 1
            continue
        counts["budget"]["passed"] += 1
        guard = _stage(trace, "guardrails")
        if guard and guard.get("outcome") == "blocked":
            counts["guardrails"]["blocked"] += 1
            continue
        counts["guardrails"]["passed"] += 1
        if guard and guard.get("outcome") == "redacted":
            counts["guardrails"]["redacted"] += 1
        pii = _stage(trace, "pii")
        if pii is None and not trace and status != "ok":
            continue
        if pii and pii.get("outcome") == "error":
            continue
        counts["pii"]["checked"] += 1
        if p.pii_count:
            counts["pii"]["masked"] += 1
            counts["pii"]["entities"] += p.pii_count
        counts["cache"]["checked"] += 1
        if p.cache_hit:
            counts["cache"]["hits"] += 1
            continue
        prov = _stage(trace, "provider")
        counts["provider"]["calls"] += 1
        if prov and prov.get("outcome") == "error":
            counts["provider"]["errors"] += 1
        elif prov and isinstance(prov.get("ms"), (int, float)):
            provider_ms.append(prov["ms"])
        elif status == "ok" and p.latency_ms is not None:
            provider_ms.append(float(p.latency_ms))
        if p.fallback_from:
            counts["provider"]["fallbacks"] += 1
    if counts["cache"]["checked"]:
        counts["cache"]["hit_rate"] = round(counts["cache"]["hits"] / counts["cache"]["checked"] * 100, 1)
    counts["provider"]["p95_ms"] = _p95(provider_ms)
    return counts


def _usernames(session) -> dict[int, str]:
    return {u.id: u.username for u in session.exec(select(DBUser)).all()}


def _key_labels(session) -> dict[int, str]:
    return {k.id: f"{k.prefix}…{k.last4}" for k in session.exec(select(ApiKey)).all()}


def row_summary(p: Prompt, names: dict, keys: dict) -> dict:
    return {
        "id": p.id,
        "request_id": p.request_id,
        "created_at": p.created_at,
        "username": names.get(p.user_id, "unknown"),
        "api_key": keys.get(p.api_key_id) if p.api_key_id else None,
        "source": p.source,
        "model": p.model,
        "requested_model": p.requested_model,
        "provider": p.provider,
        "fallback_from": p.fallback_from,
        "status": p.status or "ok",
        "error": p.error,
        "input_tokens": p.input_tokens,
        "output_tokens": p.output_tokens,
        "tokens_used": p.tokens_used,
        "cost_usd": p.cost_usd,
        "cache_hit": p.cache_hit,
        "latency_ms": p.latency_ms,
        "pii_count": p.pii_count or 0,
        "pii_entities": p.pii_entities,
        "prompt_preview": (p.prompt_text or "")[:140],
    }


@router.get("/analytics/overview")
def overview(period: str = Query("30d", alias="range"), current_user: User = Depends(get_current_user)):
    if period not in RANGES:
        raise HTTPException(status_code=400, detail="range must be 24h, 7d or 30d")
    now = datetime.now(timezone.utc)
    start = now - RANGES[period]
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    earliest = min(start, month_start)

    session = get_session()
    try:
        rows = session.exec(_scope(select(Prompt), current_user)
                            .where(col(Prompt.created_at) >= earliest.isoformat())
                            .order_by(col(Prompt.created_at))).all()
        names = _usernames(session)
        keys = _key_labels(session)
        recent = session.exec(_scope(select(Prompt), current_user).order_by(col(Prompt.id).desc()).limit(10)).all()
    finally:
        session.close()

    in_range = [p for p in rows if (p.created_at or "") >= start.isoformat()]
    month = [p for p in rows if (p.created_at or "") >= month_start.isoformat()]
    ok = [p for p in in_range if (p.status or "ok") == "ok"]

    hourly = period == "24h"
    buckets = 24 if hourly else RANGES[period].days
    step = timedelta(hours=1) if hourly else timedelta(days=1)
    first = (now.replace(minute=0, second=0, microsecond=0) if hourly
             else now.replace(hour=0, minute=0, second=0, microsecond=0)) - step * (buckets - 1)
    series = [{"t": (first + step * i).isoformat(), "cost_usd": 0.0, "requests": 0} for i in range(buckets)]
    for p in in_range:
        try:
            ts = datetime.fromisoformat(p.created_at)
        except (TypeError, ValueError):
            continue
        idx = int((ts - first) // step)
        if 0 <= idx < buckets:
            series[idx]["requests"] += 1
            series[idx]["cost_usd"] = round(series[idx]["cost_usd"] + (p.cost_usd or 0.0), 8)

    budget = monthly_budget_usd() if current_user.role == "admin" else None
    spent = round(sum(p.cost_usd or 0.0 for p in month), 6)
    latencies = [p.latency_ms for p in ok if p.latency_ms is not None and not p.cache_hit]
    return {
        "range": period,
        "scope": "all" if current_user.role == "admin" else "own",
        "month": {
            "spent_usd": spent,
            "budget_usd": budget,
            "percent": round(spent / budget * 100, 1) if budget else None,
            "requests": len(month),
        },
        "totals": {
            "requests": len(in_range),
            "successful": len(ok),
            "tokens": sum(p.tokens_used or 0 for p in ok),
            "cost_usd": round(sum(p.cost_usd or 0.0 for p in ok), 6),
            "unpriced": sum(1 for p in ok if p.cost_usd is None),
            "p95_latency_ms": _p95([float(v) for v in latencies]),
        },
        "series": series,
        "pipeline": pipeline_counts(in_range),
        "recent": [row_summary(p, names, keys) for p in recent],
    }


def _filtered(current_user: User, q: Optional[str], model: Optional[str], user: Optional[str],
              key_id: Optional[int], status: Optional[str], cache: Optional[str], pii: Optional[str],
              date_from: Optional[str], date_to: Optional[str], session):
    query = _scope(select(Prompt), current_user)
    if model:
        query = query.where(Prompt.model == model)
    if user and current_user.role == "admin":
        target = session.exec(select(DBUser).where(DBUser.username == user)).first()
        query = query.where(Prompt.user_id == (target.id if target else -1))
    if key_id:
        query = query.where(Prompt.api_key_id == key_id)
    if status:
        query = query.where(Prompt.status == status)
    if cache in ("hit", "miss"):
        query = query.where(Prompt.cache_hit == (cache == "hit"))
    if pii == "yes":
        query = query.where(Prompt.pii_count > 0)
    elif pii == "no":
        query = query.where(or_(Prompt.pii_count == 0, col(Prompt.pii_count).is_(None)))
    if date_from:
        query = query.where(col(Prompt.created_at) >= date_from)
    if date_to:
        # a bare date means "through the end of that day"
        query = query.where(col(Prompt.created_at) <= (date_to + "T23:59:59.999999+00:00"
                                                       if len(date_to) == 10 else date_to))
    if q:
        like = f"%{q}%"
        query = query.where(or_(col(Prompt.prompt_text).ilike(like), col(Prompt.llm_response).ilike(like),
                                col(Prompt.request_id).ilike(like), col(Prompt.model).ilike(like)))
    return query


FILTER_PARAMS = dict(
    q=Query(None, max_length=200), model=Query(None), user=Query(None), key_id=Query(None),
    status=Query(None), cache=Query(None), pii=Query(None), date_from=Query(None), date_to=Query(None),
)


@router.get("/analytics/requests")
def list_requests(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    q: Optional[str] = FILTER_PARAMS["q"], model: Optional[str] = FILTER_PARAMS["model"],
    user: Optional[str] = FILTER_PARAMS["user"], key_id: Optional[int] = FILTER_PARAMS["key_id"],
    status: Optional[str] = FILTER_PARAMS["status"], cache: Optional[str] = FILTER_PARAMS["cache"],
    pii: Optional[str] = FILTER_PARAMS["pii"], date_from: Optional[str] = FILTER_PARAMS["date_from"],
    date_to: Optional[str] = FILTER_PARAMS["date_to"],
    current_user: User = Depends(get_current_user),
):
    session = get_session()
    try:
        query = _filtered(current_user, q, model, user, key_id, status, cache, pii, date_from, date_to, session)
        total = session.exec(select(func.count()).select_from(query.subquery())).one()
        rows = session.exec(query.order_by(col(Prompt.id).desc()).offset((page - 1) * page_size)
                            .limit(page_size)).all()
        names = _usernames(session)
        keys = _key_labels(session)
    finally:
        session.close()
    return {"items": [row_summary(p, names, keys) for p in rows], "total": total, "page": page,
            "page_size": page_size}


@router.get("/analytics/requests.csv")
def export_requests(
    q: Optional[str] = FILTER_PARAMS["q"], model: Optional[str] = FILTER_PARAMS["model"],
    user: Optional[str] = FILTER_PARAMS["user"], key_id: Optional[int] = FILTER_PARAMS["key_id"],
    status: Optional[str] = FILTER_PARAMS["status"], cache: Optional[str] = FILTER_PARAMS["cache"],
    pii: Optional[str] = FILTER_PARAMS["pii"], date_from: Optional[str] = FILTER_PARAMS["date_from"],
    date_to: Optional[str] = FILTER_PARAMS["date_to"],
    current_user: User = Depends(get_current_user),
):
    session = get_session()
    try:
        query = _filtered(current_user, q, model, user, key_id, status, cache, pii, date_from, date_to, session)
        rows = session.exec(query.order_by(col(Prompt.id).desc()).limit(10000)).all()
        names = _usernames(session)
        keys = _key_labels(session)
    finally:
        session.close()
    columns = ["created_at", "request_id", "username", "api_key", "model", "requested_model", "provider",
               "fallback_from", "status", "input_tokens", "output_tokens", "cost_usd", "latency_ms",
               "cache_hit", "pii_entities"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for p in rows:
        writer.writerow(row_summary(p, names, keys))
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=requests.csv"})


@router.get("/analytics/requests/{request_id}")
def request_detail(request_id: str, current_user: User = Depends(get_current_user)):
    session = get_session()
    try:
        query = select(Prompt).where(Prompt.request_id == request_id)
        if request_id.isdigit():
            query = select(Prompt).where(or_(Prompt.request_id == request_id, Prompt.id == int(request_id)))
        p = session.exec(_scope(query, current_user)).first()
        if p is None:
            raise HTTPException(status_code=404, detail="request not found")
        names = _usernames(session)
        keys = _key_labels(session)
    finally:
        session.close()
    try:
        messages = json.loads(p.messages_json) if p.messages_json else []
    except json.JSONDecodeError:
        messages = []
    if not messages and p.prompt_text:
        messages = [{"role": "user", "content": p.prompt_text}]
    return {**row_summary(p, names, keys), "messages": messages, "response": p.llm_response,
            "trace": _trace(p)}


@router.get("/analytics/filters")
def filter_options(current_user: User = Depends(get_current_user)):
    session = get_session()
    try:
        base = _scope(select(Prompt), current_user).subquery()
        models = sorted(m for m in session.exec(select(base.c.model).distinct()).all() if m)
        users = sorted(_usernames(session).values()) if current_user.role == "admin" else []
        key_query = select(ApiKey) if current_user.role == "admin" else select(ApiKey).where(
            ApiKey.user_id == current_user.id)
        keys = [{"id": k.id, "label": f"{k.name} ({k.prefix}…{k.last4})"} for k in session.exec(key_query).all()]
    finally:
        session.close()
    return {"models": models, "users": users, "keys": keys,
            "statuses": ["ok", "error", "blocked", "rate_limited", "denied", "cancelled"]}
