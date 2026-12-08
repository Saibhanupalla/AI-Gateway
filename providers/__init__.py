"""
Base class and registry for LLM provider adapters.

Adapters are registered by provider *type* (openai, anthropic, google, openai_compatible, demo);
gateway_config.yaml can declare several providers of the same type (e.g. Groq and Ollama are
both openai_compatible with different base URLs).
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator, Dict, List, Optional


@dataclass
class LLMMessage:
    role: str       # "system", "user", "assistant"
    content: str


@dataclass
class LLMResponse:
    content: str
    model: str
    provider: str
    input_tokens: Optional[int] = None   # provider-reported, when available
    output_tokens: Optional[int] = None


@dataclass
class StreamChunk:
    delta: str = ""
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None


@dataclass
class CallOptions:
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    timeout: float = 60.0


class LLMProvider(ABC):
    """Abstract base class for all provider adapters. All I/O must be async."""

    type: str = "base"

    @abstractmethod
    async def complete(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> LLMResponse:
        ...

    @abstractmethod
    def stream(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> AsyncIterator[StreamChunk]:
        """Yield text deltas; the last chunk may carry token usage."""
        ...


_registry: Dict[str, LLMProvider] = {}


def register_provider(provider: LLMProvider):
    _registry[provider.type] = provider


def get_provider(provider_type: str) -> Optional[LLMProvider]:
    return _registry.get(provider_type)


def all_providers() -> Dict[str, LLMProvider]:
    return dict(_registry)
