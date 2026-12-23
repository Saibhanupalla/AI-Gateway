"""
The request pipeline shared by `/prompt` and `/v1/chat/completions`.

    auth/policy → budget (rate limits) → pre guardrails → PII masking → cache → provider
    → post guardrails → cost → storage → PII restoration (caller only)

Every request is stored as one `Prompt` row with a status (ok, error, blocked, rate_limited,
denied) and a per-stage trace. Stored prompt and response text is always the masked version;
original values exist only in memory for the duration of the request.
"""
import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import AsyncIterator, Optional

import policy
from audit import log_audit
from auth import User
from cache import cache_key, get_cached_response, store_cached_response
from config import GatewayConfig, load_config, settings
from cost import compute_cost, count_tokens
from database import Prompt, get_session
from guardrails import has_rules, run_guardrails
from PII import PIIMasker, StreamRestorer
from providers import LLMMessage
from rate_limiter import RateLimitExceeded, finalize, reserve
from router import AllProvidersFailed, ModelNotFound, route_request, route_stream

logger = logging.getLogger("ai_gateway.pipeline")

# Stage names, in pipeline order (the dashboard's pipeline strip uses the same keys).
STAGES = ["auth", "budget", "guardrails", "pii", "cache", "provider", "output"]


@dataclass
class Caller:
    user: User
    api_key_id: Optional[int] = None
    allowed_models: Optional[list[str]] = None

    @property
    def scope(self) -> str:
        if self.user.visitor_id:
            return f"visitor:{self.user.visitor_id}"
        return f"key:{self.api_key_id}" if self.api_key_id else f"user:{self.user.id}"


@dataclass
class ChatRequest:
    messages: list[LLMMessage]
    model: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    source: str = "prompt"


class GatewayError(Exception):
    def __init__(self, status_code: int, code: str, message: str, request_id: Optional[str] = None,
                 headers: Optional[dict] = None, extra: Optional[dict] = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.request_id = request_id
        self.headers = headers or {}
        self.extra = extra or {}


@dataclass
class Result:
    request_id: str
    content: str            # returned to the caller (PII restored if enabled)
    masked_content: str     # what was stored
    masked_prompt: str
    model: str
    requested_model: str
    provider: str
    fallback_from: Optional[str]
    cache_hit: bool
    input_tokens: int
    output_tokens: int
    cost_usd: Optional[float]
    latency_ms: int
    pii_entities: dict
    trace: list
    warnings: list = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def headers(self) -> dict:
        return {
            "X-Gateway-Request-Id": self.request_id,
            "X-Gateway-Cache": "hit" if self.cache_hit else "miss",
            "X-Gateway-Masked": str(sum(self.pii_entities.values())),
            "X-Gateway-Cost-USD": "" if self.cost_usd is None else f"{self.cost_usd:.8f}",
        }


class Context:
    """State for one request as it moves through the pipeline."""

    def __init__(self, caller: Caller, req: ChatRequest, config: GatewayConfig):
        self.request_id = "req_" + uuid.uuid4().hex[:20]
        self.caller = caller
        self.req = req
        self.config = config
        self.started = time.perf_counter()
        self.model = req.model or config.routing.default_model
        self.trace: list[dict] = []
        self.usage_ids: list[int] = []
        self.masker: Optional[PIIMasker] = None
        self.masked_messages: list[LLMMessage] = []
        self.cache_key: Optional[str] = None
        self.cached: Optional[dict] = None
        self.warnings: list[str] = []

    # trace helpers
    def step(self, stage: str, outcome: str, started: float, **detail):
        entry = {"stage": stage, "outcome": outcome, "ms": round((time.perf_counter() - started) * 1000, 1)}
        if detail:
            entry["detail"] = detail
        self.trace.append(entry)

    @property
    def latency_ms(self) -> int:
        return round((time.perf_counter() - self.started) * 1000)

    @property
    def masked_prompt(self) -> str:
        users = [m.content for m in self.masked_messages if m.role == "user"]
        return users[-1] if users else ""

    @property
    def pii_counts(self) -> dict:
        return dict(self.masker.entity_counts) if self.masker else {}

    def restore(self, text: str) -> str:
        if self.masker and self.config.pii.restore_pii:
            return self.masker.restore(text)
        return text

    # storage
    def store(self, status: str, *, response: Optional[str] = None, error: Optional[str] = None,
              provider: Optional[str] = None, model: Optional[str] = None,
              fallback_from: Optional[str] = None, input_tokens: Optional[int] = None,
              output_tokens: Optional[int] = None, cost: Optional[float] = None,
              cache_hit: bool = False, prompt_text: Optional[str] = None):
        masked_msgs = [{"role": m.role, "content": m.content} for m in self.masked_messages]
        tokens = None if input_tokens is None and output_tokens is None else (input_tokens or 0) + (output_tokens or 0)
        row = Prompt(
            request_id=self.request_id,
            user_id=self.caller.user.id,
            api_key_id=self.caller.api_key_id,
            source=self.req.source,
            prompt_text=prompt_text if prompt_text is not None else self.masked_prompt,
            messages_json=json.dumps(masked_msgs) if masked_msgs else None,
            created_at=datetime.now(timezone.utc).isoformat(),
            llm_response=response,
            requested_model=self.req.model or self.model,
            model=model or self.model,
            provider=provider,
            fallback_from=fallback_from,
            status=status,
            error=error,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            tokens_used=tokens,
            cost_usd=cost,
            cache_hit=cache_hit,
            latency_ms=self.latency_ms,
            pii_entities=self.masker.summary() if self.masker else None,
            pii_count=self.masker.count if self.masker else 0,
            trace_json=json.dumps(self.trace),
        )
        session = get_session()
        try:
            if settings.demo_mode:
                from sqlalchemy import delete
                row.demo_session = self.caller.user.visitor_id
            session.add(row)
            if settings.demo_mode:
                session.flush()
                # Bound even repeated 429s, which do not consume reservations.
                session.execute(delete(Prompt).where(Prompt.id <= row.id - 1000))
            session.commit()
        finally:
            session.close()
        if settings.demo_mode:
            return
        log_audit(
            action="create_prompt" if status == "ok" else f"prompt_{status}",
            username=self.caller.user.username,
            user_id=self.caller.user.id,
            details=(f"request={self.request_id} model={model or self.model} provider={provider} "
                     f"status={status} pii={self.masker.summary() if self.masker else ''}"
                     + (f" key={self.caller.api_key_id}" if self.caller.api_key_id else "")
                     + (f" fallback_from={fallback_from}" if fallback_from else "")),
            masked_prompt=row.prompt_text or None,
            tokens_used=tokens,
            cost_usd=cost,
        )

    def fail(self, status_code: int, code: str, message: str, *, status: str = "error",
             headers: Optional[dict] = None, extra: Optional[dict] = None, **store_kwargs) -> GatewayError:
        self.store(status, error=message, **store_kwargs)
        finalize(self.usage_ids, 0)
        return GatewayError(status_code, code, message, request_id=self.request_id,
                            headers={"X-Gateway-Request-Id": self.request_id, **(headers or {})}, extra=extra)


def _mask_messages(masker: PIIMasker, messages: list[LLMMessage]) -> list[LLMMessage]:
    return [LLMMessage(role=m.role, content=masker.mask(m.content)) for m in messages]


async def _mask_for_storage(ctx: Context, messages: list[LLMMessage]) -> None:
    """Best-effort masking so a blocked request can be stored without raw text."""
    try:
        ctx.masker = PIIMasker(ctx.config.pii.entities, ctx.config.pii.score_threshold)
        ctx.masked_messages = await asyncio.to_thread(_mask_messages, ctx.masker, messages)
    except Exception:
        ctx.masker = None
        ctx.masked_messages = []


async def prepare(caller: Caller, req: ChatRequest, config: Optional[GatewayConfig] = None) -> Context:
    """Run every stage before the provider call. Raises GatewayError when a stage stops the request."""
    ctx = Context(caller, req, load_config() if settings.demo_mode else config or load_config())
    user = caller.user
    department = user.department
    session_limit, extra_rules = None, ()
    if settings.demo_mode:
        from demo import session_rules
        session_limit, extra_rules = session_rules(user)
        if not user.visitor_id:
            raise GatewayError(401, "invalid_session", "A demo session is required")
        req.max_tokens = min(req.max_tokens or 512, 512)
        if len(req.messages) > 32 or sum(len(m.content) for m in req.messages) > 4000:
            raise GatewayError(413, "input_too_large", "Demo maximum: 32 messages and 4000 characters")
        if count_tokens("\n".join(m.content for m in req.messages), "demo/echo") > 500:
            raise GatewayError(413, "input_too_large", "Demo maximum: 500 input tokens")

    # 1. Auth / policy
    t = time.perf_counter()
    if not policy.is_allowed(user, resource="prompt", action="create"):
        ctx.step("auth", "blocked", t, reason="policy")
        raise ctx.fail(403, "policy_denied", "Action blocked by policy", status="denied", prompt_text="")
    if not req.messages or not any(m.role == "user" and m.content.strip() for m in req.messages):
        raise GatewayError(400, "invalid_request", "At least one non-empty user message is required")
    if ctx.config.provider_for_model(ctx.model) is None:
        raise GatewayError(404, "model_not_found", f"Model '{ctx.model}' is not configured on this gateway")
    if caller.allowed_models and ctx.model not in caller.allowed_models:
        ctx.step("auth", "blocked", t, reason="model not allowed for key")
        raise ctx.fail(403, "model_not_allowed", f"This API key may not use model '{ctx.model}'",
                       status="denied", prompt_text="")
    ctx.step("auth", "passed", t, via="api_key" if caller.api_key_id else "session")

    # 2. Budget
    t = time.perf_counter()
    try:
        ctx.usage_ids = reserve(user.quota_id or user.visitor_id or user.username, department, caller.api_key_id,
                                demo_session=user.visitor_id, session_limit=session_limit)
    except RateLimitExceeded as e:
        ctx.step("budget", "blocked", t, reason=str(e))
        raise ctx.fail(429, "rate_limited", str(e), status="rate_limited", prompt_text="",
                       headers={"Retry-After": str(e.retry_after_seconds)})
    ctx.step("budget", "passed", t, limits=len(ctx.usage_ids))

    # 3. Pre-request guardrails (on caller-authored messages)
    t = time.perf_counter()
    checked_messages = []
    blocked, redacted, warned, checked = [], [], [], 0
    for m in req.messages:
        if m.role in ("user", "system"):
            outcome = run_guardrails(m.content, "pre", model=ctx.model, department=department, extra_rules=extra_rules)
            checked = max(checked, outcome.checked)
            blocked += outcome.blocked
            redacted += outcome.redacted
            warned += outcome.warned
            checked_messages.append(LLMMessage(m.role, outcome.text))
            if outcome.is_blocked:
                break
        else:
            checked_messages.append(m)
    if blocked:
        ctx.step("guardrails", "blocked", t, blocked=blocked, warned=warned)
        await _mask_for_storage(ctx, req.messages)
        raise ctx.fail(422, "guardrail_blocked", "Blocked by guardrail: " + "; ".join(blocked),
                       status="blocked", extra={"guardrail_violations": blocked})
    ctx.warnings += warned
    ctx.step("guardrails", "redacted" if redacted else "passed", t, checked=checked,
             redacted=redacted, warned=warned)

    # 4. PII masking — fail closed: never forward, cache or store an unmasked prompt
    t = time.perf_counter()
    try:
        ctx.masker = PIIMasker(ctx.config.pii.entities, ctx.config.pii.score_threshold)
        ctx.masked_messages = await asyncio.to_thread(_mask_messages, ctx.masker, checked_messages)
    except Exception as e:
        logger.error(f"PII masking failed; request rejected ({type(e).__name__})")
        ctx.masker = None
        ctx.masked_messages = []
        ctx.step("pii", "error", t, error=type(e).__name__)
        raise ctx.fail(503, "pii_unavailable",
                       "PII masking is unavailable; the prompt was not sent to any provider. Please retry later.",
                       prompt_text="")
    ctx.step("pii", "masked" if ctx.masker.count else "passed", t, entities=ctx.pii_counts)

    # 5. Cache
    t = time.perf_counter()
    if ctx.config.cache.enabled:
        ctx.cache_key = cache_key(
            caller.scope, ctx.model,
            [{"role": m.role, "content": m.content} for m in ctx.masked_messages],
            {"temperature": req.temperature, "max_tokens": req.max_tokens},
        )
        ctx.cached = get_cached_response(ctx.cache_key, ctx.config.cache.ttl_seconds)
        ctx.step("cache", "hit" if ctx.cached else "miss", t)
    else:
        ctx.step("cache", "skipped", t)
    return ctx


def _usage(ctx: Context, input_tokens: Optional[int], output_tokens: Optional[int], output: str,
           model: str) -> tuple[int, int, bool]:
    """Provider-reported tokens when available, else an estimate."""
    estimated = input_tokens is None or output_tokens is None
    if input_tokens is None:
        input_tokens = count_tokens("\n".join(m.content for m in ctx.masked_messages), model)
    if output_tokens is None:
        output_tokens = count_tokens(output, model)
    return input_tokens, output_tokens, estimated


def _post_guardrails(ctx: Context, text: str, model: str, provider: str, **store_kwargs) -> str:
    t = time.perf_counter()
    outcome = run_guardrails(text, "post", model=model, department=ctx.caller.user.department)
    if outcome.is_blocked:
        ctx.step("output", "blocked", t, blocked=outcome.blocked)
        raise ctx.fail(422, "response_blocked", "Response withheld by guardrail: " + "; ".join(outcome.blocked),
                       status="blocked", provider=provider, model=model,
                       extra={"guardrail_violations": outcome.blocked}, **store_kwargs)
    ctx.warnings += outcome.warned
    ctx.step("output", "redacted" if outcome.redacted else "passed", t, checked=outcome.checked,
             redacted=outcome.redacted, warned=outcome.warned)
    return outcome.text


def _finish(ctx: Context, *, masked_output: str, model: str, provider: str, fallback_from: Optional[str],
            input_tokens: int, output_tokens: int, cache_hit: bool) -> Result:
    cost = 0.0 if cache_hit else compute_cost(model, input_tokens, output_tokens, ctx.config.pricing)
    ctx.store("ok", response=masked_output, provider=provider, model=model, fallback_from=fallback_from,
              input_tokens=input_tokens, output_tokens=output_tokens, cost=cost, cache_hit=cache_hit)
    if ctx.cache_key and not cache_hit and not fallback_from:
        store_cached_response(ctx.cache_key, model, masked_output, input_tokens + output_tokens, provider)
    finalize(ctx.usage_ids, input_tokens + output_tokens)
    return Result(
        request_id=ctx.request_id, content=ctx.restore(masked_output), masked_content=masked_output,
        masked_prompt=ctx.masked_prompt, model=model, requested_model=ctx.model, provider=provider,
        fallback_from=fallback_from, cache_hit=cache_hit, input_tokens=input_tokens,
        output_tokens=output_tokens, cost_usd=cost, latency_ms=ctx.latency_ms,
        pii_entities=ctx.pii_counts, trace=ctx.trace, warnings=ctx.warnings,
    )


async def complete(ctx: Context) -> Result:
    """Run the provider and output stages for a non-streamed request."""
    if ctx.cached:
        t = time.perf_counter()
        ctx.step("provider", "skipped", t, reason="cache hit")
        cached_text = _post_guardrails(ctx, ctx.cached["llm_response"], ctx.cached["model"], "cache")
        tokens = ctx.cached["tokens_used"]
        return _finish(ctx, masked_output=cached_text, model=ctx.cached["model"], provider="cache",
                       fallback_from=None, input_tokens=0, output_tokens=tokens, cache_hit=True)

    t = time.perf_counter()
    try:
        routed = await route_request(ctx.model, ctx.masked_messages, ctx.config,
                                     visitor=ctx.caller.user.quota_id or ctx.caller.user.visitor_id,
                                     temperature=ctx.req.temperature, max_tokens=ctx.req.max_tokens)
    except ModelNotFound as e:
        raise ctx.fail(404, "model_not_found", str(e))
    except AllProvidersFailed as e:
        ctx.step("provider", "error", t, attempts=e.attempts)
        raise ctx.fail(502, "provider_error", str(e), extra={"attempts": e.attempts})
    response = routed.response
    ctx.step("provider", "fallback" if routed.fallback_from else "passed", t,
             provider=routed.provider_name, model=response.model, attempts=routed.attempts)

    input_tokens, output_tokens, _ = _usage(ctx, response.input_tokens, response.output_tokens,
                                            response.content, response.model)
    text = _post_guardrails(ctx, response.content, response.model, routed.provider_name,
                            fallback_from=routed.fallback_from, input_tokens=input_tokens,
                            output_tokens=output_tokens,
                            cost=compute_cost(response.model, input_tokens, output_tokens, ctx.config.pricing))
    return _finish(ctx, masked_output=text, model=response.model, provider=routed.provider_name,
                   fallback_from=routed.fallback_from, input_tokens=input_tokens,
                   output_tokens=output_tokens, cache_hit=False)


@dataclass
class Stream:
    """A started stream. Iterate `deltas()` for restored text; `result` is set when it ends."""
    ctx: Context
    model: str
    provider: str
    fallback_from: Optional[str]
    _source: AsyncIterator  # yields (masked_delta, input_tokens, output_tokens)
    buffered: bool = False
    result: Optional[Result] = None
    error: Optional[str] = None

    async def deltas(self) -> AsyncIterator[str]:
        ctx = self.ctx
        restorer = StreamRestorer(ctx.masker if ctx.config.pii.restore_pii else None)
        parts: list[str] = []
        input_tokens = output_tokens = None
        t = time.perf_counter()
        try:
            async for delta, itok, otok in self._source:
                if itok is not None:
                    input_tokens, output_tokens = itok, otok
                if delta:
                    parts.append(delta)
                    if not self.buffered:
                        out = restorer.feed(delta)
                        if out:
                            yield out
        except (GeneratorExit, asyncio.CancelledError):
            # The client went away mid-stream: record what was generated so usage and limits stay accurate.
            self._store_cancelled("".join(parts), input_tokens, output_tokens, t)
            raise
        except Exception as e:
            self.error = f"Stream interrupted: {type(e).__name__}"
            ctx.step("provider", "error", t, error=self.error)
            ctx.store("error", response="".join(parts) or None, error=self.error, provider=self.provider,
                      model=self.model, fallback_from=self.fallback_from)
            finalize(ctx.usage_ids, 0)
            return

        masked = "".join(parts)
        cache_hit = self.provider == "cache"
        if cache_hit:
            input_tokens, output_tokens = 0, ctx.cached["tokens_used"]
        else:
            input_tokens, output_tokens, _ = _usage(ctx, input_tokens, output_tokens, masked, self.model)
        if self.buffered:
            try:
                masked = _post_guardrails(ctx, masked, self.model, self.provider,
                                          fallback_from=self.fallback_from, input_tokens=input_tokens,
                                          output_tokens=output_tokens)
            except GatewayError as e:
                self.error = e.message
                return
            out = restorer.feed(masked)
        else:
            ctx.step("output", "passed", time.perf_counter(), checked=0)
            out = ""
        out += restorer.flush()
        # Stored before the last yield so a disconnect here can't lose the finished request.
        self.result = _finish(ctx, masked_output=masked, model=self.model, provider=self.provider,
                              fallback_from=self.fallback_from, input_tokens=input_tokens,
                              output_tokens=output_tokens, cache_hit=cache_hit)
        if out:
            yield out

    def _store_cancelled(self, masked: str, input_tokens: Optional[int], output_tokens: Optional[int],
                         started: float):
        ctx = self.ctx
        if self.provider == "cache":
            input_tokens, output_tokens = 0, count_tokens(masked, self.model)
        else:
            input_tokens, output_tokens, _ = _usage(ctx, input_tokens, output_tokens, masked, self.model)
        cost = 0.0 if self.provider == "cache" else compute_cost(self.model, input_tokens, output_tokens,
                                                                 ctx.config.pricing)
        self.error = "Client disconnected before the stream finished"
        ctx.step("output", "cancelled", started, chars=len(masked))
        ctx.store("cancelled", response=masked or None, error=self.error, provider=self.provider, model=self.model,
                  fallback_from=self.fallback_from, input_tokens=input_tokens, output_tokens=output_tokens,
                  cost=cost, cache_hit=self.provider == "cache")
        finalize(ctx.usage_ids, input_tokens + output_tokens)


async def start_stream(ctx: Context) -> Stream:
    """Pick a provider and receive the first chunk, so routing failures can still return 502.

    With post-response guardrails active the whole response is buffered and checked before
    anything is sent, because streamed text cannot be withdrawn.
    """
    buffered = has_rules("post", model=ctx.model, department=ctx.caller.user.department)

    if ctx.cached:
        ctx.step("provider", "skipped", time.perf_counter(), reason="cache hit")
        text = ctx.cached["llm_response"]

        async def from_cache():
            for i in range(0, len(text), 24):
                yield text[i:i + 24], None, None

        return Stream(ctx, ctx.cached["model"], "cache", None, from_cache(), buffered=buffered)

    t = time.perf_counter()
    try:
        route = await route_stream(ctx.model, ctx.masked_messages, ctx.config,
                                   visitor=ctx.caller.user.quota_id or ctx.caller.user.visitor_id,
                                   temperature=ctx.req.temperature, max_tokens=ctx.req.max_tokens)
    except ModelNotFound as e:
        raise ctx.fail(404, "model_not_found", str(e))
    except AllProvidersFailed as e:
        ctx.step("provider", "error", t, attempts=e.attempts)
        raise ctx.fail(502, "provider_error", str(e), extra={"attempts": e.attempts})
    ctx.step("provider", "fallback" if route.fallback_from else "passed", t,
             provider=route.provider_name, model=route.model, attempts=route.attempts, streamed=True)

    async def source():
        async for chunk in route.chunks:
            yield chunk.delta, chunk.input_tokens, chunk.output_tokens

    return Stream(ctx, route.model, route.provider_name, route.fallback_from, source(), buffered=buffered)
