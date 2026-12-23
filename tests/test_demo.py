"""Boot the real demo in a fresh interpreter, without touching the self-hosted test app."""
import os
import subprocess
import sys
from pathlib import Path


def test_self_hosted_has_no_demo_login(client):
    assert client.post("/demo/setup", json={}).status_code == 404
    assert client.get("/health").json()["demo_mode"] is False
    assert client.post("/demo/login", json={"role": "admin"}).status_code == 404


def test_demo(tmp_path):
    untouched = tmp_path / "self-hosted.db"
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DEMO_MODE="true", DATABASE_URL=f"sqlite:///{untouched}", PYTHONPATH=str(root),
               GOOGLE_API_KEY="", GEMINI_API_KEY="", DEMO_GEMINI_DAILY_LIMIT="20")
    subprocess.run([sys.executable, __file__], cwd=tmp_path, env=env, check=True, timeout=90)
    subprocess.run([sys.executable, __file__, "gemini"], cwd=tmp_path, env=env, check=True, timeout=90)
    assert not untouched.exists()


def _login(client, role):
    result = client.post("/demo/login", json={"role": role}).json()
    assert result["username"] == f"demo-{role}" and result["token_type"] == "bearer"
    headers = {"Authorization": "Bearer " + result["access_token"]}
    assert client.get("/users/me/", headers=headers).json()["role"] == role
    return headers


def _check_demo():
    from fastapi.testclient import TestClient
    from sqlmodel import select

    from database import RateLimit, RateLimitUsage, get_session
    from main import app

    client = TestClient(app)
    assert client.get("/health").json()["demo_mode"] is True
    assert not client.get("/setup/status").json()["needs_setup"]
    assert client.post("/demo/login", json={"role": "other"}).status_code == 422
    admin, user, other = [_login(client, role) for role in ("admin", "user", "user")]
    assert user != other
    for headers in (admin, user):
        models = client.get("/v1/models", headers=headers).json()["data"]
        assert [m["id"] for m in models] == ["demo/echo"]
        assert client.get("/keys", headers=headers).json()
        data = client.get("/analytics/overview", headers=headers).json()
        assert data["pipeline"]["guardrails"]["blocked"] == 0
        assert client.get("/analytics/requests", headers=headers).json()["total"] == 0
    configured = _login(client, "admin")
    opts = {"limit": 10, "protected": True}
    assert client.post("/demo/setup", json=opts).status_code == 401
    assert client.post("/demo/setup", headers=user, json=opts).status_code == 403
    assert client.post("/demo/setup", headers=configured, json=dict(opts, limit=11)).status_code == 422
    assert client.post("/demo/setup", headers=configured, json=opts).json() == opts
    phrase = {"prompt": "Project Lantern alex@example.org"}
    for headers in (configured, other):
        denied = client.post("/prompt", headers=headers, json=phrase)
        assert denied.status_code == 422
        row = client.get("/analytics/requests", headers=headers).json()["items"][0]
        assert row["status"] == "blocked" and row["request_id"] == denied.headers["X-Gateway-Request-Id"]
        path = "/analytics/requests/" + row["request_id"]
        detail = client.get(path, headers=headers)
        assert detail.status_code == 200 and "alex@example.org" not in detail.text
        assert client.get(path, headers=admin).status_code == 404
    assert client.post("/prompt", headers=admin, json=phrase).status_code == 200
    assert client.post("/demo/setup", headers=configured, json=dict(opts, protected=False)).is_success
    for _ in range(9):
        assert client.post("/prompt", headers=configured, json=phrase).status_code == 200
    assert client.post("/prompt", headers=configured, json=phrase).status_code == 429
    for method, path in [
        ("POST", "/token"), ("POST", "/setup"), ("POST", "/users"), ("PATCH", "/users/1"),
        ("POST", "/keys"), ("DELETE", "/keys/1"), ("POST", "/admin/provider-keys"),
        ("DELETE", "/admin/provider-keys/1"), ("POST", "/templates"), ("POST", "/admin/policies"),
        ("PUT", "/admin/rate-limits/1"), ("DELETE", "/admin/guardrails/1"),
    ]:
        assert client.request(method, path, headers=admin, json={}).status_code == 403
    rule = {"check_type": "prohibited_topics", "text": "secret", "config_json": '{"topics":["secret"]}'}
    test = "/admin/guardrails/test"
    assert client.post(test, headers=admin, json=rule).json()["outcome"] == "blocked"
    assert client.post(test, headers=user, json=rule).status_code == 403
    assert client.post(test, headers=admin, json=dict(rule, check_type="regex_filter")).status_code == 403

    chat = "/v1/chat/completions"
    turn = {"role": "user", "content": "private-canary contact alex@example.org"}
    for model in ("fake-model", "needs-key"):
        assert client.post(chat, headers=user, json={"model": model, "messages": [turn]}).status_code == 404
    assert client.post(chat, headers=user, json={"messages": [turn] * 33}).status_code == 413
    long = [{"role": role, "content": " x" * 260} for role in ("system", "user")]
    assert client.post(chat, headers=user, json={"messages": long, "stream": True}).status_code == 413
    assert client.post("/prompt", headers=user, content=iter([b"a" * 17000] * 2)).status_code == 413
    req = {"messages": [turn]}
    result = client.post(chat, headers=user, json=req).json()["gateway"]
    assert result["provider"] == "demo" and result["pii_entities"]["EMAIL_ADDRESS"] == 1
    assert client.post(chat, headers=user, json=dict(req, stream=True)).headers["X-Gateway-Cache"] == "hit"
    streamed = client.post(chat, headers=other, json=dict(req, stream=True))
    assert streamed.headers["X-Gateway-Cache"] == "miss" and "data: [DONE]" in streamed.text
    assert client.post("/prompt", headers=other, json={"prompt": " x" * 500}).status_code == 200
    assert client.post("/prompt", headers=other, json={"prompt": " x" * 501}).status_code == 413
    blocked = {"prompt": "private-canary unique-block password"}
    assert client.post("/prompt", headers=user, json=blocked).status_code == 422
    for headers in (admin, other):
        assert client.get("/analytics/requests/" + result["request_id"], headers=headers).status_code == 404
        assert client.get("/analytics/requests?q=unique-block", headers=headers).json()["total"] == 0
    assert "private-canary" not in client.get("/audit_logs", headers=admin).text

    for i in range(17):
        headers = {**user, "X-Demo-Visitor": str(i)}
        assert client.post("/prompt", headers=headers, json=blocked).status_code == 422
    denied = client.post(chat, headers=user, json=req)
    assert denied.status_code == 429 and int(denied.headers["Retry-After"]) > 0
    assert client.post("/prompt", headers=admin, json=blocked).status_code == 422
    with get_session() as session:
        rule = session.exec(select(RateLimit).where(RateLimit.scope == "global")).one()
        assert rule.max_requests == 300
        rows = session.exec(select(RateLimitUsage).where(RateLimitUsage.rate_limit_id == rule.id)).all()
        session.add_all([RateLimitUsage(rate_limit_id=rule.id, username="fixture", timestamp=rows[0].timestamp)
                         for _ in range(rule.max_requests - len(rows))])
        session.commit()
    assert client.post(chat, headers=other, json=req).status_code == 429


def _check_gemini():
    from types import SimpleNamespace
    from unittest.mock import patch

    from fastapi.testclient import TestClient
    from google.genai.models import AsyncModels

    from config import DEMO_GEMINI
    from main import app

    os.environ["GOOGLE_API_KEY"] = "not-a-real-key"
    client = TestClient(app, headers={"X-Demo-Visitor": "browser-A"})
    headers = _login(client, "user")
    chat = "/v1/chat/completions"
    models = client.get("/v1/models", headers=headers).json()["data"]
    assert {m["id"] for m in models} == {"demo/echo", DEMO_GEMINI}
    seen = []

    async def fake(self, **opts):
        seen.append(opts)
        assert "alex@example.org" not in str(opts)
        assert opts["config"].max_output_tokens == 512
        if len(seen) == 1:
            raise RuntimeError("simulated provider quota")
        return SimpleNamespace(text="Sample answer", usage_metadata=SimpleNamespace(
            prompt_token_count=11, candidates_token_count=2))

    async def stream(self, **opts):
        response = await fake(self, **opts)

        async def chunks():
            yield response

        return chunks()

    def send(i, streaming=False):
        return client.post(chat, headers=headers, json={
            "model": DEMO_GEMINI, "stream": streaming, "max_tokens": 8192,
            "messages": [{"role": "user", "content": f"Contact alex@example.org re {i}"}],
        })

    with patch.object(AsyncModels, "generate_content", fake), \
            patch.object(AsyncModels, "generate_content_stream", stream):
        local = client.post(chat, headers=headers, json={
            "model": "demo/echo", "messages": [{"role": "user", "content": "Local only"}],
        })
        assert local.json()["model"] == "demo/echo" and not seen
        fallback = send(0, True).text
        assert "demo/echo" in fallback and f'"fallback_from":"{DEMO_GEMINI}"' in fallback
        assert len(seen) == 1
        result = send(0).json()
        assert result["model"] == DEMO_GEMINI and result["usage"]["total_tokens"] == 13
        assert send(0).json()["model"] == DEMO_GEMINI and len(seen) == 2
        assert "Sample answer" in send(1, True).text
        for i in range(2, 9):
            assert send(i).json()["gateway"]["provider"] == "google"
        assert len(seen) == 10
        headers = _login(client, "admin")
        assert send(10).json()["gateway"]["fallback_from"] == DEMO_GEMINI
        client.headers["X-Demo-Visitor"] = "browser-B"
        headers = _login(client, "user")
        os.environ["DEMO_GEMINI_DAILY_LIMIT"] = "10"
        assert send(11).json()["model"] == "demo/echo"
        assert len(seen) == 10


if __name__ == "__main__":
    if "gemini" in sys.argv:
        _check_gemini()
    else:
        _check_demo()
