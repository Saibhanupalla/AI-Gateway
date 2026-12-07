"""
Tests for AI Gateway API endpoints.
"""
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import PII
from main import app

client = TestClient(app)


def get_token(username: str, password: str) -> dict:
    response = client.post("/token", data={"username": username, "password": password})
    return response.json()


def auth_header(username: str = "admin", password: str = "admin123") -> dict:
    token = get_token(username, password)
    return {"Authorization": f"Bearer {token['access_token']}"}


# ─── Auth ────────────────────────────────────────────────────────────────────

def test_login_success():
    response = client.post("/token", data={"username": "admin", "password": "admin123"})
    assert response.status_code == 200
    assert "access_token" in response.json()


def test_login_failure():
    response = client.post("/token", data={"username": "admin", "password": "wrongpassword"})
    assert response.status_code == 401


def test_read_users_me():
    response = client.get("/users/me/", headers=auth_header("user", "user123"))
    assert response.status_code == 200
    assert response.json()["username"] == "user"


# ─── Own usage ───────────────────────────────────────────────────────────────

def _create_limit(**rule) -> int:
    response = client.post("/admin/rate-limits", headers=auth_header(), json=rule)
    assert response.status_code == 200
    return response.json()["id"]


def _drop_limit(limit_id: int) -> None:
    from sqlmodel import select
    from database import RateLimitUsage, get_session

    session = get_session()
    for row in session.exec(select(RateLimitUsage).where(RateLimitUsage.rate_limit_id == limit_id)).all():
        session.delete(row)
    session.commit()
    session.close()
    client.delete(f"/admin/rate-limits/{limit_id}", headers=auth_header())


def _my_limit(limit_id: int) -> dict:
    response = client.get("/users/me/usage", headers=auth_header("user", "user123"))
    assert response.status_code == 200
    return next(lim for lim in response.json()["limits"] if lim["id"] == limit_id)


def test_my_usage_open_to_regular_users():
    response = client.get("/users/me/usage", headers=auth_header("user", "user123"))
    assert response.status_code == 200
    data = response.json()
    assert {"percent", "limits", "today", "all_time"} <= data.keys()
    assert {"requests", "tokens", "cost_usd"} <= data["today"].keys()


def test_my_usage_requires_auth():
    assert client.get("/users/me/usage").status_code == 401


def test_my_usage_matches_enforced_user_limit():
    from rate_limiter import record_usage

    limit_id = _create_limit(scope="user", target="user", window="day", max_tokens=1000, max_requests=4)
    try:
        record_usage("user", 300)
        record_usage("user", 300)
        record_usage("admin", 500)  # another user's traffic must not count
        lim = _my_limit(limit_id)
        assert (lim["used_tokens"], lim["used_requests"]) == (600, 2)
        assert lim["percent"] == 60.0  # tokens 60% is fuller than requests 50%
        overall = client.get("/users/me/usage", headers=auth_header("user", "user123")).json()
        assert overall["percent"] >= 60.0
    finally:
        _drop_limit(limit_id)


def test_my_usage_shows_shared_pool_and_own_share():
    from rate_limiter import record_usage

    limit_id = _create_limit(scope="global", window="day", max_tokens=1000)
    try:
        record_usage("admin", 200)
        record_usage("user", 100)
        lim = _my_limit(limit_id)
        assert (lim["used_tokens"], lim["own_tokens"]) == (300, 100)
        assert lim["percent"] == 30.0
    finally:
        _drop_limit(limit_id)


# ─── Health ──────────────────────────────────────────────────────────────────

def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_readiness():
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_root():
    response = client.get("/")
    assert response.status_code == 200
    assert "AI Gateway" in response.json()["message"]


# ─── Prompt (without real LLM key — expects error response) ─────────────────

def test_create_prompt_without_auth():
    response = client.post("/prompt", json={"prompt": "test prompt"})
    assert response.status_code == 401


def test_create_prompt_with_auth():
    """With auth but likely no valid API key, we get a response with gateway error."""
    response = client.post(
        "/prompt",
        headers=auth_header("user", "user123"),
        json={"prompt": "Hello, what is 2+2?"}
    )
    assert response.status_code == 200
    data = response.json()
    # Should have the enterprise response structure
    assert "masked_prompt" in data
    assert "llm_response" in data
    assert "model" in data
    assert "provider" in data
    assert "tokens_used" in data
    assert "cost_usd" in data
    assert "cache_hit" in data
    assert "latency_ms" in data


# ─── PII Masking ─────────────────────────────────────────────────────────────

def test_prompt_fails_closed_when_pii_masking_errors():
    """If Presidio raises, the request is rejected and nothing reaches cache or provider."""
    headers = auth_header("user", "user123")
    with patch("PII.anonymize_text", side_effect=RuntimeError("presidio down")), \
         patch("main.get_cached_response") as mock_cache, \
         patch("main.route_request") as mock_route:
        response = client.post(
            "/prompt",
            headers=headers,
            json={"prompt": "My email is jane@example.com"}
        )
    assert response.status_code == 503
    assert "PII masking" in response.json()["detail"]
    mock_cache.assert_not_called()
    mock_route.assert_not_called()


def test_presidio_engines_built_once(monkeypatch):
    """anonymize_text reuses one AnalyzerEngine/AnonymizerEngine across calls."""
    analyzer_cls = MagicMock()
    analyzer_cls.return_value.analyze.return_value = []
    anonymizer_cls = MagicMock()
    anonymizer_cls.return_value.anonymize.side_effect = (
        lambda text, analyzer_results, operators: MagicMock(text=text, items=[])
    )
    monkeypatch.setattr(PII, "AnalyzerEngine", analyzer_cls)
    monkeypatch.setattr(PII, "AnonymizerEngine", anonymizer_cls)
    monkeypatch.setattr(PII, "_engines", None)

    for text in ("first", "second", "third"):
        masked, _ = PII.anonymize_text(text)
        assert masked == text

    assert analyzer_cls.call_count == 1
    assert anonymizer_cls.call_count == 1
    assert analyzer_cls.return_value.analyze.call_count == 3


# ─── Admin Prompt ────────────────────────────────────────────────────────────

def test_admin_prompt_with_user():
    """Regular users should not access admin prompt."""
    response = client.post(
        "/admin/prompt",
        headers=auth_header("user", "user123"),
        json={"prompt": "admin test"}
    )
    assert response.status_code == 403


# ─── Users CRUD ──────────────────────────────────────────────────────────────

def test_create_user_as_admin():
    response = client.post(
        "/users",
        headers=auth_header(),
        json={
            "username": "testuser_pytest",
            "password": "testpass",
            "full_name": "Test User",
            "email": "test@example.com",
            "role": "user",
        }
    )
    # May already exist from previous test runs
    assert response.status_code in (200, 400)


def test_create_user_as_regular_user():
    """Regular users should not create other users."""
    response = client.post(
        "/users",
        headers=auth_header("user", "user123"),
        json={"username": "hacker", "password": "hack"}
    )
    assert response.status_code == 403


# ─── Policy CRUD ─────────────────────────────────────────────────────────────

def test_policy_crud():
    headers = auth_header()

    # Create
    response = client.post("/admin/policies", headers=headers, json={
        "effect": "deny", "resource": "prompt", "action": "create",
        "target_role": "test_role"
    })
    assert response.status_code == 200
    policy_id = response.json()["id"]

    # List
    response = client.get("/admin/policies", headers=headers)
    assert response.status_code == 200
    assert any(p["id"] == policy_id for p in response.json())

    # Delete
    response = client.delete(f"/admin/policies/{policy_id}", headers=headers)
    assert response.status_code == 200


# ─── Rate Limit CRUD ─────────────────────────────────────────────────────────

def test_rate_limit_crud():
    headers = auth_header()

    response = client.post("/admin/rate-limits", headers=headers, json={
        "scope": "user", "target": "testuser", "window": "hour",
        "max_tokens": 100000, "max_requests": 100
    })
    assert response.status_code == 200
    limit_id = response.json()["id"]

    response = client.get("/admin/rate-limits", headers=headers)
    assert response.status_code == 200

    response = client.delete(f"/admin/rate-limits/{limit_id}", headers=headers)
    assert response.status_code == 200


# ─── Guardrails CRUD ─────────────────────────────────────────────────────────

def test_guardrail_crud():
    headers = auth_header()

    response = client.post("/admin/guardrails", headers=headers, json={
        "name": "Test max length",
        "stage": "pre",
        "check_type": "max_length",
        "config_json": '{"max_characters": 5000}',
        "action": "block"
    })
    assert response.status_code == 200
    gr_id = response.json()["id"]

    response = client.get("/admin/guardrails", headers=headers)
    assert response.status_code == 200

    response = client.delete(f"/admin/guardrails/{gr_id}", headers=headers)
    assert response.status_code == 200


# ─── Templates CRUD ──────────────────────────────────────────────────────────

def test_template_crud():
    headers = auth_header()

    # Create
    response = client.post("/templates", headers=headers, json={
        "name": "Test Summarizer",
        "template_text": "Summarize the following: {{text}}",
        "model_hint": "gpt-4o-mini",
        "description": "A test summarization template"
    })
    assert response.status_code == 200
    template_id = response.json()["id"]

    # List
    response = client.get("/templates", headers=auth_header("user", "user123"))
    assert response.status_code == 200

    # Render
    response = client.post(
        f"/templates/{template_id}/render",
        headers=auth_header("user", "user123"),
        json={"text": "Hello world!"}
    )
    assert response.status_code == 200
    assert "Hello world!" in response.json()["rendered"]

    # Delete (soft)
    response = client.delete(f"/templates/{template_id}", headers=headers)
    assert response.status_code == 200


# ─── Analytics ───────────────────────────────────────────────────────────────

def test_analytics_summary():
    response = client.get("/analytics/summary", headers=auth_header())
    assert response.status_code == 200
    data = response.json()
    assert "total_requests" in data
    assert "total_cost_usd" in data
    assert "model_usage" in data


def test_analytics_requests():
    response = client.get("/analytics/requests?limit=10", headers=auth_header())
    assert response.status_code == 200


def test_analytics_users():
    response = client.get("/analytics/users", headers=auth_header())
    assert response.status_code == 200


# ─── Audit Logs ──────────────────────────────────────────────────────────────

def test_audit_logs():
    response = client.get("/audit_logs", headers=auth_header())
    assert response.status_code == 200


def test_audit_logs_requires_admin():
    response = client.get("/audit_logs", headers=auth_header("user", "user123"))
    assert response.status_code == 403


# ─── Gateway Config ──────────────────────────────────────────────────────────

def test_gateway_config():
    response = client.get("/gateway/config", headers=auth_header())
    assert response.status_code == 200
    data = response.json()
    assert "providers" in data
    assert "routing" in data