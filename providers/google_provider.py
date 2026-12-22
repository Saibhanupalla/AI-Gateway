"""Google Gemini provider adapter (google-genai SDK)."""
from typing import AsyncIterator, List

from config import DEMO_GEMINI, settings
from providers import CallOptions, LLMMessage, LLMProvider, LLMResponse, StreamChunk, register_provider


class GoogleProvider(LLMProvider):
    type = "google"

    @staticmethod
    def _request(model: str, messages: List[LLMMessage], opts: CallOptions) -> dict:
        from google.genai import types

        system = "\n\n".join(m.content for m in messages if m.role == "system")
        contents = [
            types.Content(role="model" if m.role == "assistant" else "user", parts=[types.Part(text=m.content)])
            for m in messages if m.role != "system"
        ]
        config = types.GenerateContentConfig(
            system_instruction=system or None,
            temperature=opts.temperature,
            max_output_tokens=opts.max_tokens,
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL") if model == DEMO_GEMINI else None,
        )
        return {"model": model, "contents": contents, "config": config}

    @staticmethod
    def _client(opts: CallOptions):
        from google import genai
        from google.genai import types

        return genai.Client(api_key=opts.api_key, http_options=types.HttpOptions(
            timeout=int(opts.timeout * 1000),
            retry_options=types.HttpRetryOptions(attempts=1) if settings.demo_mode else None,
        ))

    async def complete(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> LLMResponse:
        async with self._client(opts).aio as client:
            response = await client.models.generate_content(**self._request(model, messages, opts))
        if not response.text:
            raise ValueError("Gemini returned no text")
        usage = response.usage_metadata
        return LLMResponse(
            content=response.text or "", model=model, provider=self.type,
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
        )

    async def stream(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> AsyncIterator[StreamChunk]:
        usage = None
        received = False
        async with self._client(opts).aio as client:
            async for chunk in await client.models.generate_content_stream(**self._request(model, messages, opts)):
                if chunk.text:
                    received = True
                    yield StreamChunk(delta=chunk.text)
                if chunk.usage_metadata:
                    usage = chunk.usage_metadata
        if not received:
            raise ValueError("Gemini returned no text")
        if usage:
            yield StreamChunk(input_tokens=usage.prompt_token_count, output_tokens=usage.candidates_token_count)


register_provider(GoogleProvider())
