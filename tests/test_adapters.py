"""Provider adapters against local fake upstream servers (never a real provider)."""
import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

import providers.openai_provider as openai_provider
from providers import CallOptions, LLMMessage

upstream = FastAPI()
seen: dict = {}


@upstream.post("/v1/chat/completions")
async def fake_openai(request: Request):
    body = await request.json()
    seen["body"] = body
    seen["auth"] = request.headers.get("authorization")
    if body.get("stream"):
        async def events():
            for piece in ["Hel", "lo"]:
                choice = {"index": 0, "delta": {"content": piece}, "finish_reason": None}
                yield "data: " + json.dumps({"id": "c1", "object": "chat.completion.chunk", "created": 0,
                                             "model": body["model"], "choices": [choice]}) + "\n\n"
            if body.get("stream_options", {}).get("include_usage"):
                yield "data: " + json.dumps({"id": "c1", "object": "chat.completion.chunk", "created": 0,
                                             "model": body["model"], "choices": [],
                                             "usage": {"prompt_tokens": 7, "completion_tokens": 2,
                                                       "total_tokens": 9}}) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(events(), media_type="text/event-stream")
    return {"id": "c1", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "Hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}}


@pytest.fixture
def local_upstream(monkeypatch):
    real = openai_provider.AsyncOpenAI

    def factory(**kwargs):
        kwargs["http_client"] = httpx.AsyncClient(transport=httpx.ASGITransport(app=upstream))
        return real(**kwargs)

    monkeypatch.setattr(openai_provider, "AsyncOpenAI", factory)
    seen.clear()


MESSAGES = [LLMMessage("system", "Be brief."), LLMMessage("user", "Say hello")]


def test_openai_compatible_complete(local_upstream):
    adapter = openai_provider.OpenAICompatibleProvider()
    opts = CallOptions(api_key=None, base_url="http://ollama.local/v1", temperature=0.2, max_tokens=50)
    resp = asyncio.run(adapter.complete("llama3.2", MESSAGES, opts))
    assert (resp.content, resp.input_tokens, resp.output_tokens) == ("Hello", 7, 2)
    assert seen["body"]["messages"][0] == {"role": "system", "content": "Be brief."}
    assert (seen["body"]["temperature"], seen["body"]["max_tokens"]) == (0.2, 50)
    assert seen["auth"] == "Bearer not-needed"  # keyless local servers still get a placeholder


def test_openai_stream_reports_usage(local_upstream):
    adapter = openai_provider.OpenAIProvider()

    async def collect():
        return [c async for c in adapter.stream("gpt-4o-mini", MESSAGES,
                                                CallOptions(api_key="sk-test", base_url="http://x/v1"))]

    chunks = asyncio.run(collect())
    assert "".join(c.delta for c in chunks) == "Hello"
    assert (chunks[-1].input_tokens, chunks[-1].output_tokens) == (7, 2)
    assert seen["body"]["stream_options"] == {"include_usage": True}


def test_openai_compatible_stream_without_stream_options(local_upstream):
    adapter = openai_provider.OpenAICompatibleProvider()

    async def collect():
        return [c async for c in adapter.stream("llama3.2", MESSAGES, CallOptions(base_url="http://x/v1"))]

    chunks = asyncio.run(collect())
    assert "".join(c.delta for c in chunks) == "Hello"
    assert "stream_options" not in seen["body"]
