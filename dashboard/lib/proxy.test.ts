import assert from "node:assert/strict";
import { test } from "node:test";
import { GET, POST } from "../app/api/gateway/[...path]/route.ts";

test("gateway proxy preserves sessions and streams without forwarding dashboard cookies", async (t) => {
  const original = process.env.API_URL;
  process.env.API_URL = "https://backend.example";
  t.after(() => {
    if (original === undefined) delete process.env.API_URL;
    else process.env.API_URL = original;
  });
  const sent: Request[] = [];
  t.mock.method(globalThis, "fetch", async (url: URL, init: RequestInit) => {
    sent.push(new Request(url, init));
    return new Response("data: [DONE]\n\n", { headers: {
      "content-type": "text/event-stream", "x-gateway-masked": "1", "set-cookie": "test=1",
    } });
  });
  const base = "https://dashboard.example/api/gateway";
  const res = await POST(new Request(`${base}/v1/chat/completions`, {
    method: "POST", body: "{}", headers: {
      Authorization: "Bearer example", Cookie: "session=example", "X-Demo-Visitor": "visitor",
    },
  }), { params: Promise.resolve({ path: ["v1", "chat", "completions"] }) });
  assert.equal(sent[0].url, "https://backend.example/v1/chat/completions");
  assert.equal(sent[0].headers.get("authorization"), "Bearer example");
  assert.equal(sent[0].headers.get("x-demo-visitor"), "visitor");
  assert.equal(sent[0].headers.has("cookie"), false);
  assert.equal(await sent[0].text(), "{}");
  assert.equal(res.headers.has("set-cookie"), false);
  assert.equal(res.headers.get("x-gateway-masked"), "1");
  assert.equal(await res.text(), "data: [DONE]\n\n");
  await GET(new Request(`${base}/users/me?scope=own`), {
    params: Promise.resolve({ path: ["users", "me"] }),
  });
  assert.equal(sent[1].url, "https://backend.example/users/me/?scope=own");
});
