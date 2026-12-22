"""
Core routing engine — resolves model → provider, retries with exponential backoff, falls back
to the configured equivalent models on other providers, and circuit-breaks failing providers.
"""
import asyncio
import logging
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from typing import AsyncIterator, List, Optional

import providers.anthropic_provider  # noqa: F401  (adapters self-register on import)
import providers.demo_provider  # noqa: F401
import providers.google_provider  # noqa: F401
import providers.openai_provider  # noqa: F401
from config import DEMO_GEMINI, GatewayConfig, ProviderConfig, settings
from providers import CallOptions, LLMMessage, LLMResponse, StreamChunk, get_provider

logger = logging.getLogger("ai_gateway.router")

NON_RETRYABLE_STATUS = {400, 401, 403, 404, 422}


class ModelNotFound(Exception):
    pass


class AllProvidersFailed(Exception):
    def __init__(self, message: str, attempts: list):
        super().__init__(message)
        self.attempts = attempts


class CircuitBreaker:
    """After `threshold` consecutive failures a provider is skipped for `recovery_seconds`."""

    def __init__(self, threshold: int = 3, recovery_seconds: float = 60):
        self.threshold = threshold
        self.recovery_seconds = recovery_seconds
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}

    def is_open(self, provider_name: str) -> bool:
        until = self._open_until.get(provider_name, 0)
        if time.time() < until:
            return True
        if until > 0:  # half-open: allow one attempt
            self._open_until.pop(provider_name, None)
            self._failures[provider_name] = 0
        return False

    def record_success(self, provider_name: str):
        self._failures[provider_name] = 0
        self._open_until.pop(provider_name, None)

    def record_failure(self, provider_name: str):
        count = self._failures.get(provider_name, 0) + 1
        self._failures[provider_name] = count
        if count >= self.threshold:
            self._open_until[provider_name] = time.time() + self.recovery_seconds
            logger.warning(f"Circuit OPEN for provider '{provider_name}' after {count} failures")

    def reset(self):
        self._failures.clear()
        self._open_until.clear()


circuit_breaker = CircuitBreaker()


class DemoGeminiQuota:
    """One worker, like the demo DB. Reserve before dispatch, including failed calls."""

    def __init__(self):
        self.lock = Lock()
        self.day = None
        self.calls = Counter()

    def reserve(self, visitor: str) -> bool:
        with self.lock:
            today = datetime.now(timezone.utc).date()
            if today != self.day:
                self.calls.clear()
                self.day = today
            try:
                limit = int(os.getenv("DEMO_GEMINI_DAILY_LIMIT", "20"))
            except ValueError:
                return False
            if self.calls[visitor] >= 10 or self.calls.total() >= limit:
                return False
            self.calls[visitor] += 1
            return True


gemini_quota = DemoGeminiQuota()


@dataclass
class RouteResult:
    response: LLMResponse
    provider_name: str
    fallback_from: Optional[str] = None
    attempts: list = field(default_factory=list)


def provider_api_key(pconf: ProviderConfig) -> Optional[str]:
    """Key from the provider's env var, else an active stored provider key."""
    if settings.demo_mode:
        return pconf.api_key if pconf.type == "google" and pconf.api_key_env == "GOOGLE_API_KEY" else None
    if pconf.api_key:
        return pconf.api_key
    from key_manager import get_active_key
    return get_active_key(pconf.name)


def provider_available(pconf: ProviderConfig) -> bool:
    return pconf.enabled and (not pconf.requires_key or bool(provider_api_key(pconf)))


def _candidates(model: str, config: GatewayConfig, visitor: Optional[str] = None) -> list[tuple[str, ProviderConfig]]:
    primary = config.provider_for_model(model)
    if settings.demo_mode:
        echo = config.providers["demo"]
        if model == "demo/echo":
            return [(model, echo)]
        if model != DEMO_GEMINI or not primary or primary.type != "google":
            raise ModelNotFound("Model unavailable in the live demo")
        if not visitor or circuit_breaker.is_open(primary.name) or not gemini_quota.reserve(visitor):
            return [("demo/echo", echo)]
        return [(model, primary), ("demo/echo", echo)]
    if primary is None:
        raise ModelNotFound(f"Model '{model}' is not configured on this gateway")
    out = [(model, primary)]
    for alt in config.routing.fallbacks.get(model, []):
        pconf = config.provider_for_model(alt)
        if pconf is not None and pconf.name != primary.name:
            out.append((alt, pconf))
    return out


def _error_label(e: Exception) -> str:
    status = getattr(e, "status_code", None)
    return f"{type(e).__name__}" + (f" (HTTP {status})" if status else "")


def _opts(pconf: ProviderConfig, config: GatewayConfig, temperature, max_tokens) -> CallOptions:
    return CallOptions(api_key=provider_api_key(pconf), base_url=pconf.resolved_base_url,
                       temperature=temperature, max_tokens=max_tokens,
                       timeout=config.routing.timeout_seconds)


def _skip_reason(pconf: ProviderConfig) -> Optional[str]:
    if circuit_breaker.is_open(pconf.name):
        return "circuit open"
    if get_provider(pconf.type) is None:
        return f"unknown provider type '{pconf.type}'"
    if pconf.requires_key and not provider_api_key(pconf):
        return f"no API key ({pconf.api_key_env or 'stored key'} not set)"
    return None


async def route_request(
    model: str,
    messages: List[LLMMessage],
    config: GatewayConfig,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    visitor: Optional[str] = None,
) -> RouteResult:
    """Complete a request on the model's provider, falling back to mapped equivalents.

    Raises ModelNotFound or AllProvidersFailed.
    """
    attempts: list = []
    for use_model, pconf in _candidates(model, config, visitor):
        reason = _skip_reason(pconf)
        if reason:
            attempts.append({"provider": pconf.name, "model": use_model, "ok": False, "skipped": reason})
            continue
        adapter = get_provider(pconf.type)
        opts = _opts(pconf, config, temperature, max_tokens)
        max_attempts = max(1, config.routing.retry.max_attempts)
        for attempt in range(1, max_attempts + 1):
            started = time.perf_counter()
            try:
                response = await adapter.complete(use_model, messages, opts)
                attempts.append({"provider": pconf.name, "model": use_model, "ok": True,
                                 "ms": round((time.perf_counter() - started) * 1000)})
                circuit_breaker.record_success(pconf.name)
                return RouteResult(response=response, provider_name=pconf.name,
                                   fallback_from=model if use_model != model else None, attempts=attempts)
            except Exception as e:
                attempts.append({"provider": pconf.name, "model": use_model, "ok": False,
                                 "error": _error_label(e), "ms": round((time.perf_counter() - started) * 1000)})
                logger.warning(f"Attempt {attempt} failed for '{pconf.name}': {_error_label(e)}")
                if getattr(e, "status_code", None) in NON_RETRYABLE_STATUS:
                    break
                if attempt < max_attempts:
                    await asyncio.sleep(config.routing.retry.backoff_base_seconds * (2 ** (attempt - 1)))
        circuit_breaker.record_failure(pconf.name)
    raise AllProvidersFailed(_failure_message(model, attempts), attempts)


def _failure_message(model: str, attempts: list) -> str:
    if attempts and all(a.get("skipped") for a in attempts):
        reasons = "; ".join(f"{a['provider']}: {a['skipped']}" for a in attempts)
        return f"No provider could serve '{model}' ({reasons})"
    return f"All providers failed for '{model}'"


@dataclass
class StreamRoute:
    """A started stream: provider/model chosen, first chunk already received."""
    provider_name: str
    model: str
    fallback_from: Optional[str]
    attempts: list
    chunks: AsyncIterator[StreamChunk]


async def route_stream(
    model: str,
    messages: List[LLMMessage],
    config: GatewayConfig,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    visitor: Optional[str] = None,
) -> StreamRoute:
    """Start a streamed completion. Fallback happens only until the first chunk arrives;
    after that, an error ends the stream."""
    attempts: list = []
    for use_model, pconf in _candidates(model, config, visitor):
        reason = _skip_reason(pconf)
        if reason:
            attempts.append({"provider": pconf.name, "model": use_model, "ok": False, "skipped": reason})
            continue
        adapter = get_provider(pconf.type)
        opts = _opts(pconf, config, temperature, max_tokens)
        started = time.perf_counter()
        iterator = adapter.stream(use_model, messages, opts).__aiter__()
        try:
            first = await iterator.__anext__()
        except StopAsyncIteration:
            first = None
        except Exception as e:
            attempts.append({"provider": pconf.name, "model": use_model, "ok": False,
                             "error": _error_label(e), "ms": round((time.perf_counter() - started) * 1000)})
            circuit_breaker.record_failure(pconf.name)
            continue
        attempts.append({"provider": pconf.name, "model": use_model, "ok": True,
                         "ms": round((time.perf_counter() - started) * 1000)})
        circuit_breaker.record_success(pconf.name)

        async def chained(first=first, iterator=iterator):
            if first is not None:
                yield first
            async for chunk in iterator:
                yield chunk

        return StreamRoute(provider_name=pconf.name, model=use_model,
                           fallback_from=model if use_model != model else None,
                           attempts=attempts, chunks=chained())
    raise AllProvidersFailed(_failure_message(model, attempts), attempts)
