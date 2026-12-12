"""API-1…API-7: the official openai SDK against /v1 (streamed and not), models, API keys, headers."""
import openai
import pytest
from fastapi.testclient import TestClient

import main
from conftest import FAKES, all_stored_text
from PII import PIIMasker, StreamRestorer

EMAIL = "jane.doe@example.com"
PHONE = "+1 415-555-0132"


@pytest.fixture
def new_key(client, user_h):
    def make(**body):
        r = client.post("/keys", headers=user_h, json={"name": "test app", **body})
        assert r.status_code == 200, r.text
        return r.json()
    return make


def sdk(api_key: str) -> openai.OpenAI:
    return openai.OpenAI(api_key=api_key, base_url="http://testserver/v1", max_retries=0,
                         http_client=TestClient(main.app))


# API-1
def test_openai_sdk_non_streamed(new_key):
    key = new_key()["key"]
    resp = sdk(key).chat.completions.with_raw_response.create(
        model="fake-model",
        messages=[{"role": "system", "content": "Be brief."},
                  {"role": "user", "content": f"Reply to {EMAIL} please"}],
    )
    completion = resp.parse()
    assert completion.choices[0].message.content == f"Echo: Reply to {EMAIL} please"
    assert completion.usage.prompt_tokens == 10 and completion.usage.completion_tokens == 5
    assert completion.model == "fake-model"
    # API-5
    assert resp.headers["X-Gateway-Masked"] == "1"
    assert resp.headers["X-Gateway-Cache"] == "miss"
    assert resp.headers["X-Gateway-Request-Id"].startswith("req_")
    assert float(resp.headers["X-Gateway-Cost-USD"]) == pytest.approx((10 * 1 + 5 * 2) / 1e6)
    sent = FAKES["fake"].behavior.last_messages
    assert sent[0] == ("system", "Be brief.") and EMAIL not in sent[1][1]


def test_full_pipeline_runs_on_system_and_history(new_key):
    key = new_key()["key"]
    sdk(key).chat.completions.create(model="fake-model", messages=[
        {"role": "system", "content": f"The user's email is {EMAIL}"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": f"Hello! I'll write to {EMAIL}."},
        {"role": "user", "content": f"And call {PHONE}"},
    ])
    sent = " ".join(c for _, c in FAKES["fake"].behavior.last_messages)
    assert EMAIL not in sent and PHONE not in sent
    assert sent.count("<EMAIL_1>") == 2


# API-2
def test_openai_sdk_streamed_with_pii_restoration(new_key):
    key = new_key()["key"]
    FAKES["fake"].behavior.chunk_size = 2  # placeholders get split across chunks
    stream = sdk(key).chat.completions.create(
        model="fake-model", stream=True, stream_options={"include_usage": True},
        messages=[{"role": "user", "content": f"Contact {EMAIL} or {PHONE}"}],
    )
    text, usage, finish = "", None, None
    for chunk in stream:
        if chunk.usage:
            usage = chunk.usage
        if chunk.choices:
            text += chunk.choices[0].delta.content or ""
            finish = chunk.choices[0].finish_reason or finish
    assert text == f"Echo: Contact {EMAIL} or {PHONE}"
    assert finish == "stop"
    assert usage.total_tokens == 15
    assert EMAIL not in all_stored_text()


def test_stream_raw_format_ends_with_done(client, new_key):
    key = new_key()["key"]
    with client.stream("POST", "/v1/chat/completions", headers={"Authorization": f"Bearer {key}"},
                       json={"model": "fake-model", "stream": True,
                             "messages": [{"role": "user", "content": "hi"}]}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        lines = [line for line in r.iter_lines() if line]
    assert lines[-1] == "data: [DONE]"
    assert '"gateway"' in lines[-2]  # final chunk carries request metadata for the playground


def test_stream_cache_hit(new_key):
    key = new_key()["key"]
    client = sdk(key)
    msgs = [{"role": "user", "content": "cache me"}]
    first = "".join(c.choices[0].delta.content or "" for c in client.chat.completions.create(
        model="fake-model", messages=msgs, stream=True) if c.choices)
    second = "".join(c.choices[0].delta.content or "" for c in client.chat.completions.create(
        model="fake-model", messages=msgs, stream=True) if c.choices)
    assert first == second == "Echo: cache me"
    assert FAKES["fake"].behavior.calls == 1


def test_stream_routing_failure_returns_502_before_streaming(new_key):
    key = new_key()["key"]
    FAKES["fake"].behavior.fail_times = 99
    with pytest.raises(openai.APIStatusError) as exc:
        sdk(key).chat.completions.create(model="fake-solo", stream=True,
                                         messages=[{"role": "user", "content": "hi"}])
    assert exc.value.status_code == 502


def test_stream_with_post_guardrail_is_buffered_and_can_block(client, admin_h, new_key):
    key = new_key()["key"]
    FAKES["fake"].behavior.reply = "the password is hunter2"
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "Leak", "stage": "post", "check_type": "prohibited_topics",
        "config_json": '{"topics": ["hunter2"]}', "action": "block"})
    with client.stream("POST", "/v1/chat/completions", headers={"Authorization": f"Bearer {key}"},
                       json={"model": "fake-model", "stream": True,
                             "messages": [{"role": "user", "content": "hi"}]}) as r:
        body = "".join(r.iter_text())
    assert "the password is" not in body
    assert "stream_error" in body and "Leak" in body


def test_stream_restorer_handles_split_placeholders():
    masker = PIIMasker(["EMAIL_ADDRESS"])
    masker.placeholder_to_original = {"<EMAIL_1>": EMAIL}
    r = StreamRestorer(masker)
    out = "".join(r.feed(c) for c in ["Mail <EM", "AIL_", "1", "> now <", "b>"]) + r.flush()
    assert out == f"Mail {EMAIL} now <b>"


def test_unsupported_content_and_n(new_key):
    key = new_key()["key"]
    with pytest.raises(openai.BadRequestError):
        sdk(key).chat.completions.create(model="fake-model", n=2, messages=[{"role": "user", "content": "x"}])
    with pytest.raises(openai.BadRequestError):
        sdk(key).chat.completions.create(model="fake-model", messages=[{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "http://x"}}]}])


def test_sdk_sees_gateway_errors(client, admin_h, new_key):
    key = new_key()["key"]
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "No passwords", "stage": "pre", "check_type": "prohibited_topics",
        "config_json": '{"topics": ["password"]}'})
    with pytest.raises(openai.UnprocessableEntityError) as exc:
        sdk(key).chat.completions.create(model="fake-model", messages=[{"role": "user", "content": "password?"}])
    assert "No passwords" in exc.value.message


# API-3
def test_models_endpoint(new_key):
    key = new_key()["key"]
    models = {m.id: m for m in sdk(key).models.list()}
    assert {"fake-model", "fake-alt", "needs-key", "demo/echo"} <= set(models)
    assert models["fake-model"].model_extra["available"] is True
    assert models["needs-key"].model_extra["available"] is False


# API-4
def test_key_lifecycle_create_use_revoke(client, user_h, new_key):
    created = new_key()
    raw = created["key"]
    assert raw.startswith("gk_live_") and created["last4"] == raw[-4:]
    assert raw not in all_stored_text()  # only the hash is stored
    listed = client.get("/keys", headers=user_h).json()
    assert "key" not in listed[0] and listed[0]["status"] == "active"

    assert sdk(raw).chat.completions.create(model="fake-model", messages=[{"role": "user", "content": "x"}])
    usage = client.get("/keys", headers=user_h).json()[0]["usage"]
    assert usage["requests"] == 1 and usage["tokens"] == 15

    assert client.delete(f"/keys/{created['id']}", headers=user_h).status_code == 200
    with pytest.raises(openai.AuthenticationError):
        sdk(raw).chat.completions.create(model="fake-model", messages=[{"role": "user", "content": "x"}])
    assert client.get("/keys", headers=user_h).json()[0]["status"] == "revoked"


def test_key_works_on_legacy_prompt_endpoint(client, new_key):
    raw = new_key()["key"]
    r = client.post("/prompt", headers={"Authorization": f"Bearer {raw}"}, json={"prompt": "hello"})
    assert r.status_code == 200


def test_key_allowed_models(new_key):
    raw = new_key(allowed_models=["fake-alt"])["key"]
    with pytest.raises(openai.PermissionDeniedError):
        sdk(raw).chat.completions.create(model="fake-model", messages=[{"role": "user", "content": "x"}])
    assert [m.id for m in sdk(raw).models.list()] == ["fake-alt"]


def test_key_rate_limit(new_key):
    raw = new_key(rate_limit={"window": "minute", "max_requests": 1})["key"]
    client = sdk(raw)
    client.chat.completions.create(model="fake-model", messages=[{"role": "user", "content": "one"}])
    with pytest.raises(openai.RateLimitError):
        client.chat.completions.create(model="fake-model", messages=[{"role": "user", "content": "two"}])


def test_expired_key_rejected(client, user_h, new_key):
    assert client.post("/keys", headers=user_h, json={
        "name": "old", "expires_at": "2020-01-01T00:00:00Z"}).status_code == 400
    from datetime import datetime, timedelta, timezone

    from sqlmodel import select

    from database import ApiKey, get_session
    raw = new_key(expires_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat())["key"]
    session = get_session()
    key = session.exec(select(ApiKey)).all()[-1]
    key.expires_at = "2020-01-01T00:00:00+00:00"
    session.add(key)
    session.commit()
    session.close()
    with pytest.raises(openai.AuthenticationError):
        sdk(raw).models.list()


def test_cache_scoped_per_key(new_key):
    a, b = new_key()["key"], new_key()["key"]
    msgs = [{"role": "user", "content": "same question"}]
    sdk(a).chat.completions.create(model="fake-model", messages=msgs)
    sdk(b).chat.completions.create(model="fake-model", messages=msgs)
    assert FAKES["fake"].behavior.calls == 2


def test_users_cannot_revoke_others_keys(client, userb_h, admin_h, new_key):
    created = new_key()
    assert client.delete(f"/keys/{created['id']}", headers=userb_h).status_code == 404
    assert client.get("/keys?all=true", headers=userb_h).status_code == 403
    assert any(k["id"] == created["id"] for k in client.get("/keys?all=true", headers=admin_h).json())


def test_v1_requires_auth(client):
    r = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 401
    r = client.get("/v1/models", headers={"Authorization": "Bearer gk_live_nope"})
    assert r.status_code == 401


def test_dashboard_session_can_use_v1(client, user_h):
    r = client.post("/v1/chat/completions", headers=user_h, json={
        "model": "demo/echo", "messages": [{"role": "user", "content": f"Mail {EMAIL}"}]})
    assert r.status_code == 200
    body = r.json()
    assert body["gateway"]["pii_entities"] == {"EMAIL_ADDRESS": 1}
    assert "EMAIL_1" in body["choices"][0]["message"]["content"]


# M2 review: the create response describes the key just created, not the newest row
def test_create_key_response_matches_created_key(client, user_h, new_key):
    created = new_key(name="first", rate_limit={"window": "hour", "max_requests": 5})
    assert created["name"] == "first" and created["key"].endswith(created["last4"])
    assert created["rate_limit"] == {"window": "hour", "max_requests": 5, "max_tokens": None}
    assert created["usage"] == {"requests": 0, "tokens": 0, "cost_usd": 0.0}
