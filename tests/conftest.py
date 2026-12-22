"""
Test setup: an isolated temporary database, a test gateway config, fake providers and blank
provider keys. Environment is set before any gateway module is imported.
"""
import asyncio
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, List, Optional

_TMP = tempfile.mkdtemp(prefix="ai-gateway-tests-")
os.environ.update({
    "PYTHON_DOTENV_DISABLED": "1",
    "DATABASE_URL": f"sqlite:///{_TMP}/test.db",
    "JWT_SECRET_KEY": "test-secret-not-used-anywhere-else",
    "GATEWAY_CONFIG_PATH": str(Path(__file__).parent / "gateway_test.yaml"),
    "PII_SPACY_MODEL": os.environ.get("PII_SPACY_MODEL", "en_core_web_sm"),
    "DEMO_MODE": "false",
    "CORS_ORIGINS": "http://localhost:3100,https://demo.example.com",
    "OPENAI_API_KEY": "",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "GROQ_API_KEY": "",
    "ENCRYPTION_KEY": "",
})
os.environ.pop("TEST_UNSET_PROVIDER_KEY", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import select  # noqa: E402

from providers import (  # noqa: E402
    CallOptions,
    LLMMessage,
    LLMProvider,
    LLMResponse,
    StreamChunk,
    register_provider,
)


@dataclass
class Behavior:
    reply: Optional[str] = None   # None = echo the last user message
    fail_times: int = 0           # raise on the first N calls
    delay: float = 0.0
    input_tokens: Optional[int] = 10
    output_tokens: Optional[int] = 5
    calls: int = 0
    last_messages: Optional[list] = None
    chunk_size: int = 3


class FakeProvider(LLMProvider):
    def __init__(self, type_: str):
        self.type = type_
        self.behavior = Behavior()

    def _text(self, messages: List[LLMMessage]) -> str:
        b = self.behavior
        b.calls += 1
        b.last_messages = [(m.role, m.content) for m in messages]
        if b.calls <= b.fail_times:
            raise RuntimeError("fake provider failure")
        if b.reply is not None:
            return b.reply
        users = [m.content for m in messages if m.role == "user"]
        return "Echo: " + (users[-1] if users else "")

    async def complete(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> LLMResponse:
        if self.behavior.delay:
            await asyncio.sleep(self.behavior.delay)
        text = self._text(messages)
        return LLMResponse(content=text, model=model, provider=self.type,
                           input_tokens=self.behavior.input_tokens, output_tokens=self.behavior.output_tokens)

    async def stream(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> AsyncIterator[StreamChunk]:
        if self.behavior.delay:
            await asyncio.sleep(self.behavior.delay)
        text = self._text(messages)
        n = self.behavior.chunk_size
        for i in range(0, len(text), n):
            yield StreamChunk(delta=text[i:i + n])
        yield StreamChunk(input_tokens=self.behavior.input_tokens, output_tokens=self.behavior.output_tokens)


FAKES = {"fake": FakeProvider("fake"), "fake2": FakeProvider("fake2")}
for _p in FAKES.values():
    register_provider(_p)

import main  # noqa: E402
from auth import create_user_in_db, get_user, login_throttle  # noqa: E402
from database import (  # noqa: E402
    DATABASE_URL,
    AuditLog,
    CacheEntry,
    Guardrail,
    PolicyRule,
    Prompt,
    RateLimit,
    RateLimitUsage,
    get_session,
)
from router import circuit_breaker  # noqa: E402

assert _TMP in DATABASE_URL, "tests must never use the real database"

ADMIN = ("admin", "admin-pass-123")
USER = ("user", "user-pass-123")
USER_B = ("userb", "userb-pass-123")


@pytest.fixture(scope="session", autouse=True)
def _accounts():
    for (name, pw), role in ((ADMIN, "admin"), (USER, "user"), (USER_B, "user")):
        if get_user(name) is None:
            create_user_in_db(name, pw, name.title(), None, role, "eng" if role == "user" else None)
    yield


@pytest.fixture(autouse=True)
def _clean_state():
    """Every test starts with no rules, cache or traffic and well-behaved fake providers."""
    session = get_session()
    for model in (RateLimitUsage, RateLimit, Guardrail, PolicyRule, CacheEntry, Prompt, AuditLog):
        for row in session.exec(select(model)).all():
            session.delete(row)
    session.commit()
    session.close()
    for fake in FAKES.values():
        fake.behavior = Behavior()
    circuit_breaker.reset()
    login_throttle.reset()
    yield


@pytest.fixture
def client():
    return TestClient(main.app)


_tokens: dict = {}


def token_for(client, creds) -> str:
    if creds not in _tokens:
        r = client.post("/token", data={"username": creds[0], "password": creds[1]})
        assert r.status_code == 200, r.text
        _tokens[creds] = r.json()["access_token"]
    return _tokens[creds]


@pytest.fixture
def admin_h(client):
    return {"Authorization": f"Bearer {token_for(client, ADMIN)}"}


@pytest.fixture
def user_h(client):
    return {"Authorization": f"Bearer {token_for(client, USER)}"}


@pytest.fixture
def userb_h(client):
    return {"Authorization": f"Bearer {token_for(client, USER_B)}"}


def all_stored_text() -> str:
    """Every column of every row in the database, as one string (for 'no PII stored' checks)."""
    from sqlalchemy import inspect, text

    from database import engine
    out = []
    with engine.connect() as conn:
        for table in inspect(conn).get_table_names():
            for row in conn.execute(text(f'SELECT * FROM "{table}"')):
                out.append(" ".join(str(v) for v in row))
    return "\n".join(out)
