"""SEC-1…SEC-10: PII never stored, cache scoping, secrets, setup, throttling, CORS, endpoints."""
import logging
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from sqlmodel import select

from auth import get_user
from conftest import ADMIN, USER, all_stored_text
from database import AuditLog, Prompt, Role, get_session
from database import User as DBUser

REPO = Path(__file__).resolve().parent.parent
EMAIL_A = "jane.doe@example.com"
EMAIL_B = "bob.stone@corp.io"
PHONE = "+1 415-555-0132"


def _prompt(client, headers, text, **extra):
    return client.post("/prompt", headers=headers, json={"prompt": text, **extra})


# SEC-1
def test_audit_log_records_entity_types_not_values(client, user_h):
    r = _prompt(client, user_h, f"Please email {EMAIL_A} about the invoice")
    assert r.status_code == 200, r.text
    session = get_session()
    rows = session.exec(select(AuditLog).where(AuditLog.action == "create_prompt")).all()
    session.close()
    assert rows and "EMAIL_ADDRESS:1" in rows[-1].details
    assert all(EMAIL_A not in (r.details or "") + (r.masked_prompt or "") for r in rows)


# SEC-2 / SEC-3
def test_two_emails_get_numbered_placeholders_and_are_restored(client, user_h):
    r = _prompt(client, user_h, f"Forward {EMAIL_A} to {EMAIL_B}, then reply to {EMAIL_A}.")
    body = r.json()
    assert body["masked_prompt"] == "Forward <EMAIL_1> to <EMAIL_2>, then reply to <EMAIL_1>."
    assert body["llm_response"] == f"Echo: Forward {EMAIL_A} to {EMAIL_B}, then reply to {EMAIL_A}."
    assert body["pii_entities"] == {"EMAIL_ADDRESS": 2}
    assert r.headers["X-Gateway-Masked"] == "2"

    session = get_session()
    row = session.exec(select(Prompt)).one()
    session.close()
    assert row.llm_response == "Echo: Forward <EMAIL_1> to <EMAIL_2>, then reply to <EMAIL_1>."
    assert row.pii_entities == "EMAIL_ADDRESS:2"


def test_provider_only_sees_masked_text(client, user_h):
    from conftest import FAKES
    _prompt(client, user_h, f"Call me at {PHONE} or mail {EMAIL_A}")
    sent = FAKES["fake"].behavior.last_messages[-1][1]
    assert PHONE not in sent and EMAIL_A not in sent
    assert "<PHONE_1>" in sent and "<EMAIL_1>" in sent


def test_no_global_mapping_file_is_written(client, user_h):
    before = {p: p.stat().st_mtime for p in REPO.glob("*.json")}
    _prompt(client, user_h, f"My email is {EMAIL_A}")
    after = {p: p.stat().st_mtime for p in REPO.glob("*.json")}
    assert before == after


def test_no_original_pii_in_any_store(client, user_h, admin_h, caplog):
    caplog.set_level(logging.DEBUG)
    text = f"I'm reachable at {EMAIL_A} and {PHONE}"
    assert _prompt(client, user_h, text).status_code == 200
    assert _prompt(client, user_h, text).json()["cache_hit"] is True
    client.post("/admin/guardrails", headers=admin_h, json={
        "name": "No secrets", "stage": "pre", "check_type": "prohibited_topics",
        "config_json": '{"topics": ["secret"]}'})
    assert _prompt(client, user_h, f"secret: {EMAIL_A}").status_code == 422
    stored = all_stored_text()
    logs = caplog.text
    for value in (EMAIL_A, PHONE, "415-555-0132"):
        assert value not in stored
        assert value not in logs


def test_restore_can_be_disabled(client, user_h, tmp_path, monkeypatch):
    cfg = Path(os.environ["GATEWAY_CONFIG_PATH"]).read_text().replace("restore_pii: true", "restore_pii: false")
    path = tmp_path / "cfg.yaml"
    path.write_text(cfg)
    monkeypatch.setenv("GATEWAY_CONFIG_PATH", str(path))
    body = _prompt(client, user_h, f"Mail {EMAIL_A}").json()
    assert body["llm_response"] == "Echo: Mail <EMAIL_1>"


# SEC-4
def test_cache_is_scoped_per_user(client, user_h, userb_h):
    from conftest import FAKES
    a1 = _prompt(client, user_h, "What is the capital of France?")
    a2 = _prompt(client, user_h, "What is the capital of France?")
    assert (a1.json()["cache_hit"], a2.json()["cache_hit"]) == (False, True)
    assert a2.headers["X-Gateway-Cache"] == "hit"
    b = _prompt(client, userb_h, "What is the capital of France?")
    assert b.json()["cache_hit"] is False
    assert FAKES["fake"].behavior.calls == 2


def test_cache_hit_restores_with_current_requests_values(client, user_h):
    _prompt(client, user_h, f"Write to {EMAIL_A}")
    hit = _prompt(client, user_h, f"Write to {EMAIL_B}").json()
    assert hit["cache_hit"] is True
    assert hit["llm_response"] == f"Echo: Write to {EMAIL_B}"


# SEC-5
def _import_config(env_overrides: dict) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("JWT_SECRET_KEY", "DEMO_MODE")}
    env.update(env_overrides)
    return subprocess.run([sys.executable, "-c", "import config; print('ok')"], cwd=REPO, env=env,
                          capture_output=True, text=True, timeout=60)


def test_jwt_secret_required_outside_demo_mode():
    result = _import_config({"JWT_SECRET_KEY": "", "DEMO_MODE": "false"})
    assert result.returncode != 0
    assert "JWT_SECRET_KEY is not set" in result.stderr


def test_demo_mode_generates_a_secret():
    result = _import_config({"JWT_SECRET_KEY": "", "DEMO_MODE": "true"})
    assert result.returncode == 0 and "ok" in result.stdout


# SEC-6
def test_no_default_accounts_outside_demo():
    assert get_user("demo-admin") is None
    assert get_user("admin") is None or get_user("admin").username == ADMIN[0]


def test_setup_flow_creates_first_admin_once(client):
    session = get_session()
    admin_role = session.exec(select(Role).where(Role.name == "admin")).one()
    user_role = session.exec(select(Role).where(Role.name == "user")).one()
    admins = session.exec(select(DBUser).where(DBUser.role_id == admin_role.id)).all()
    for admin in admins:
        admin.role_id = user_role.id
        session.add(admin)
    session.commit()
    try:
        assert client.get("/setup/status").json() == {"needs_setup": True, "demo_mode": False}
        r = client.post("/setup", json={"username": "founder", "password": "short"})
        assert r.status_code == 422  # password too short
        r = client.post("/setup", json={"username": "founder", "password": "founder-pass-1"})
        assert r.status_code == 200
        me = client.get("/users/me/", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
        assert me.json()["role"] == "admin"
        assert client.get("/setup/status").json()["needs_setup"] is False
        assert client.post("/setup", json={"username": "evil", "password": "evil-pass-12"}).status_code == 409

        # a disabled admin still counts: disabling every admin must not reopen unauthenticated setup
        founder = session.exec(select(DBUser).where(DBUser.username == "founder")).one()
        founder.disabled = True
        session.add(founder)
        session.commit()
        assert client.get("/setup/status").json()["needs_setup"] is False
        assert client.post("/setup", json={"username": "evil", "password": "evil-pass-12"}).status_code == 409
    finally:
        for admin in admins:
            admin.role_id = admin_role.id
            session.add(admin)
        founder = session.exec(select(DBUser).where(DBUser.username == "founder")).first()
        if founder:
            session.delete(founder)
        session.commit()
        session.close()


def test_login_throttle_forgets_idle_usernames():
    from auth import LoginThrottle
    throttle = LoginThrottle()
    for i in range(50):
        assert throttle.retry_after(f"nobody-{i}", "1.2.3.4") == 0
    assert len(throttle._failures) == 0


# SEC-7
def test_login_throttled_after_five_failures(client):
    for _ in range(5):
        assert client.post("/token", data={"username": USER[0], "password": "nope"}).status_code == 401
    r = client.post("/token", data={"username": USER[0], "password": USER[1]})
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0
    # other usernames from the same IP are unaffected
    assert client.post("/token", data={"username": ADMIN[0], "password": ADMIN[1]}).status_code == 200


def test_disabled_user_rejected_at_login_and_with_existing_token(client, admin_h):
    r = client.post("/users", headers=admin_h, json={"username": "dora", "password": "dora-pass-12"})
    uid = r.json()["id"]
    token = client.post("/token", data={"username": "dora", "password": "dora-pass-12"}).json()["access_token"]
    client.patch(f"/users/{uid}", headers=admin_h, json={"disabled": True})
    assert client.post("/token", data={"username": "dora", "password": "dora-pass-12"}).status_code == 403
    assert client.get("/users/me/", headers={"Authorization": f"Bearer {token}"}).status_code == 401


# SEC-8
def test_cors_allow_list(client):
    ok = client.options("/health", headers={"Origin": "http://localhost:3100",
                                            "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3100"
    assert ok.headers.get("access-control-allow-credentials") is None
    bad = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


# SEC-9
def test_admin_prompt_removed(client, admin_h):
    assert client.post("/admin/prompt", headers=admin_h, json={"prompt": "x"}).status_code in (404, 405)


# SEC-10
def test_ready_returns_status_only(client):
    assert client.get("/ready").json() == {"status": "ready"}
    with patch("main.get_session", side_effect=RuntimeError("secret path /var/db")):
        r = client.get("/ready")
    assert r.status_code == 503 and r.json() == {"status": "not ready"}


def test_provider_key_list_shows_last_four_only(client, admin_h):
    secret = "sk-test-abcdefghijklmnop-WXYZ"
    assert client.post("/admin/provider-keys", headers=admin_h, json={
        "provider": "keyed", "key_name": "ci", "api_key": secret}).status_code == 200
    rows = client.get("/admin/provider-keys", headers=admin_h).json()
    assert rows[-1]["key_preview"] == "…WXYZ"
    assert secret not in all_stored_text()
