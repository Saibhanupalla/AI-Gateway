"""
OpenAI-compatible API (`/v1/chat/completions`, `/v1/models`) and gateway API key management.

Point the official `openai` SDK at `<gateway>/v1` with a `gk_live_…` key (or a dashboard JWT)
and existing code works unchanged, streamed or not. Every request runs the full pipeline.
"""
import json
import time
from datetime import datetime, timezone
from typing import Any, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

import api_keys
from audit import log_audit
from auth import User, get_current_user, get_user, user_from_jwt
from config import load_config, settings
from pipeline import Caller, ChatRequest, GatewayError, complete, prepare, start_stream
from providers import LLMMessage
from router import provider_available

router = APIRouter()
_bearer = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def caller_for_token(token: str, request: Optional[Request] = None) -> Caller:
    if token.startswith(api_keys.KEY_PREFIX):
        key = api_keys.lookup(token)
        if key is None:
            raise _unauthorized("Invalid, revoked or expired API key")
        from database import User as DBUser
        from database import get_session
        session = get_session()
        try:
            owner = session.get(DBUser, key.user_id)
        finally:
            session.close()
        user = get_user(owner.username) if owner else None
        if user is None or user.disabled:
            raise _unauthorized("The owner of this API key is disabled")
        return Caller(user=User(**user.model_dump(exclude={"hashed_password"})), api_key_id=key.id,
                      allowed_models=api_keys.allowed_models(key))
    user = user_from_jwt(token)
    visitor = request.headers.get("X-Demo-Visitor") if (request is not None and settings.demo_mode) else None
    return Caller(user=user, visitor_id=visitor)


async def get_caller(request: Request,
                     creds: Optional[HTTPAuthorizationCredentials] = Depends(_bearer)) -> Caller:
    """Authenticate with a gateway API key (`gk_live_…`) or a dashboard session token."""
    if creds is None or not creds.credentials:
        raise _unauthorized("Missing bearer token: pass a gk_live_ API key")
    return caller_for_token(creds.credentials, request)


# ─── /v1/chat/completions ────────────────────────────────────────────────────

class ContentPart(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str
    text: Optional[str] = None


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="allow")
    role: Literal["system", "developer", "user", "assistant"]
    content: Union[str, list[ContentPart], None] = None


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    model: Optional[str] = None
    messages: list[ChatMessage] = Field(min_length=1)
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    max_tokens: Optional[int] = Field(default=None, ge=1)
    max_completion_tokens: Optional[int] = Field(default=None, ge=1)
    stream: bool = False
    stream_options: Optional[dict[str, Any]] = None
    n: Optional[int] = None


def _to_messages(req: ChatCompletionRequest) -> list[LLMMessage]:
    out = []
    for m in req.messages:
        if isinstance(m.content, list):
            if any(p.type != "text" for p in m.content):
                raise GatewayError(400, "unsupported_content", "Only text content parts are supported")
            text = "".join(p.text or "" for p in m.content)
        else:
            text = m.content or ""
        out.append(LLMMessage(role="system" if m.role == "developer" else m.role, content=text))
    return out


def _gateway_meta(result) -> dict:
    return {
        "request_id": result.request_id,
        "masked_prompt": result.masked_prompt,
        "provider": result.provider,
        "requested_model": result.requested_model,
        "fallback_from": result.fallback_from,
        "cache_hit": result.cache_hit,
        "pii_entities": result.pii_entities,
        "cost_usd": result.cost_usd,
        "latency_ms": result.latency_ms,
        "warnings": result.warnings,
        "trace": result.trace,
    }


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data, separators=(',', ':'))}\n\n"


@router.post("/v1/chat/completions")
async def chat_completions(req: ChatCompletionRequest, caller: Caller = Depends(get_caller)):
    if req.n not in (None, 1):
        raise GatewayError(400, "unsupported_parameter", "Only n=1 is supported")
    chat = ChatRequest(messages=_to_messages(req), model=req.model, temperature=req.temperature,
                       max_tokens=req.max_completion_tokens or req.max_tokens,
                       source="playground" if caller.api_key_id is None else "v1")
    ctx = await prepare(caller, chat)
    created = int(time.time())
    completion_id = "chatcmpl-" + ctx.request_id.removeprefix("req_")

    if not req.stream:
        result = await complete(ctx)
        return JSONResponse(
            content={
                "id": completion_id,
                "object": "chat.completion",
                "created": created,
                "model": result.model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": result.content},
                             "finish_reason": "stop", "logprobs": None}],
                "usage": {"prompt_tokens": result.input_tokens, "completion_tokens": result.output_tokens,
                          "total_tokens": result.total_tokens},
                "gateway": _gateway_meta(result),
            },
            headers=result.headers(),
        )

    stream = await start_stream(ctx)
    include_usage = bool((req.stream_options or {}).get("include_usage"))

    def chunk(delta: dict, finish: Optional[str] = None, **extra) -> dict:
        return {"id": completion_id, "object": "chat.completion.chunk", "created": created,
                "model": stream.model, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **extra}

    async def events():
        yield _sse(chunk({"role": "assistant", "content": ""}))
        async for text in stream.deltas():
            yield _sse(chunk({"content": text}))
        if stream.result is None:
            message = stream.error or "The stream ended unexpectedly"
            yield _sse({"error": {"message": message, "type": "stream_error", "code": "stream_error",
                                  "request_id": ctx.request_id}})
        else:
            r = stream.result
            yield _sse(chunk({}, "stop", gateway=_gateway_meta(r)))
            if include_usage:
                yield _sse({"id": completion_id, "object": "chat.completion.chunk", "created": created,
                            "model": r.model, "choices": [],
                            "usage": {"prompt_tokens": r.input_tokens, "completion_tokens": r.output_tokens,
                                      "total_tokens": r.total_tokens}})
        yield "data: [DONE]\n\n"

    headers = {
        "X-Gateway-Request-Id": ctx.request_id,
        "X-Gateway-Cache": "hit" if ctx.cached else "miss",
        "X-Gateway-Masked": str(ctx.masker.count if ctx.masker else 0),
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    }
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


# ─── /v1/models ──────────────────────────────────────────────────────────────

@router.get("/v1/models")
def list_models(caller: Caller = Depends(get_caller)):
    config = load_config()
    data = []
    for model, pconf in config.all_models():
        if caller.allowed_models and model not in caller.allowed_models:
            continue
        price = config.pricing.get(model)
        data.append({
            "id": model,
            "object": "model",
            "created": 0,
            "owned_by": pconf.name,
            "available": provider_available(pconf),
            "default": model == config.routing.default_model,
            "pricing": None if price is None else {"input_per_1m": price.input_per_1m,
                                                   "output_per_1m": price.output_per_1m},
        })
    return {"object": "list", "data": data}


# ─── Gateway API key management ──────────────────────────────────────────────

class RateLimitSpec(BaseModel):
    window: Literal["minute", "hour", "day"] = "minute"
    max_requests: Optional[int] = Field(default=None, ge=1)
    max_tokens: Optional[int] = Field(default=None, ge=1)


class CreateKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    allowed_models: Optional[list[str]] = None
    expires_at: Optional[datetime] = None
    rate_limit: Optional[RateLimitSpec] = None


@router.get("/keys")
def list_my_keys(all: bool = False, current_user: User = Depends(get_current_user)):
    """Your keys; admins can pass `all=true` to see every key."""
    if all and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Not enough permissions")
    return api_keys.list_keys(None if all else current_user.id)


@router.post("/keys")
def create_api_key(req: CreateKeyRequest, current_user: User = Depends(get_current_user)):
    if req.allowed_models:
        known = {m for m, _ in load_config().all_models()}
        unknown = [m for m in req.allowed_models if m not in known]
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unknown model(s): {', '.join(unknown)}")
    expires = None
    if req.expires_at:
        exp = req.expires_at if req.expires_at.tzinfo else req.expires_at.replace(tzinfo=timezone.utc)
        if exp <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="expires_at must be in the future")
        expires = exp.astimezone(timezone.utc).isoformat()
    key, raw = api_keys.create_key(current_user.id, req.name, req.allowed_models, expires,
                                   req.rate_limit.model_dump() if req.rate_limit else None)
    log_audit(action="create_api_key", username=current_user.username, user_id=current_user.id,
              details=f"key={key.id} name={key.name} prefix={key.prefix}")
    rule = None
    if key.rate_limit_id:
        from database import RateLimit, get_session
        session = get_session()
        try:
            rule = session.get(RateLimit, key.rate_limit_id)
        finally:
            session.close()
    return {**api_keys.key_dict(key, rule=rule, owner=current_user.username), "key": raw,
            "note": "Store this key now: it is shown only once."}


@router.delete("/keys/{key_id}")
def revoke_api_key(key_id: int, current_user: User = Depends(get_current_user)):
    from database import ApiKey, get_session
    session = get_session()
    try:
        key = session.get(ApiKey, key_id)
    finally:
        session.close()
    if key is None or (key.user_id != current_user.id and current_user.role != "admin"):
        raise HTTPException(status_code=404, detail="key not found")
    api_keys.revoke(key_id)
    log_audit(action="revoke_api_key", username=current_user.username, user_id=current_user.id,
              details=f"key={key_id}")
    return {"revoked": key_id}
