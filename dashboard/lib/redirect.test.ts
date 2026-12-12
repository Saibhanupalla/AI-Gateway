import assert from "node:assert/strict";
import { test } from "node:test";
import { safeNext } from "./redirect.ts";

const ORIGIN = "http://localhost:3000";

test("keeps same-origin paths with query and hash", () => {
  assert.equal(safeNext("/requests?status=error#top", ORIGIN), "/requests?status=error#top");
  assert.equal(safeNext("/keys", ORIGIN), "/keys");
});

test("rejects anything that could leave the origin", () => {
  for (const next of [
    "//example.com",
    "/\\example.com",
    "/%5Cexample.com/..",
    "https://example.com",
    "javascript:alert(1)",
    "/\texample.com",
    "\\\\example.com",
    "",
    null,
  ]) {
    const out = safeNext(next, ORIGIN);
    assert.equal(new URL(out, ORIGIN).origin, ORIGIN, `${JSON.stringify(next)} -> ${out}`);
  }
  assert.equal(safeNext("//example.com", ORIGIN), "/overview");
  assert.equal(safeNext("/\\example.com", ORIGIN), "/overview");
});

test("percent-encoded backslash stays a harmless path", () => {
  assert.equal(safeNext("/%5Cexample.com", ORIGIN), "/%5Cexample.com");
});
