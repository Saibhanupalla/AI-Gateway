"""Anthropic (Claude) provider adapter."""
from typing import AsyncIterator, List

from anthropic import AsyncAnthropic

from providers import CallOptions, LLMMessage, LLMProvider, LLMResponse, StreamChunk, register_provider


class AnthropicProvider(LLMProvider):
    type = "anthropic"

    @staticmethod
    def _params(model: str, messages: List[LLMMessage], opts: CallOptions) -> dict:
        # Anthropic takes system instructions separately from the conversation.
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        params: dict = {
            "model": model,
            "max_tokens": opts.max_tokens or 1024,
            "messages": [{"role": m.role, "content": m.content} for m in messages if m.role != "system"],
        }
        if system:
            params["system"] = system
        if opts.temperature is not None:
            params["temperature"] = opts.temperature
        return params

    async def complete(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> LLMResponse:
        async with AsyncAnthropic(api_key=opts.api_key, timeout=opts.timeout, max_retries=0) as client:
            response = await client.messages.create(**self._params(model, messages, opts))
        text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
        return LLMResponse(
            content=text, model=model, provider=self.type,
            input_tokens=response.usage.input_tokens, output_tokens=response.usage.output_tokens,
        )

    async def stream(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> AsyncIterator[StreamChunk]:
        async with AsyncAnthropic(api_key=opts.api_key, timeout=opts.timeout, max_retries=0) as client:
            async with client.messages.stream(**self._params(model, messages, opts)) as s:
                async for text in s.text_stream:
                    yield StreamChunk(delta=text)
                final = await s.get_final_message()
        yield StreamChunk(input_tokens=final.usage.input_tokens, output_tokens=final.usage.output_tokens)


register_provider(AnthropicProvider())
