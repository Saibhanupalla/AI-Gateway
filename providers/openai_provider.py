"""OpenAI and OpenAI-compatible (Groq, Ollama, vLLM, OpenRouter...) provider adapters."""
from typing import AsyncIterator, List

from openai import AsyncOpenAI

from providers import CallOptions, LLMMessage, LLMProvider, LLMResponse, StreamChunk, register_provider


class OpenAIProvider(LLMProvider):
    type = "openai"
    include_stream_usage = True

    def _client(self, opts: CallOptions) -> AsyncOpenAI:
        # Local servers such as Ollama accept any key, but the SDK requires a non-empty one.
        return AsyncOpenAI(api_key=opts.api_key or "not-needed", base_url=opts.base_url,
                           timeout=opts.timeout, max_retries=0)

    @staticmethod
    def _params(model: str, messages: List[LLMMessage], opts: CallOptions) -> dict:
        params: dict = {"model": model, "messages": [{"role": m.role, "content": m.content} for m in messages]}
        if opts.temperature is not None:
            params["temperature"] = opts.temperature
        if opts.max_tokens is not None:
            params["max_tokens"] = opts.max_tokens
        return params

    async def complete(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> LLMResponse:
        async with self._client(opts) as client:
            completion = await client.chat.completions.create(**self._params(model, messages, opts))
        usage = completion.usage
        return LLMResponse(
            content=completion.choices[0].message.content or "",
            model=model,
            provider=self.type,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )

    async def stream(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> AsyncIterator[StreamChunk]:
        params = self._params(model, messages, opts)
        if self.include_stream_usage:
            params["stream_options"] = {"include_usage": True}
        async with self._client(opts) as client:
            response = await client.chat.completions.create(stream=True, **params)
            async for chunk in response:
                if chunk.choices and chunk.choices[0].delta.content:
                    yield StreamChunk(delta=chunk.choices[0].delta.content)
                if getattr(chunk, "usage", None):
                    yield StreamChunk(input_tokens=chunk.usage.prompt_tokens,
                                      output_tokens=chunk.usage.completion_tokens)


class OpenAICompatibleProvider(OpenAIProvider):
    type = "openai_compatible"
    include_stream_usage = False  # not every compatible server accepts stream_options


register_provider(OpenAIProvider())
register_provider(OpenAICompatibleProvider())
