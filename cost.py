"""
Token counting and cost calculation.

Provider-reported usage is preferred; `count_tokens` is only an estimate for providers that
don't report usage. Prices come from the `pricing` table in gateway_config.yaml (USD per 1M
tokens). A model without a price gets cost = None rather than a guess.
"""
from typing import Dict, Optional

from config import Price, settings


def count_tokens(text: str, model: str = "gpt-4o-mini") -> int:
    """Estimate tokens with tiktoken, or ~4 characters per token if tiktoken is unavailable."""
    if not text:
        return 0
    try:
        import tiktoken
        try:
            encoding = tiktoken.encoding_for_model(model)
        except KeyError:
            encoding = tiktoken.get_encoding("cl100k_base")
        return len(encoding.encode_ordinary(text))
    except Exception:
        if settings.demo_mode:
            # Conservative upper bound if tokenizer data is unavailable.
            return len(text.encode("utf-8"))
        return max(1, len(text) // 4)


def compute_cost(model: str, input_tokens: int, output_tokens: int,
                 pricing: Dict[str, Price]) -> Optional[float]:
    price = pricing.get(model)
    if price is None:
        return None
    cost = (input_tokens * price.input_per_1m + output_tokens * price.output_per_1m) / 1_000_000
    return round(cost, 8)
