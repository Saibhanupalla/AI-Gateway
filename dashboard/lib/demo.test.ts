import assert from "node:assert/strict";
import { test } from "node:test";
import { demoLogin, getToken } from "./api.ts";

test("demo login sends only the role and stores the returned session", async (t) => {
  const storage = new Map<string, string>();
  const localStorage = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
  };
  const location = { origin: "https://dashboard.example" };
  Object.defineProperty(globalThis, "window", { value: { localStorage, sessionStorage: localStorage, location }, configurable: true });
  t.after(() => { Reflect.deleteProperty(globalThis, "window"); });
  const requests: Request[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    requests.push(new Request(url, init));
    return Response.json({ access_token: `session-${requests.length}`, token_type: "bearer", username: "demo" });
  });

  for (const role of ["admin", "user"] as const) {
    await demoLogin(role);
    const request = requests.at(-1)!;
    assert.equal(request.url, "https://dashboard.example/api/gateway/demo/login");
    assert.equal(request.method, "POST");
    assert.equal(request.headers.get("Content-Type"), "application/json");
    assert.equal(request.headers.has("Authorization"), false);
    assert.ok(request.headers.get("X-Demo-Visitor"));
    assert.deepEqual(await request.json(), { role });
    assert.equal(getToken(), `session-${requests.length}`);
  }
  assert.equal(requests.length, 2);
});
