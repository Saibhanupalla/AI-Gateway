"""
Database models and engine setup for the AI Gateway.

All SQLModel table definitions live here. `init_db()` creates missing tables and applies the
versioned column migrations in `MIGRATIONS` to databases created by older versions.
"""
from typing import Optional

from sqlalchemy import event, text
from sqlmodel import Field, Session, SQLModel, create_engine

from config import settings

# ─── Core Models ─────────────────────────────────────────────────────────────

class Role(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    full_name: Optional[str] = None
    email: Optional[str] = None
    hashed_password: str
    disabled: bool = False
    role_id: int = Field(foreign_key="role.id")
    department: Optional[str] = None
    created_at: Optional[str] = None


class Prompt(SQLModel, table=True):
    """One gateway request. Prompt and response text are always stored masked."""
    id: Optional[int] = Field(default=None, primary_key=True)
    if settings.demo_mode:
        demo_session: str = Field(index=True)
    request_id: Optional[str] = Field(default=None, index=True)
    user_id: Optional[int] = Field(default=None, foreign_key="user.id")
    api_key_id: Optional[int] = None
    source: Optional[str] = None  # 'prompt', 'v1', 'playground'
    prompt_text: str
    messages_json: Optional[str] = None
    created_at: Optional[str] = Field(default=None, index=True)
    llm_response: Optional[str] = None
    requested_model: Optional[str] = None
    model: Optional[str] = None
    provider: Optional[str] = None
    fallback_from: Optional[str] = None
    status: str = "ok"  # ok | error | blocked | rate_limited | denied
    error: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    tokens_used: Optional[int] = None
    cost_usd: Optional[float] = None
    cache_hit: bool = False
    latency_ms: Optional[int] = None
    pii_entities: Optional[str] = None  # "EMAIL_ADDRESS:2,PHONE_NUMBER:1" — types and counts only
    pii_count: int = 0
    trace_json: Optional[str] = None  # per-stage timing and decisions


class AuditLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, foreign_key="user.id")
    action: str
    timestamp: Optional[str] = None
    details: Optional[str] = None
    prompt_text: Optional[str] = None  # legacy column, no longer written
    masked_prompt: Optional[str] = None
    username: Optional[str] = None
    tokens_used: Optional[int] = None
    cost_usd: Optional[float] = None


# ─── Policy Engine ───────────────────────────────────────────────────────────

class PolicyRule(SQLModel, table=True):
    """Simple allow/deny rule for access control."""
    id: Optional[int] = Field(default=None, primary_key=True)
    effect: str  # 'allow' or 'deny'
    resource: Optional[str] = None
    action: Optional[str] = None
    target_role: Optional[str] = None
    target_department: Optional[str] = None
    is_active: bool = True
    created_at: Optional[str] = None


# ─── Rate Limiting ───────────────────────────────────────────────────────────

class RateLimit(SQLModel, table=True):
    """Rate limit rule. Scope can be 'user', 'department', 'key' or 'global'."""
    id: Optional[int] = Field(default=None, primary_key=True)
    scope: str
    target: Optional[str] = None  # username, department, or API key id (None for global)
    window: str = "hour"  # 'minute', 'hour', 'day'
    max_tokens: Optional[int] = None
    max_requests: Optional[int] = None
    is_active: bool = True
    created_at: Optional[str] = None


class RateLimitUsage(SQLModel, table=True):
    """One row per request per applicable rule; tokens are filled in when the request finishes."""
    id: Optional[int] = Field(default=None, primary_key=True)
    rate_limit_id: int = Field(foreign_key="ratelimit.id", index=True)
    username: str
    api_key_id: Optional[int] = None
    tokens_used: int = 0
    timestamp: Optional[str] = Field(default=None, index=True)


# ─── Response Cache ──────────────────────────────────────────────────────────

class CacheEntry(SQLModel, table=True):
    """Cached (masked) LLM responses keyed by hash(scope + model + params + masked messages)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    cache_key: str = Field(index=True, unique=True)
    model: str
    prompt_hash: str
    response_text: str
    tokens_used: Optional[int] = None
    cost_usd: Optional[float] = None
    provider: Optional[str] = None
    created_at: Optional[str] = None


# ─── Provider keys ───────────────────────────────────────────────────────────

class VirtualKey(SQLModel, table=True):
    """Encrypted upstream provider API keys (used when the provider's env var is unset)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    provider: str
    key_name: str
    encrypted_key: str
    is_active: bool = True
    created_by: Optional[str] = None
    created_at: Optional[str] = None


# ─── Gateway API keys (issued to apps) ───────────────────────────────────────

class ApiKey(SQLModel, table=True):
    """A `gk_live_…` key an application uses to call the gateway. Only a SHA-256 hash is stored."""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    key_hash: str = Field(index=True, unique=True)
    prefix: str  # e.g. "gk_live_Ab3d", safe to display
    last4: str
    user_id: int = Field(foreign_key="user.id", index=True)
    allowed_models: Optional[str] = None  # JSON list; null = any model
    rate_limit_id: Optional[int] = None
    expires_at: Optional[str] = None
    revoked_at: Optional[str] = None
    last_used_at: Optional[str] = None
    created_at: Optional[str] = None


# ─── Guardrails ──────────────────────────────────────────────────────────────

class Guardrail(SQLModel, table=True):
    """Configurable input/output validation rules."""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    stage: str  # 'pre' (before LLM) or 'post' (after LLM)
    check_type: str  # 'max_length', 'prohibited_topics', 'regex_filter', 'json_output', 'min_length'
    config_json: Optional[str] = None
    action: str = "block"  # 'block', 'redact' or 'warn'
    target_model: Optional[str] = None
    target_department: Optional[str] = None
    is_active: bool = True
    created_at: Optional[str] = None


# ─── Prompt Templates ────────────────────────────────────────────────────────

class PromptTemplate(SQLModel, table=True):
    """Reusable prompt templates with variable substitution and versioning."""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    version: int = 1
    template_text: str
    model_hint: Optional[str] = None
    description: Optional[str] = None
    created_by: Optional[str] = None
    is_active: bool = True
    created_at: Optional[str] = None


class SchemaVersion(SQLModel, table=True):
    id: int = Field(default=1, primary_key=True)
    version: int


# ─── Roles Enum ──────────────────────────────────────────────────────────────

class roles:
    ADMIN = "admin"
    USER = "user"


# ─── Database Setup ──────────────────────────────────────────────────────────

DATABASE_URL = settings.database_url
_is_sqlite = DATABASE_URL.startswith("sqlite")
engine = create_engine(
    DATABASE_URL,
    echo=False,
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()


# Each entry upgrades the schema by one version. Columns are added only when missing, so a
# database created by `create_all` at the latest version is never altered.
MIGRATIONS: list[dict[str, dict[str, str]]] = [
    # 1: columns added by the 2026-04 enterprise upgrade (previously runtime ALTERs)
    {
        "auditlog": {"prompt_text": "TEXT", "masked_prompt": "TEXT", "username": "TEXT",
                     "tokens_used": "INTEGER", "cost_usd": "REAL"},
        "user": {"department": "TEXT"},
        "prompt": {"provider": "TEXT", "cache_hit": "BOOLEAN DEFAULT 0", "latency_ms": "INTEGER"},
    },
    # 2: V2 request tracing, status and toggles
    {
        "user": {"created_at": "TEXT"},
        "prompt": {
            "request_id": "TEXT", "api_key_id": "INTEGER", "source": "TEXT", "messages_json": "TEXT",
            "requested_model": "TEXT", "fallback_from": "TEXT", "status": "TEXT DEFAULT 'ok'",
            "error": "TEXT", "input_tokens": "INTEGER", "output_tokens": "INTEGER",
            "pii_entities": "TEXT", "pii_count": "INTEGER DEFAULT 0", "trace_json": "TEXT",
        },
        "policyrule": {"is_active": "BOOLEAN DEFAULT 1"},
        "ratelimit": {"is_active": "BOOLEAN DEFAULT 1"},
        "ratelimitusage": {"api_key_id": "INTEGER"},
    },
]
SCHEMA_VERSION = len(MIGRATIONS)


def init_db():
    """Create missing tables and bring older databases up to SCHEMA_VERSION."""
    with engine.connect() as conn:
        existing_tables = set(_table_names(conn))
    fresh = "prompt" not in existing_tables
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        row = session.get(SchemaVersion, 1)
        current = SCHEMA_VERSION if fresh else (row.version if row else 0)
        with engine.begin() as conn:
            for version in range(current, SCHEMA_VERSION):
                for table, columns in MIGRATIONS[version].items():
                    _add_missing_columns(conn, table, columns)
        if row is None:
            session.add(SchemaVersion(id=1, version=SCHEMA_VERSION))
        else:
            row.version = SCHEMA_VERSION
            session.add(row)
        session.commit()


def get_session():
    # Rows are read after the session closes all over the codebase, so keep loaded values.
    return Session(engine, expire_on_commit=False)


def _table_names(conn) -> list[str]:
    from sqlalchemy import inspect
    return inspect(conn).get_table_names()


def _add_missing_columns(conn, table: str, columns: dict):
    from sqlalchemy import inspect
    existing = {c["name"] for c in inspect(conn).get_columns(table)}
    for col, coltype in columns.items():
        if col not in existing:
            conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN {col} {coltype}'))
