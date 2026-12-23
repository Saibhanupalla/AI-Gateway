"""
AI Gateway — FastAPI application.

Self-hostable LLM gateway: one endpoint in front of OpenAI, Anthropic, Google and
OpenAI-compatible servers that masks personal data, enforces budgets and guardrails, caches,
falls back between providers and records where every token and dollar went.
"""
import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlmodel import select

from analytics import _scope
from analytics import router as analytics_router
from audit import log_audit
from auth import (
    User,
    admin_exists,
    authenticate_user,
    check_admin_role,
    create_access_token,
    create_user_in_db,
    ensure_role,
    get_current_user,
    login_throttle,
)
from config import load_config, settings
from database import (
    AuditLog,
    Guardrail,
    PolicyRule,
    Prompt,
    PromptTemplate,
    RateLimit,
    Role,
    get_session,
    init_db,
)
from database import User as DBUser
from guardrails import BUILTIN_CHECKS, test_rule, validate_rule
from openai_api import get_caller
from openai_api import router as openai_router
from pipeline import Caller, ChatRequest, GatewayError, complete, prepare
from providers import LLMMessage
from rate_limiter import get_limit_status
from router import provider_available

logging.basicConfig(
    level=logging.INFO,
    format='{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
)
logger = logging.getLogger("ai_gateway")

VERSION = "2.0.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Warm the Presidio analyzer (spaCy model load) so the first request doesn't pay for it."""
    try:
        from PII import get_engine
        get_engine()
        logger.info("PII engine loaded")
    except Exception as e:
        logger.error(f"PII engine warm-up failed; prompts will return 503 until it loads ({type(e).__name__})")
    yield


app = FastAPI(
    title="AI Gateway",
    description="Self-hostable LLM gateway with PII masking, budgets, guardrails, caching and fallback.",
    version=VERSION,
    lifespan=lifespan,
)

if settings.demo_mode:
    from demo import DemoGate, login
    from demo import setup as demo_setup
    app.post("/demo/setup")(demo_setup)
    app.add_middleware(DemoGate)
    app.post("/demo/login")(login)

# Bearer tokens only (no cookies), so credentials are never needed cross-origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Gateway-Request-Id", "X-Gateway-Cache", "X-Gateway-Masked", "X-Gateway-Cost-USD",
                    "Retry-After"],
)

app.include_router(openai_router)
app.include_router(analytics_router)

init_db()
if settings.demo_mode:
    from demo import seed_demo
    seed_demo()
else:
    for _name, _password in (("admin", "admin123"), ("user", "user123")):
        if authenticate_user(_name, _password):
            logger.warning(f"Account '{_name}' still uses the v1 default password; change it or disable the account")


# ─── Errors ──────────────────────────────────────────────────────────────────

def error_body(status_code: int, code: str, message: str, request_id: Optional[str] = None, **extra) -> dict:
    """`detail` for existing clients, `error` in the OpenAI shape so SDKs surface the message."""
    body = {"detail": message,
            "error": {"message": message, "type": code, "code": code, "request_id": request_id}}
    body.update(extra)
    return body


@app.exception_handler(GatewayError)
async def gateway_error_handler(request: Request, exc: GatewayError):
    return JSONResponse(
        status_code=exc.status_code,
        content=error_body(exc.status_code, exc.code, exc.message, exc.request_id, **exc.extra),
        headers=exc.headers,
    )


@app.middleware("http")
async def request_logger(request: Request, call_next):
    start = time.time()
    response = await call_next(request)
    elapsed = round((time.time() - start) * 1000, 2)
    logger.info(f"{request.method} {request.url.path} -> {response.status_code} ({elapsed}ms)")
    return response


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ─── Request models ──────────────────────────────────────────────────────────

class PromptRequest(BaseModel):
    prompt: str
    model: Optional[str] = None
    system: Optional[str] = None
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=32000)
    template_id: Optional[int] = None
    template_vars: Optional[dict] = None


class Token(BaseModel):
    access_token: str
    token_type: str


class SetupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    full_name: Optional[str] = None
    email: Optional[str] = None


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    full_name: Optional[str] = None
    email: Optional[str] = None
    role: str = "user"
    department: Optional[str] = None


class UpdateUserRequest(BaseModel):
    full_name: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None
    department: Optional[str] = None
    disabled: Optional[bool] = None


class PolicyRequest(BaseModel):
    effect: str
    resource: Optional[str] = None
    action: Optional[str] = None
    target_role: Optional[str] = None
    target_department: Optional[str] = None
    is_active: Optional[bool] = True


class RateLimitRequest(BaseModel):
    scope: str
    target: Optional[str] = None
    window: str = "hour"
    max_tokens: Optional[int] = Field(default=None, ge=1)
    max_requests: Optional[int] = Field(default=None, ge=1)
    is_active: Optional[bool] = True


class GuardrailRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    stage: str
    check_type: str
    config_json: Optional[str] = None
    action: str = "block"
    target_model: Optional[str] = None
    target_department: Optional[str] = None
    is_active: Optional[bool] = True


class GuardrailTestRequest(BaseModel):
    check_type: str
    config_json: Optional[str] = None
    action: str = "block"
    stage: str = "pre"
    text: str


class TemplateRequest(BaseModel):
    name: str
    template_text: str
    model_hint: Optional[str] = None
    description: Optional[str] = None


class ProviderKeyRequest(BaseModel):
    provider: str
    key_name: str
    api_key: str = Field(min_length=8)


# ─── Health, info and first-run setup ────────────────────────────────────────

@app.get("/")
def root():
    return {"message": f"AI Gateway v{VERSION}", "status": "running"}


@app.get("/health")
def health():
    return {"status": "healthy", "timestamp": _now(), "demo_mode": settings.demo_mode}


@app.get("/ready")
def readiness():
    try:
        session = get_session()
        session.exec(select(Role)).first()
        session.close()
        return {"status": "ready"}
    except Exception:
        return JSONResponse(status_code=503, content={"status": "not ready"})


@app.get("/setup/status")
def setup_status():
    return {"needs_setup": not settings.demo_mode and not admin_exists(), "demo_mode": settings.demo_mode}


_setup_lock = threading.Lock()


@app.post("/setup")
def run_setup(req: SetupRequest):
    """Create the first admin. Only works while no active admin exists."""
    with _setup_lock:
        if settings.demo_mode or admin_exists():
            raise HTTPException(status_code=409, detail="Setup is already complete")
        try:
            created = create_user_in_db(req.username, req.password, req.full_name, req.email, "admin")
        except ValueError:
            raise HTTPException(status_code=400, detail="username already exists")
    log_audit(action="setup_admin", username=created.username, user_id=created.id,
              details=f"first admin created: {created.username}")
    token = create_access_token({"sub": created.username})
    return {"access_token": token, "token_type": "bearer", "username": created.username}


# ─── Auth ────────────────────────────────────────────────────────────────────

@app.post("/token", response_model=Token)
def login_for_access_token(request: Request, form_data: OAuth2PasswordRequestForm = Depends()):
    ip = _client_ip(request)
    wait = login_throttle.retry_after(form_data.username, ip)
    if wait:
        raise HTTPException(status_code=429, detail=f"Too many failed attempts. Try again in {wait} s.",
                            headers={"Retry-After": str(wait)})
    user = authenticate_user(form_data.username, form_data.password)
    if not user:
        login_throttle.record_failure(form_data.username, ip)
        log_audit(action="login_failed", username=form_data.username, details=f"ip={ip}")
        raise HTTPException(status_code=401, detail="Incorrect username or password",
                            headers={"WWW-Authenticate": "Bearer"})
    if user.disabled:
        raise HTTPException(status_code=403, detail="This account is disabled")
    login_throttle.reset(form_data.username, ip)
    log_audit(action="login", username=user.username, user_id=user.id, details=f"ip={ip}")
    return {"access_token": create_access_token({"sub": user.username}), "token_type": "bearer"}


# ─── Users ───────────────────────────────────────────────────────────────────

def _user_dict(session, u: DBUser) -> dict:
    role = session.get(Role, u.role_id) if u.role_id else None
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "email": u.email,
            "role": role.name if role else "user", "department": u.department, "disabled": u.disabled,
            "created_at": u.created_at}


@app.post("/users")
def create_user(request: CreateUserRequest, current_user: User = Depends(check_admin_role)):
    if request.role not in ("admin", "user"):
        raise HTTPException(status_code=400, detail="role must be 'admin' or 'user'")
    try:
        created = create_user_in_db(request.username, request.password, request.full_name, request.email,
                                    request.role, request.department)
    except ValueError:
        raise HTTPException(status_code=400, detail="username already exists")
    log_audit(action="create_user", username=current_user.username, user_id=current_user.id,
              details=f"created={created.username} role={created.role}")
    return {"id": created.id, "username": created.username, "email": created.email,
            "full_name": created.full_name, "role": created.role, "department": created.department}


@app.patch("/users/{user_id}")
def update_user(user_id: int, req: UpdateUserRequest, current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        u = session.get(DBUser, user_id)
        if not u:
            raise HTTPException(status_code=404, detail="user not found")
        if u.id == current_user.id and (req.disabled or (req.role and req.role != "admin")):
            raise HTTPException(status_code=400, detail="You cannot disable or demote your own account")
        changes = req.model_dump(exclude_unset=True)
        if "role" in changes:
            if changes["role"] not in ("admin", "user"):
                raise HTTPException(status_code=400, detail="role must be 'admin' or 'user'")
            u.role_id = ensure_role(session, changes.pop("role")).id
        for k, v in changes.items():
            setattr(u, k, v)
        session.add(u)
        session.commit()
        session.refresh(u)
        out = _user_dict(session, u)
    finally:
        session.close()
    log_audit(action="update_user", username=current_user.username, user_id=current_user.id,
              details=f"user={user_id} fields={','.join(sorted(req.model_dump(exclude_unset=True)))}")
    return out


@app.get("/users/me/", response_model=User)
def read_users_me(current_user: User = Depends(get_current_user)):
    return current_user


@app.get("/users/me/usage")
def read_my_usage(current_user: User = Depends(get_current_user)):
    """The caller's own allowance and usage, for the dashboard usage meter.

    `percent` is the fullest limit that applies, measured the same way the
    rate limiter enforces it; it is null when no limit applies.
    """
    identity = current_user.quota_id or current_user.visitor_id or current_user.username
    limits = get_limit_status(identity, current_user.department)
    for lim in limits:
        shares = []
        if lim["max_tokens"]:
            shares.append(lim["used_tokens"] / lim["max_tokens"])
        if lim["max_requests"]:
            shares.append(lim["used_requests"] / lim["max_requests"])
        lim["percent"] = round(max(shares) * 100, 1) if shares else None
    scored = [lim for lim in limits if lim["percent"] is not None]
    binding = max(scored, key=lambda lim: lim["percent"]) if scored else None

    session = get_session()
    try:
        prompts = session.exec(_scope(select(Prompt).where(Prompt.user_id == current_user.id), current_user)).all()
    finally:
        session.close()

    day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()

    def totals(rows):
        return {
            "requests": len(rows),
            "tokens": sum(p.tokens_used or 0 for p in rows),
            "cost_usd": round(sum(p.cost_usd or 0.0 for p in rows), 6),
        }

    return {
        "percent": binding["percent"] if binding else None,
        "binding_limit_id": binding["id"] if binding else None,
        "limits": limits,
        "today": totals([p for p in prompts if (p.created_at or "") >= day_start]),
        "all_time": totals(prompts),
    }


# ─── Gateway config ──────────────────────────────────────────────────────────

@app.get("/gateway/config")
def get_gateway_info(current_user: User = Depends(check_admin_role)):
    config = load_config()
    return {
        "demo_mode": settings.demo_mode,
        "providers": {
            name: {
                "type": p.type,
                "models": p.models,
                "enabled": p.enabled,
                "requires_key": p.requires_key,
                "has_key": provider_available(p) if p.requires_key else None,
                "base_url": p.resolved_base_url,
            }
            for name, p in config.providers.items()
        },
        "routing": {
            "default_model": config.routing.default_model,
            "fallbacks": config.routing.fallbacks,
            "retry_max_attempts": config.routing.retry.max_attempts,
        },
        "cache": {"enabled": config.cache.enabled, "ttl_seconds": config.cache.ttl_seconds},
        "pii": {"entities": config.pii.entities, "restore_pii": config.pii.restore_pii},
        "cors_origins": settings.cors_origins,
    }


# ─── Prompt (legacy single-message API; /v1/chat/completions is primary) ─────

def _render_template(template_id: int, variables: Optional[dict]) -> str:
    session = get_session()
    try:
        template = session.get(PromptTemplate, template_id)
    finally:
        session.close()
    if not template or not template.is_active:
        raise HTTPException(status_code=404, detail="template not found")
    rendered = template.template_text
    for key, val in (variables or {}).items():
        rendered = rendered.replace("{{" + key + "}}", str(val))
    return rendered


@app.post("/prompt")
async def create_prompt(prompt_request: PromptRequest, caller: Caller = Depends(get_caller)):
    prompt_text = prompt_request.prompt
    if prompt_request.template_id:
        prompt_text = _render_template(prompt_request.template_id, prompt_request.template_vars)
    messages = []
    if prompt_request.system:
        messages.append(LLMMessage("system", prompt_request.system))
    messages.append(LLMMessage("user", prompt_text))

    ctx = await prepare(
        caller,
        ChatRequest(messages=messages, model=prompt_request.model, temperature=prompt_request.temperature,
                    max_tokens=prompt_request.max_tokens, source="prompt"),
    )
    result = await complete(ctx)
    return JSONResponse(
        content={
            "request_id": result.request_id,
            "masked_prompt": result.masked_prompt,
            "llm_response": result.content,
            "model": result.model,
            "requested_model": result.requested_model,
            "provider": result.provider,
            "fallback_from": result.fallback_from,
            "tokens_used": result.total_tokens,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "cost_usd": result.cost_usd,
            "cache_hit": result.cache_hit,
            "latency_ms": result.latency_ms,
            "pii_entities": result.pii_entities,
            "warnings": result.warnings,
            "trace": result.trace,
        },
        headers=result.headers(),
    )


# ─── Policy CRUD ─────────────────────────────────────────────────────────────

def _policy_dict(r: PolicyRule) -> dict:
    return {"id": r.id, "effect": r.effect, "resource": r.resource, "action": r.action,
            "target_role": r.target_role, "target_department": r.target_department,
            "is_active": r.is_active is not False, "created_at": r.created_at}


def _validate_policy(policy: PolicyRequest):
    if policy.effect.lower() not in ("allow", "deny"):
        raise HTTPException(status_code=400, detail="effect must be 'allow' or 'deny'")


@app.get("/admin/policies")
def list_policies(current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        return [_policy_dict(r) for r in session.exec(select(PolicyRule)).all()]
    finally:
        session.close()


@app.post("/admin/policies")
def create_policy(policy: PolicyRequest, current_user: User = Depends(check_admin_role)):
    _validate_policy(policy)
    session = get_session()
    try:
        pr = PolicyRule(**policy.model_dump(), created_at=_now())
        pr.effect = pr.effect.lower()
        session.add(pr)
        session.commit()
        session.refresh(pr)
        out = _policy_dict(pr)
    finally:
        session.close()
    log_audit(action="create_policy", details=f"policy={out['id']} effect={out['effect']}",
              username=current_user.username, user_id=current_user.id)
    return out


@app.put("/admin/policies/{policy_id}")
def update_policy(policy_id: int, policy: PolicyRequest, current_user: User = Depends(check_admin_role)):
    _validate_policy(policy)
    session = get_session()
    try:
        pr = session.get(PolicyRule, policy_id)
        if not pr:
            raise HTTPException(status_code=404, detail="policy not found")
        for k, v in policy.model_dump().items():
            setattr(pr, k, v)
        pr.effect = pr.effect.lower()
        session.add(pr)
        session.commit()
        session.refresh(pr)
        out = _policy_dict(pr)
    finally:
        session.close()
    log_audit(action="update_policy", details=f"policy={policy_id}", username=current_user.username,
              user_id=current_user.id)
    return out


@app.delete("/admin/policies/{policy_id}")
def delete_policy(policy_id: int, current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        pr = session.get(PolicyRule, policy_id)
        if not pr:
            raise HTTPException(status_code=404, detail="policy not found")
        session.delete(pr)
        session.commit()
    finally:
        session.close()
    log_audit(action="delete_policy", details=f"policy={policy_id}", username=current_user.username,
              user_id=current_user.id)
    return {"deleted": policy_id}


# ─── Rate Limit CRUD ─────────────────────────────────────────────────────────

def _limit_dict(r: RateLimit) -> dict:
    return {"id": r.id, "scope": r.scope, "target": r.target, "window": r.window,
            "max_tokens": r.max_tokens, "max_requests": r.max_requests,
            "is_active": r.is_active is not False, "created_at": r.created_at}


def _validate_limit(rl: RateLimitRequest):
    if rl.scope not in ("user", "department", "key", "global"):
        raise HTTPException(status_code=400, detail="scope must be user, department, key or global")
    if rl.scope != "global" and not rl.target:
        raise HTTPException(status_code=400, detail=f"target is required for scope '{rl.scope}'")
    if rl.window not in ("minute", "hour", "day"):
        raise HTTPException(status_code=400, detail="window must be minute, hour or day")
    if not rl.max_tokens and not rl.max_requests:
        raise HTTPException(status_code=400, detail="set max_tokens, max_requests, or both")


@app.get("/admin/rate-limits")
def list_rate_limits(current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        return [_limit_dict(r) for r in session.exec(select(RateLimit)).all()]
    finally:
        session.close()


@app.post("/admin/rate-limits")
def create_rate_limit(rl: RateLimitRequest, current_user: User = Depends(check_admin_role)):
    _validate_limit(rl)
    session = get_session()
    try:
        rule = RateLimit(**rl.model_dump(), created_at=_now())
        if rule.scope == "global":
            rule.target = None
        session.add(rule)
        session.commit()
        session.refresh(rule)
        out = _limit_dict(rule)
    finally:
        session.close()
    log_audit(action="create_rate_limit", details=f"limit={out['id']} scope={rl.scope} target={rl.target}",
              username=current_user.username, user_id=current_user.id)
    return out


@app.put("/admin/rate-limits/{limit_id}")
def update_rate_limit(limit_id: int, rl: RateLimitRequest, current_user: User = Depends(check_admin_role)):
    _validate_limit(rl)
    session = get_session()
    try:
        rule = session.get(RateLimit, limit_id)
        if not rule:
            raise HTTPException(status_code=404, detail="rate limit not found")
        for k, v in rl.model_dump().items():
            setattr(rule, k, v)
        if rule.scope == "global":
            rule.target = None
        session.add(rule)
        session.commit()
        session.refresh(rule)
        out = _limit_dict(rule)
    finally:
        session.close()
    log_audit(action="update_rate_limit", details=f"limit={limit_id}", username=current_user.username,
              user_id=current_user.id)
    return out


@app.delete("/admin/rate-limits/{limit_id}")
def delete_rate_limit(limit_id: int, current_user: User = Depends(check_admin_role)):
    from database import RateLimitUsage
    session = get_session()
    try:
        rule = session.get(RateLimit, limit_id)
        if not rule:
            raise HTTPException(status_code=404, detail="rate limit not found")
        for row in session.exec(select(RateLimitUsage).where(RateLimitUsage.rate_limit_id == limit_id)).all():
            session.delete(row)
        session.delete(rule)
        session.commit()
    finally:
        session.close()
    log_audit(action="delete_rate_limit", details=f"limit={limit_id}", username=current_user.username,
              user_id=current_user.id)
    return {"deleted": limit_id}


# ─── Guardrails CRUD ─────────────────────────────────────────────────────────

def _guardrail_dict(g: Guardrail) -> dict:
    return {"id": g.id, "name": g.name, "stage": g.stage, "check_type": g.check_type,
            "config_json": g.config_json, "action": g.action, "target_model": g.target_model,
            "target_department": g.target_department, "is_active": g.is_active, "created_at": g.created_at}


def _validated_guardrail(gr: GuardrailRequest):
    try:
        validate_rule(gr.check_type, gr.config_json, gr.action, gr.stage)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/admin/guardrails")
def list_guardrails(current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        return [_guardrail_dict(g) for g in session.exec(select(Guardrail)).all()]
    finally:
        session.close()


@app.get("/admin/guardrails/check-types")
def guardrail_check_types(current_user: User = Depends(check_admin_role)):
    return sorted(name for name in BUILTIN_CHECKS if not settings.demo_mode or name != "regex_filter")


@app.post("/admin/guardrails/test")
def test_guardrail(req: GuardrailTestRequest, current_user: User = Depends(check_admin_role)):
    if settings.demo_mode:
        if req.check_type == "regex_filter":
            raise HTTPException(403, "Custom regular expressions are disabled in the live demo")
        if len(req.text) > 4000 or len(req.config_json or "") > 1024:
            raise HTTPException(413, "Demo rule tests allow 4000 text and 1024 configuration characters")
    try:
        config = validate_rule(req.check_type, req.config_json, req.action, req.stage)
        if settings.demo_mode and req.check_type == "prohibited_topics":
            topics = config.get("topics", [])
            if not isinstance(topics, list) or not all(isinstance(t, str) for t in topics):
                raise ValueError("topics must be a list of strings")
        return test_rule(req.check_type, config, req.action, req.text)
    except (TypeError, ValueError, OverflowError, RecursionError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/admin/guardrails")
def create_guardrail(gr: GuardrailRequest, current_user: User = Depends(check_admin_role)):
    _validated_guardrail(gr)
    session = get_session()
    try:
        rule = Guardrail(**gr.model_dump(), created_at=_now())
        rule.is_active = gr.is_active is not False
        session.add(rule)
        session.commit()
        session.refresh(rule)
        out = _guardrail_dict(rule)
    finally:
        session.close()
    log_audit(action="create_guardrail", details=f"guardrail={out['id']} stage={gr.stage} action={gr.action}",
              username=current_user.username, user_id=current_user.id)
    return out


@app.put("/admin/guardrails/{guardrail_id}")
def update_guardrail(guardrail_id: int, gr: GuardrailRequest, current_user: User = Depends(check_admin_role)):
    _validated_guardrail(gr)
    session = get_session()
    try:
        rule = session.get(Guardrail, guardrail_id)
        if not rule:
            raise HTTPException(status_code=404, detail="guardrail not found")
        for k, v in gr.model_dump().items():
            setattr(rule, k, v)
        rule.is_active = gr.is_active is not False
        session.add(rule)
        session.commit()
        session.refresh(rule)
        out = _guardrail_dict(rule)
    finally:
        session.close()
    log_audit(action="update_guardrail", details=f"guardrail={guardrail_id}", username=current_user.username,
              user_id=current_user.id)
    return out


@app.delete("/admin/guardrails/{guardrail_id}")
def delete_guardrail(guardrail_id: int, current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        rule = session.get(Guardrail, guardrail_id)
        if not rule:
            raise HTTPException(status_code=404, detail="guardrail not found")
        session.delete(rule)
        session.commit()
    finally:
        session.close()
    log_audit(action="delete_guardrail", details=f"guardrail={guardrail_id}", username=current_user.username,
              user_id=current_user.id)
    return {"deleted": guardrail_id}


# ─── Provider keys (upstream credentials, stored encrypted) ──────────────────

@app.get("/admin/provider-keys")
def list_provider_keys(current_user: User = Depends(check_admin_role)):
    from key_manager import list_virtual_keys
    return list_virtual_keys()


@app.post("/admin/provider-keys")
def create_provider_key(req: ProviderKeyRequest, current_user: User = Depends(check_admin_role)):
    from key_manager import store_virtual_key
    if req.provider not in load_config().providers:
        raise HTTPException(status_code=400, detail=f"unknown provider '{req.provider}'")
    key_id = store_virtual_key(req.provider, req.key_name, req.api_key, current_user.username)
    log_audit(action="create_provider_key", details=f"provider={req.provider} name={req.key_name}",
              username=current_user.username, user_id=current_user.id)
    return {"id": key_id}


@app.delete("/admin/provider-keys/{key_id}")
def revoke_provider_key(key_id: int, current_user: User = Depends(check_admin_role)):
    from key_manager import revoke_virtual_key
    if not revoke_virtual_key(key_id):
        raise HTTPException(status_code=404, detail="key not found")
    log_audit(action="revoke_provider_key", details=f"key_id={key_id}", username=current_user.username,
              user_id=current_user.id)
    return {"revoked": key_id}


# ─── Prompt Templates CRUD ───────────────────────────────────────────────────

@app.get("/templates")
def list_templates(current_user: User = Depends(get_current_user)):
    session = get_session()
    try:
        templates = session.exec(select(PromptTemplate).where(PromptTemplate.is_active == True)).all()  # noqa: E712
    finally:
        session.close()
    return [
        {"id": t.id, "name": t.name, "version": t.version, "template_text": t.template_text,
         "model_hint": t.model_hint, "description": t.description, "created_by": t.created_by}
        for t in templates
    ]


@app.post("/templates")
def create_template(req: TemplateRequest, current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        t = PromptTemplate(
            name=req.name, version=1, template_text=req.template_text, model_hint=req.model_hint,
            description=req.description, created_by=current_user.username, is_active=True, created_at=_now(),
        )
        session.add(t)
        session.commit()
        session.refresh(t)
        out = {"id": t.id, "name": t.name, "version": t.version}
    finally:
        session.close()
    log_audit(action="create_template", details=f"name={req.name}", username=current_user.username,
              user_id=current_user.id)
    return out


@app.delete("/templates/{template_id}")
def delete_template(template_id: int, current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        t = session.get(PromptTemplate, template_id)
        if not t:
            raise HTTPException(status_code=404, detail="template not found")
        t.is_active = False
        session.add(t)
        session.commit()
    finally:
        session.close()
    return {"deactivated": template_id}


@app.post("/templates/{template_id}/render")
def render_template(template_id: int, variables: dict, current_user: User = Depends(get_current_user)):
    """Preview a template with variable substitution without sending it to a model."""
    session = get_session()
    try:
        t = session.get(PromptTemplate, template_id)
    finally:
        session.close()
    if not t or not t.is_active:
        raise HTTPException(status_code=404, detail="template not found")
    return {"rendered": _render_template(template_id, variables), "model_hint": t.model_hint}


# ─── Audit Logs ──────────────────────────────────────────────────────────────

@app.get("/audit_logs")
def get_audit_logs(limit: int = 200, offset: int = 0, current_user: User = Depends(check_admin_role)):
    limit = max(1, min(limit, 1000))
    session = get_session()
    try:
        rows = session.exec(select(AuditLog).order_by(text("id DESC")).offset(offset).limit(limit)).all()
    finally:
        session.close()
    return [
        {"id": r.id, "user_id": r.user_id, "username": r.username, "action": r.action,
         "masked_prompt": r.masked_prompt, "tokens_used": r.tokens_used, "cost_usd": r.cost_usd,
         "details": r.details, "timestamp": r.timestamp}
        for r in rows
    ]


# ─── Analytics ───────────────────────────────────────────────────────────────

@app.get("/analytics/summary")
def analytics_summary(current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        prompts = session.exec(_scope(select(Prompt), current_user)).all()
        users = session.exec(select(DBUser)).all()
    finally:
        session.close()
    ok = [p for p in prompts if (p.status or "ok") == "ok"]
    total_requests = len(prompts)
    cache_hits = sum(1 for p in ok if p.cache_hit)
    model_usage: dict = {}
    provider_usage: dict = {}
    for p in ok:
        model_usage[p.model or "unknown"] = model_usage.get(p.model or "unknown", 0) + 1
        provider_usage[p.provider or "unknown"] = provider_usage.get(p.provider or "unknown", 0) + 1
    return {
        "total_requests": total_requests,
        "successful_requests": len(ok),
        "total_tokens": sum(p.tokens_used or 0 for p in ok),
        "total_cost_usd": round(sum(p.cost_usd or 0.0 for p in ok), 6),
        "total_users": len(users),
        "cache_hit_rate": round(cache_hits / len(ok) * 100, 1) if ok else 0,
        "avg_latency_ms": round(sum(p.latency_ms or 0 for p in ok) / len(ok), 1) if ok else 0,
        "model_usage": model_usage,
        "provider_usage": provider_usage,
    }


@app.get("/analytics/users")
def analytics_users(current_user: User = Depends(check_admin_role)):
    session = get_session()
    try:
        users = session.exec(select(DBUser)).all()
        prompts = session.exec(_scope(select(Prompt), current_user)).all()
        stats = {u.id: {**_user_dict(session, u), "total_requests": 0, "total_tokens": 0,
                        "total_cost_usd": 0.0} for u in users}
    finally:
        session.close()
    for p in prompts:
        if p.user_id in stats:
            s = stats[p.user_id]
            s["total_requests"] += 1
            s["total_tokens"] += p.tokens_used or 0
            s["total_cost_usd"] = round(s["total_cost_usd"] + (p.cost_usd or 0.0), 8)
    return list(stats.values())
