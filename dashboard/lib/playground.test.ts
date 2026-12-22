import assert from "node:assert/strict";
import { test } from "node:test";
import { demoModels, ECHO, replyInfo } from "./playground.ts";
import { streamChat } from "./api.ts";

const gemini = "gemini-3.1-flash-lite";

test("demo prefers available Gemini over a default echo and excludes other models", () => {
  const echo = { id: ECHO, available: true, default: true, pricing: null, owned_by: "demo" };
  const google = { ...echo, id: gemini, default: false };
  assert.deepEqual(demoModels([echo, { ...google, id: "other" }, google]), [google, echo]);
  assert.deepEqual(demoModels([echo, { ...google, available: false }]), [echo]);
  assert.deepEqual(demoModels([{ ...google, id: "gemini-next" }]).map(m => m.id), ["gemini-next"]);
});

test("echo is only a fallback when a different model was requested", () => {
  assert.deepEqual(replyInfo(ECHO, null, ECHO), { model: ECHO, fallback: null });
  assert.deepEqual(replyInfo(gemini, null, ECHO), { model: ECHO, fallback: gemini });
});

test("stream keeps served model, usage and latency across separate events", async (t) => {
  const location = { origin: "https://dashboard.example" };
  const localStorage = { getItem: () => null, setItem: () => {} };
  Object.defineProperty(globalThis, "window", { value: { localStorage, location }, configurable: true });
  t.after(() => { Reflect.deleteProperty(globalThis, "window"); });
  const usage = { prompt_tokens: 12, completion_tokens: 3 };
  const gateway = { fallback_from: gemini, latency_ms: 41, trace: [] };
  t.mock.method(globalThis, "fetch", async (url: string) => {
    assert.equal(url, `${location.origin}/api/gateway/v1/chat/completions`);
    return new Response([{ model: ECHO }, { usage }, { gateway }].map(event => `data: ${JSON.stringify(event)}\n\n`).join(""));
  });
  let done = false;
  await streamChat({ model: gemini }, {
    onDelta: () => {},
    onError: (error) => assert.fail(error),
    onDone(meta, tokens, model) {
      assert.equal(model, ECHO);
      assert.equal(meta?.latency_ms, 41);
      assert.deepEqual(tokens, usage);
      assert.equal(replyInfo(gemini, meta).fallback, gemini);
      done = true;
    },
  });
  assert.ok(done);
});
