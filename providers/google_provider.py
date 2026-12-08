"""Google Gemini provider adapter (google-genai SDK)."""
from typing import AsyncIterator, List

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
        )
        return {"model": model, "contents": contents, "config": config}

    @staticmethod
    def _client(opts: CallOptions):
        from google import genai
        from google.genai import types

        return genai.Client(api_key=opts.api_key,
                            http_options=types.HttpOptions(timeout=int(opts.timeout * 1000)))

    async def complete(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> LLMResponse:
        client = self._client(opts)
        response = await client.aio.models.generate_content(**self._request(model, messages, opts))
        usage = response.usage_metadata
        return LLMResponse(
            content=response.text or "", model=model, provider=self.type,
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
        )

    async def stream(self, model: str, messages: List[LLMMessage], opts: CallOptions) -> AsyncIterator[StreamChunk]:
        client = self._client(opts)
        usage = None
        async for chunk in await client.aio.models.generate_content_stream(**self._request(model, messages, opts)):
            if chunk.text:
                yield StreamChunk(delta=chunk.text)
            if chunk.usage_metadata:
                usage = chunk.usage_metadata
        if usage:
            yield StreamChunk(input_tokens=usage.prompt_token_count, output_tokens=usage.candidates_token_count)


register_provider(GoogleProvider())
