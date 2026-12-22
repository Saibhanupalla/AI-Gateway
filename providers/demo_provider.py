"""Built-in `demo/echo` model: needs no key and replies deterministically with what it received.

It reports the placeholders it saw by label only (EMAIL_1, not <EMAIL_1>) so the caller can see
which values were masked without the reply being restored back to the originals.
"""
import asyncio
from typing import AsyncIterator, List

from cost import count_tokens
from PII import PLACEHOLDER_RE
from providers import CallOptions, LLMMessage, LLMProvider, LLMResponse, StreamChunk, register_provider


def _reply(messages: List[LLMMessage], max_tokens) -> str:
    user_turns = [m.content for m in messages if m.role == "user"]
    last = user_turns[-1] if user_turns else ""
    placeholders = sorted({m.group(1) + "_" + m.group(2) for m in PLACEHOLDER_RE.finditer(last)})
    words = len(last.split())
    lines = [f"demo/echo received your message ({words} words, {len(messages)} message(s) in the conversation)."]
    if placeholders:
        lines.append(
            f"Before it left the gateway, {len(placeholders)} value(s) were masked and replaced with "
            f"placeholders: {', '.join(placeholders)}. The model never saw the originals; "
            "the gateway restores them only in the reply sent back to you."
        )
    else:
        lines.append("No personal data was detected, so nothing was masked.")
    if any(m.role == "system" for m in messages):
        lines.append("A system prompt was applied.")
    lines.append("This reply was generated locally by the built-in echo model, not by an AI provider.")
    text = " ".join(lines)
    if max_tokens:
        text = " ".join(text.split()[: max(1, int(max_tokens))])
    return text


class DemoProvider(LLMProvider):
    type = "demo"

    async def complete(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> LLMResponse:
        text = _reply(messages, opts.max_tokens)
        prompt = "\n".join(m.content for m in messages)
        return LLMResponse(content=text, model=model, provider=self.type,
                           input_tokens=count_tokens(prompt, model), output_tokens=count_tokens(text, model))

    async def stream(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> AsyncIterator[StreamChunk]:
        text = _reply(messages, opts.max_tokens)
        words = text.split(" ")
        for i, word in enumerate(words):
            yield StreamChunk(delta=word if i == 0 else " " + word)
            await asyncio.sleep(0.015)
        prompt = "\n".join(m.content for m in messages)
        yield StreamChunk(input_tokens=count_tokens(prompt, model), output_tokens=count_tokens(text, model))


register_provider(DemoProvider())
