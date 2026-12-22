"""
Gateway configuration.

Two sources:
- Environment (`Settings`): secrets and deployment switches (JWT secret, CORS, demo mode, DB URL).
- `gateway_config.yaml` (`GatewayConfig`): providers, models, fallbacks, prices, cache and PII options.
"""
import os
import secrets
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import yaml
from dotenv import load_dotenv

CONFIG_PATH = os.getenv("GATEWAY_CONFIG_PATH", "gateway_config.yaml")
DEMO_GEMINI = "gemini-3.1-flash-lite"


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


# ─── Environment settings ────────────────────────────────────────────────────

@dataclass
class Settings:
    demo_mode: bool
    jwt_secret_key: str
    access_token_expire_minutes: int
    cors_origins: List[str]
    database_url: str


def _load_settings() -> Settings:
    demo_mode = _env_bool("DEMO_MODE")
    secret = secrets.token_urlsafe(48) if demo_mode else os.getenv("JWT_SECRET_KEY", "").strip()
    if not secret:
        raise RuntimeError(
            "JWT_SECRET_KEY is not set. Generate one with\n"
            "    python -c \"import secrets; print(secrets.token_urlsafe(48))\"\n"
            "and put it in .env (or set DEMO_MODE=true for a throwaway demo)."
        )
    origins = [
        o.strip().rstrip("/")
        for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
        if o.strip()
    ]
    return Settings(
        demo_mode=demo_mode,
        jwt_secret_key=secret,
        access_token_expire_minutes=int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "480")),
        cors_origins=origins,
        database_url=(f"sqlite:///{_demo_dir.name}/demo.db" if demo_mode
                      else os.getenv("DATABASE_URL", "sqlite:///ai_gateway.db")),
    )


if not _env_bool("DEMO_MODE"):
    load_dotenv()
# Keep the private directory alive for this process, including SQLite's connection pool.
_demo_dir = tempfile.TemporaryDirectory(prefix="gateway-demo-") if _env_bool("DEMO_MODE") else None
settings = _load_settings()


# ─── gateway_config.yaml ─────────────────────────────────────────────────────

@dataclass
class ProviderConfig:
    name: str
    type: str = ""
    api_key_env: str = ""
    base_url: Optional[str] = None
    base_url_env: Optional[str] = None
    requires_key: bool = True
    models: List[str] = field(default_factory=list)
    enabled: bool = True

    def __post_init__(self):
        if not self.type:
            self.type = self.name

    @property
    def api_key(self) -> Optional[str]:
        return os.getenv(self.api_key_env) if self.api_key_env else None

    @property
    def resolved_base_url(self) -> Optional[str]:
        if self.base_url_env and os.getenv(self.base_url_env):
            return os.getenv(self.base_url_env)
        return self.base_url


@dataclass
class RetryConfig:
    max_attempts: int = 2
    backoff_base_seconds: float = 0.5


@dataclass
class RoutingConfig:
    default_model: str = "gpt-4o-mini"
    # model -> ordered equivalent models on other providers
    fallbacks: Dict[str, List[str]] = field(default_factory=dict)
    retry: RetryConfig = field(default_factory=RetryConfig)
    timeout_seconds: float = 60.0


@dataclass
class CacheConfig:
    enabled: bool = True
    ttl_seconds: int = 3600


@dataclass
class PIIConfig:
    entities: List[str] = field(default_factory=lambda: [
        "PERSON", "EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD",
        "IP_ADDRESS", "US_SSN", "IBAN_CODE", "LOCATION",
    ])
    score_threshold: float = 0.35
    restore_pii: bool = True


@dataclass
class Price:
    input_per_1m: float
    output_per_1m: float


@dataclass
class GatewayConfig:
    providers: Dict[str, ProviderConfig] = field(default_factory=dict)
    routing: RoutingConfig = field(default_factory=RoutingConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)
    pii: PIIConfig = field(default_factory=PIIConfig)
    pricing: Dict[str, Price] = field(default_factory=dict)
    budget_monthly_usd: Optional[float] = None

    def provider_for_model(self, model: str) -> Optional[ProviderConfig]:
        for pconf in self.providers.values():
            if pconf.enabled and model in pconf.models:
                return pconf
        return None

    def all_models(self) -> List[tuple[str, ProviderConfig]]:
        seen: set[str] = set()
        out = []
        for pconf in self.providers.values():
            if not pconf.enabled:
                continue
            for m in pconf.models:
                if m not in seen:
                    seen.add(m)
                    out.append((m, pconf))
        return out


def load_config(path: Optional[str] = None) -> GatewayConfig:
    """Load gateway configuration from YAML. Falls back to defaults if the file is missing."""
    if settings.demo_mode:
        demo = GatewayConfig(
            providers={"demo": ProviderConfig("demo", requires_key=False, models=["demo/echo"])},
            routing=RoutingConfig(default_model="demo/echo", retry=RetryConfig(max_attempts=1),
                                  timeout_seconds=25),
            pricing={"demo/echo": Price(0, 0)},
        )
        # Unspecified models stay local, including requests from older echo-only clients.
        if os.getenv("GOOGLE_API_KEY", "").strip():
            demo.providers["google"] = ProviderConfig(
                "google", api_key_env="GOOGLE_API_KEY", models=[DEMO_GEMINI])
            demo.routing.fallbacks[DEMO_GEMINI] = ["demo/echo"]
        return demo
    path = path or os.getenv("GATEWAY_CONFIG_PATH", CONFIG_PATH)
    if not os.path.exists(path):
        return GatewayConfig()

    with open(path, "r") as f:
        raw = yaml.safe_load(f) or {}

    providers = {}
    for name, pdata in (raw.get("providers") or {}).items():
        pdata = pdata or {}
        providers[name] = ProviderConfig(
            name=name,
            type=pdata.get("type", name),
            api_key_env=pdata.get("api_key_env", ""),
            base_url=pdata.get("base_url"),
            base_url_env=pdata.get("base_url_env"),
            requires_key=pdata.get("requires_key", True),
            models=list(pdata.get("models") or []),
            enabled=pdata.get("enabled", True),
        )

    routing_raw = raw.get("routing") or {}
    retry_raw = routing_raw.get("retry") or {}
    routing = RoutingConfig(
        default_model=routing_raw.get("default_model", "gpt-4o-mini"),
        fallbacks={k: list(v or []) for k, v in (routing_raw.get("fallbacks") or {}).items()},
        retry=RetryConfig(
            max_attempts=retry_raw.get("max_attempts", 2),
            backoff_base_seconds=retry_raw.get("backoff_base_seconds", 0.5),
        ),
        timeout_seconds=routing_raw.get("timeout_seconds", 60.0),
    )

    cache_raw = raw.get("cache") or {}
    cache = CacheConfig(
        enabled=cache_raw.get("enabled", True),
        ttl_seconds=cache_raw.get("ttl_seconds", 3600),
    )

    pii_raw = raw.get("pii") or {}
    pii = PIIConfig()
    if "entities" in pii_raw:
        pii.entities = list(pii_raw["entities"])
    pii.score_threshold = pii_raw.get("score_threshold", pii.score_threshold)
    pii.restore_pii = pii_raw.get("restore_pii", pii.restore_pii)

    pricing = {
        model: Price(float(p.get("input_per_1m", 0)), float(p.get("output_per_1m", 0)))
        for model, p in (raw.get("pricing") or {}).items()
    }

    budget = (raw.get("budget") or {}).get("monthly_usd")
    return GatewayConfig(providers=providers, routing=routing, cache=cache, pii=pii, pricing=pricing,
                         budget_monthly_usd=float(budget) if budget is not None else None)
