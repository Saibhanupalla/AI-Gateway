"""COR-1…COR-6: error statuses, async providers, cost, fallback, atomic limits, guardrails."""
import asyncio
import threading
import time
from unittest.mock import patch

import httpx
import pytest
from sqlmodel import select

import main
from conftest import FAKES
from database import Prompt, get_session
from rate_limiter import RateLimitExceeded, reserve
from router import circuit_breaker


def _prompt(client, headers, text="hello", **extra):
    return client.post("/prompt", headers=headers, json={"prompt": text, **extra})


def _rows() -> list[Prompt]:
    session = get_session()
    rows = session.exec(select(Prompt).order_by(Prompt.id)).all()
    session.close()
    return rows


# COR-1
def test_all_providers_failed_returns_502_and_is_not_costed(client, user_h):
    FAKES["fake"].behavior.fail_times = 99
    FAKES["fake2"].behavior.fail_times = 99
    r = _prompt(client, user_h)
    assert r.status_code == 502
    body = r.json()
    assert body["error"]["code"] == "provider_error" and body["error"]["request_id"]
    row = _rows()[-1]
    assert (row.status, row.cost_usd, row.llm_response) == ("error", None, None)


def test_model_without_provider_key_returns_502_with_reason(client, user_h):
    r = _prompt(client, user_h, model="needs-key")
    assert r.status_code == 502
    assert "TEST_UNSET_PROVIDER_KEY" in r.json()["detail"]


def test_unknown_model_returns_404(client, user_h):
    r = _prompt(client, user_h, model="gpt-17")
    assert r.status_code == 404 and r.json()["error"]["code"] == "model_not_found"


def test_rate_limit_returns_429(client, admin_h, user_h):
    client.post("/admin/rate-limits", headers=admin_h, json={
        "scope": "user", "target": "user", "window": "hour", "max_requests": 1})
    assert _prompt(client, user_h).status_code == 200
    r = _prompt(client, user_h, "again")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert _rows()[-1].status == "rate_limited"


def test_guardrail_block_returns_422_with_reason(client, admin_h, user_h):
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "No passwords", "stage": "pre", "check_type": "prohibited_topics",
        "config_json": '{"topics": ["password"]}', "action": "block"})
    r = _prompt(client, user_h, "my password is hunter2")
    assert r.status_code == 422
    assert "No passwords" in r.json()["detail"]
    assert FAKES["fake"].behavior.calls == 0
    assert _rows()[-1].status == "blocked"


def test_masking_failure_returns_503_and_nothing_is_forwarded(client, user_h):
    with patch("pipeline.PIIMasker.mask", side_effect=RuntimeError("presidio down")), \
         patch("pipeline.get_cached_response") as cache:
        r = _prompt(client, user_h, "My email is jane@example.com")
    assert r.status_code == 503 and "PII masking" in r.json()["detail"]
    cache.assert_not_called()
    assert FAKES["fake"].behavior.calls == 0
    row = _rows()[-1]
    assert row.status == "error" and row.prompt_text == ""


def test_policy_deny_returns_403(client, admin_h, user_h):
    client.post("/admin/policies", headers=admin_h, json={
        "effect": "deny", "resource": "prompt", "action": "create", "target_role": "user"})
    assert _prompt(client, user_h).status_code == 403


# COR-2
def test_slow_provider_does_not_block_health():
    FAKES["fake"].behavior.delay = 1.0

    async def scenario():
        from conftest import USER
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as ac:
            token = (await ac.post("/token", data={"username": USER[0], "password": USER[1]})).json()
            headers = {"Authorization": f"Bearer {token['access_token']}"}
            slow = asyncio.create_task(ac.post("/prompt", headers=headers, json={"prompt": "slow one"}))
            await asyncio.sleep(0.1)
            t = time.perf_counter()
            health = await ac.get("/health")
            health_s = time.perf_counter() - t
            assert not slow.done()
            assert (await slow).status_code == 200
            return health.status_code, health_s

    status, seconds = asyncio.run(scenario())
    assert status == 200 and seconds < 0.5


def test_retry_backoff_uses_asyncio_sleep(client, user_h):
    FAKES["fake"].behavior.fail_times = 1
    with patch("router.asyncio.sleep") as sleep, patch("router.time.sleep") as blocking:
        async def _noop(*_):
            return None
        sleep.side_effect = _noop
        assert _prompt(client, user_h).status_code == 200
    assert sleep.called and not blocking.called


# COR-3
def test_cost_uses_provider_reported_usage(client, user_h):
    FAKES["fake"].behavior.input_tokens = 1000
    FAKES["fake"].behavior.output_tokens = 500
    body = _prompt(client, user_h).json()
    assert (body["input_tokens"], body["output_tokens"]) == (1000, 500)
    assert body["cost_usd"] == pytest.approx((1000 * 1.0 + 500 * 2.0) / 1_000_000)


def test_unpriced_model_has_null_cost(client, user_h):
    r = _prompt(client, user_h, model="fake-unpriced")
    assert r.status_code == 200 and r.json()["cost_usd"] is None
    assert r.headers["X-Gateway-Cost-USD"] == ""


def test_cache_hit_costs_nothing(client, user_h):
    _prompt(client, user_h, "same")
    assert _prompt(client, user_h, "same").json()["cost_usd"] == 0.0


# COR-4
def test_fallback_uses_mapped_model_and_records_it(client, user_h):
    FAKES["fake"].behavior.fail_times = 99
    body = _prompt(client, user_h).json()
    assert (body["model"], body["provider"], body["fallback_from"]) == ("fake-alt", "fake2", "fake-model")
    row = _rows()[-1]
    assert (row.model, row.fallback_from, row.requested_model) == ("fake-alt", "fake-model", "fake-model")
    assert body["cost_usd"] == pytest.approx((10 * 3.0 + 5 * 4.0) / 1_000_000)


def test_model_without_fallback_mapping_fails_instead_of_swapping(client, user_h):
    FAKES["fake"].behavior.fail_times = 99
    r = _prompt(client, user_h, model="fake-solo")
    assert r.status_code == 502
    assert FAKES["fake2"].behavior.calls == 0


def test_circuit_breaker_skips_failing_provider(client, user_h):
    FAKES["fake"].behavior.fail_times = 99
    for _ in range(circuit_breaker.threshold):
        _prompt(client, user_h, model="fake-solo")
    calls = FAKES["fake"].behavior.calls
    r = _prompt(client, user_h, model="fake-solo")
    assert r.status_code == 502 and "circuit open" in str(r.json()["attempts"])
    assert FAKES["fake"].behavior.calls == calls


def test_trace_records_every_stage(client, user_h):
    trace = _prompt(client, user_h, "Email jane@example.com").json()["trace"]
    assert [s["stage"] for s in trace] == ["auth", "budget", "guardrails", "pii", "cache", "provider", "output"]
    assert trace[3]["outcome"] == "masked"


# COR-6
def test_rate_limit_reservation_is_atomic(client, admin_h):
    client.post("/admin/rate-limits", headers=admin_h, json={
        "scope": "global", "window": "hour", "max_requests": 3})
    results = []
    barrier = threading.Barrier(10)

    def worker():
        barrier.wait()
        try:
            reserve("user")
            results.append("ok")
        except RateLimitExceeded:
            results.append("limited")

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 3


def test_post_guardrail_can_block_response(client, admin_h, user_h):
    FAKES["fake"].behavior.reply = "The admin password is hunter2"
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "Leak check", "stage": "post", "check_type": "regex_filter",
        "config_json": '{"patterns": ["password is \\\\S+"]}', "action": "block"})
    r = _prompt(client, user_h)
    assert r.status_code == 422 and "Leak check" in r.json()["detail"]
    row = _rows()[-1]
    assert row.status == "blocked" and row.llm_response is None


def test_post_guardrail_can_redact_response(client, admin_h, user_h):
    FAKES["fake"].behavior.reply = "The admin password is hunter2"
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "Redact secrets", "stage": "post", "check_type": "prohibited_topics",
        "config_json": '{"topics": ["hunter2"]}', "action": "redact"})
    body = _prompt(client, user_h).json()
    assert body["llm_response"] == "The admin password is [REDACTED]"


def test_pre_guardrail_redacts_before_provider(client, admin_h, user_h):
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "Strip codename", "stage": "pre", "check_type": "prohibited_topics",
        "config_json": '{"topics": ["Project Falcon"]}', "action": "redact"})
    _prompt(client, user_h, "Status of project falcon?")
    assert FAKES["fake"].behavior.last_messages[-1][1] == "Status of [REDACTED]?"


def test_warn_guardrail_lets_request_through(client, admin_h, user_h):
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "Long", "stage": "pre", "check_type": "max_length",
        "config_json": '{"max_characters": 3}', "action": "warn"})
    body = _prompt(client, user_h, "longer than three").json()
    assert body["warnings"] and "Long" in body["warnings"][0]


# M2 review: a client that disconnects mid-stream still leaves a row and finalized usage
def test_cancelled_stream_is_stored_with_usage(client, admin_h):
    from auth import get_user
    from database import RateLimitUsage
    from pipeline import Caller, ChatRequest, prepare, start_stream
    from providers import LLMMessage

    client.post("/admin/rate-limits", headers=admin_h, json={
        "scope": "user", "target": "user", "window": "hour", "max_tokens": 100000})
    FAKES["fake"].behavior.reply = "one two three four five six seven eight nine ten " * 5
    FAKES["fake"].behavior.chunk_size = 4

    async def scenario():
        ctx = await prepare(Caller(user=get_user("user")),
                            ChatRequest(messages=[LLMMessage("user", "count please")], model="fake-model"))
        stream = await start_stream(ctx)
        gen = stream.deltas()
        first = await gen.__anext__()
        await gen.aclose()
        return first, stream

    first, stream = asyncio.run(scenario())
    assert first and stream.result is None
    row = _rows()[-1]
    assert row.status == "cancelled"
    assert row.output_tokens and row.input_tokens and row.llm_response
    session = get_session()
    usage = session.exec(select(RateLimitUsage).order_by(RateLimitUsage.id.desc())).first()
    session.close()
    assert usage.tokens_used == row.input_tokens + row.output_tokens
