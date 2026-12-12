"""Endpoint behaviour: auth basics, usage meter, admin CRUD, templates, analytics, audit."""
from conftest import USER
from rate_limiter import record_usage

# ─── Auth ────────────────────────────────────────────────────────────────────

def test_login_success(client):
    r = client.post("/token", data={"username": USER[0], "password": USER[1]})
    assert r.status_code == 200
    assert "access_token" in r.json()


def test_login_failure(client):
    r = client.post("/token", data={"username": USER[0], "password": "wrong"})
    assert r.status_code == 401


def test_read_users_me(client, user_h):
    r = client.get("/users/me/", headers=user_h)
    assert r.status_code == 200
    assert r.json()["username"] == "user"


def test_protected_endpoints_require_auth(client):
    assert client.get("/users/me/").status_code == 401
    assert client.post("/prompt", json={"prompt": "hi"}).status_code == 401


# ─── Health ──────────────────────────────────────────────────────────────────

def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "healthy"


def test_root(client):
    assert "AI Gateway" in client.get("/").json()["message"]


# ─── Own usage ───────────────────────────────────────────────────────────────

def _create_limit(client, admin_h, **rule) -> int:
    r = client.post("/admin/rate-limits", headers=admin_h, json=rule)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _my_limit(client, user_h, limit_id: int) -> dict:
    r = client.get("/users/me/usage", headers=user_h)
    assert r.status_code == 200
    return next(lim for lim in r.json()["limits"] if lim["id"] == limit_id)


def test_my_usage_open_to_regular_users(client, user_h):
    data = client.get("/users/me/usage", headers=user_h).json()
    assert {"percent", "limits", "today", "all_time"} <= data.keys()
    assert {"requests", "tokens", "cost_usd"} <= data["today"].keys()


def test_my_usage_matches_enforced_user_limit(client, admin_h, user_h):
    limit_id = _create_limit(client, admin_h, scope="user", target="user", window="day",
                             max_tokens=1000, max_requests=4)
    record_usage("user", 300)
    record_usage("user", 300)
    record_usage("admin", 500)  # another user's traffic must not count
    lim = _my_limit(client, user_h, limit_id)
    assert (lim["used_tokens"], lim["used_requests"]) == (600, 2)
    assert lim["percent"] == 60.0


def test_my_usage_shows_shared_pool_and_own_share(client, admin_h, user_h):
    limit_id = _create_limit(client, admin_h, scope="global", window="day", max_tokens=1000)
    record_usage("admin", 200)
    record_usage("user", 100)
    lim = _my_limit(client, user_h, limit_id)
    assert (lim["used_tokens"], lim["own_tokens"]) == (300, 100)
    assert lim["percent"] == 30.0


# ─── Users ───────────────────────────────────────────────────────────────────

def test_create_and_update_user(client, admin_h):
    r = client.post("/users", headers=admin_h, json={
        "username": "carol", "password": "carol-pass-1", "role": "user", "department": "sales"})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    assert client.post("/users", headers=admin_h, json={
        "username": "carol", "password": "carol-pass-1"}).status_code == 400

    r = client.patch(f"/users/{uid}", headers=admin_h, json={"role": "admin", "department": "ops"})
    assert r.status_code == 200
    assert (r.json()["role"], r.json()["department"]) == ("admin", "ops")


def test_admin_cannot_disable_self(client, admin_h):
    me = client.get("/users/me/", headers=admin_h).json()
    r = client.patch(f"/users/{me['id']}", headers=admin_h, json={"disabled": True})
    assert r.status_code == 400


def test_create_user_as_regular_user(client, user_h):
    r = client.post("/users", headers=user_h, json={"username": "hacker", "password": "hack-hack-1"})
    assert r.status_code == 403


# ─── Policy / limits / guardrails CRUD ───────────────────────────────────────

def test_policy_crud(client, admin_h):
    r = client.post("/admin/policies", headers=admin_h, json={
        "effect": "deny", "resource": "prompt", "action": "create", "target_role": "test_role"})
    assert r.status_code == 200
    pid = r.json()["id"]
    assert any(p["id"] == pid for p in client.get("/admin/policies", headers=admin_h).json())
    r = client.put(f"/admin/policies/{pid}", headers=admin_h, json={
        "effect": "deny", "resource": "prompt", "action": "create", "target_role": "x", "is_active": False})
    assert r.json()["is_active"] is False
    assert client.delete(f"/admin/policies/{pid}", headers=admin_h).status_code == 200
    assert client.post("/admin/policies", headers=admin_h, json={"effect": "maybe"}).status_code == 400


def test_rate_limit_crud_and_validation(client, admin_h):
    lid = _create_limit(client, admin_h, scope="user", target="testuser", window="hour",
                        max_tokens=100000, max_requests=100)
    r = client.put(f"/admin/rate-limits/{lid}", headers=admin_h, json={
        "scope": "user", "target": "testuser", "window": "day", "max_requests": 5, "is_active": False})
    assert (r.json()["window"], r.json()["is_active"]) == ("day", False)
    assert client.delete(f"/admin/rate-limits/{lid}", headers=admin_h).status_code == 200
    bad = client.post("/admin/rate-limits", headers=admin_h, json={"scope": "user", "window": "hour",
                                                                   "max_requests": 1})
    assert bad.status_code == 400  # target required
    bad = client.post("/admin/rate-limits", headers=admin_h, json={"scope": "global", "window": "week",
                                                                   "max_requests": 1})
    assert bad.status_code == 400


def test_guardrail_crud_validation_and_test_box(client, admin_h):
    r = client.post("/admin/guardrails", headers=admin_h, json={
        "name": "Max length", "stage": "pre", "check_type": "max_length",
        "config_json": '{"max_characters": 5000}', "action": "block"})
    assert r.status_code == 200
    gid = r.json()["id"]
    r = client.put(f"/admin/guardrails/{gid}", headers=admin_h, json={
        "name": "Max length", "stage": "pre", "check_type": "max_length",
        "config_json": '{"max_characters": 10}', "action": "warn", "is_active": False})
    assert (r.json()["action"], r.json()["is_active"]) == ("warn", False)
    assert client.delete(f"/admin/guardrails/{gid}", headers=admin_h).status_code == 200

    bad = client.post("/admin/guardrails", headers=admin_h, json={
        "name": "x", "stage": "pre", "check_type": "regex_filter", "config_json": '{"patterns": ["("]}'})
    assert bad.status_code == 400
    bad = client.post("/admin/guardrails", headers=admin_h, json={
        "name": "x", "stage": "pre", "check_type": "max_length", "action": "redact"})
    assert bad.status_code == 400

    r = client.post("/admin/guardrails/test", headers=admin_h, json={
        "check_type": "prohibited_topics", "config_json": '{"topics": ["password"]}',
        "action": "redact", "text": "my Password is hunter2"})
    assert r.json() == {"outcome": "redacted", "message": "Prohibited topic detected: 'password'",
                        "text": "my [REDACTED] is hunter2"}


# ─── Templates ───────────────────────────────────────────────────────────────

def test_template_crud(client, admin_h, user_h):
    r = client.post("/templates", headers=admin_h, json={
        "name": "Summarizer", "template_text": "Summarize the following: {{text}}"})
    assert r.status_code == 200
    tid = r.json()["id"]
    assert client.get("/templates", headers=user_h).status_code == 200
    r = client.post(f"/templates/{tid}/render", headers=user_h, json={"text": "Hello world!"})
    assert "Hello world!" in r.json()["rendered"]
    assert client.delete(f"/templates/{tid}", headers=admin_h).status_code == 200


# ─── Analytics / audit / config ──────────────────────────────────────────────

def test_analytics_endpoints(client, admin_h, user_h):
    client.post("/prompt", headers=user_h, json={"prompt": "hello there"})
    data = client.get("/analytics/summary", headers=admin_h).json()
    assert data["total_requests"] == 1 and "model_usage" in data
    rows = client.get("/analytics/requests", headers=admin_h).json()
    assert rows["total"] == 1 and rows["items"][0]["status"] == "ok"
    assert client.get("/analytics/users", headers=admin_h).status_code == 200


def test_overview_pipeline_counts(client, admin_h, user_h):
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "No passwords", "stage": "pre", "check_type": "prohibited_topics",
        "config_json": '{"topics": ["password"]}'})
    client.post("/admin/rate-limits", headers=admin_h, json={
        "scope": "user", "target": "user", "window": "hour", "max_requests": 3})
    client.post("/prompt", headers=user_h, json={"prompt": "Email jane@example.com"})
    client.post("/prompt", headers=user_h, json={"prompt": "Email jane@example.com"})  # cache hit
    client.post("/prompt", headers=user_h, json={"prompt": "the password"})  # blocked
    client.post("/prompt", headers=user_h, json={"prompt": "over the limit"})  # 429

    data = client.get("/analytics/overview?range=24h", headers=admin_h).json()
    p = data["pipeline"]
    assert p["auth"] == {"passed": 4, "blocked": 0}
    assert p["budget"] == {"passed": 3, "blocked": 1}
    assert (p["guardrails"]["passed"], p["guardrails"]["blocked"]) == (2, 1)
    assert (p["pii"]["masked"], p["pii"]["entities"]) == (2, 2)
    assert (p["cache"]["hits"], p["cache"]["hit_rate"]) == (1, 50.0)
    assert p["provider"]["calls"] == 1 and p["provider"]["p95_ms"] is not None
    assert len(data["series"]) == 24 and sum(b["requests"] for b in data["series"]) == 4
    assert data["month"]["budget_usd"] is None or data["month"]["budget_usd"] >= 0
    assert len(data["recent"]) == 4
    assert client.get("/analytics/overview?range=1y", headers=admin_h).status_code == 400


def test_requests_explorer_filters_detail_and_csv(client, admin_h, user_h, userb_h):
    for text in ("alpha one", "beta two", "Email jane@example.com"):
        client.post("/prompt", headers=user_h, json={"prompt": text})
    client.post("/prompt", headers=userb_h, json={"prompt": "userb private"})

    page = client.get("/analytics/requests?page=1&page_size=2", headers=admin_h).json()
    assert (page["total"], len(page["items"])) == (4, 2)
    assert client.get("/analytics/requests?q=beta", headers=admin_h).json()["total"] == 1
    assert client.get("/analytics/requests?pii=yes", headers=admin_h).json()["total"] == 1
    assert client.get("/analytics/requests?user=userb", headers=admin_h).json()["total"] == 1
    assert client.get("/analytics/requests?status=error", headers=admin_h).json()["total"] == 0
    today = page["items"][0]["created_at"][:10]
    assert client.get(f"/analytics/requests?date_from={today}&date_to={today}",
                      headers=admin_h).json()["total"] == 4

    own = client.get("/analytics/requests", headers=user_h).json()
    assert own["total"] == 3  # regular users only see their own requests

    rid = client.get("/analytics/requests?pii=yes", headers=admin_h).json()["items"][0]["request_id"]
    detail = client.get(f"/analytics/requests/{rid}", headers=admin_h).json()
    assert detail["messages"][0]["content"] == "Email <EMAIL_1>"
    assert [s["stage"] for s in detail["trace"]][:2] == ["auth", "budget"]
    assert client.get(f"/analytics/requests/{rid}", headers=userb_h).status_code == 404

    csv_text = client.get("/analytics/requests.csv?pii=yes", headers=admin_h).text
    assert csv_text.splitlines()[0].startswith("created_at,request_id")
    assert "EMAIL_ADDRESS:1" in csv_text and "jane@" not in csv_text

    filters = client.get("/analytics/filters", headers=admin_h).json()
    assert "fake-model" in filters["models"] and "userb" in filters["users"]


def test_audit_logs_admin_only(client, admin_h, user_h):
    assert client.get("/audit_logs", headers=admin_h).status_code == 200
    assert client.get("/audit_logs", headers=user_h).status_code == 403


def test_gateway_config(client, admin_h):
    data = client.get("/gateway/config", headers=admin_h).json()
    assert "fake" in data["providers"] and "fallbacks" in data["routing"]
