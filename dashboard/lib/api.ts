/**
 * API client for the AI Gateway backend.
 *
 * The backend URL is read at runtime from /api/config (API_URL on the dashboard server), so one
 * built image works against any backend. A 401 on an authenticated call ends the session and
 * sends the user to /login with a "session expired" notice.
 */

const TOKEN_KEY = "gw_token";
const VISITOR_KEY = "gw_visitor";

let baseUrl: string | null = null;
let basePromise: Promise<string> | null = null;

export function apiBase(): Promise<string> {
  if (baseUrl) return Promise.resolve(baseUrl);
  if (!basePromise) {
    basePromise = fetch("/api/config", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : {}))
      .catch(() => ({}))
      .then((cfg: { apiUrl?: string }) => {
        baseUrl = (cfg.apiUrl || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
        return baseUrl;
      });
  }
  return basePromise;
}

export function getToken(): string | null {
  return typeof window === "undefined" ? null : window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string) {
  window.localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken() {
  window.localStorage.removeItem(TOKEN_KEY);
}

/** A stable per-browser id so the live demo can apply per-visitor limits. */
export function visitorId(): string {
  let id = window.localStorage.getItem(VISITOR_KEY);
  if (!id) {
    id = crypto.randomUUID();
    window.localStorage.setItem(VISITOR_KEY, id);
  }
  return id;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  body: unknown;
  retryAfter?: number;
  constructor(message: string, status: number, body: unknown, code?: string, retryAfter?: number) {
    super(message);
    this.status = status;
    this.body = body;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

export function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object") {
    const b = body as { detail?: unknown; error?: { message?: string } };
    if (typeof b.detail === "string") return b.detail;
    if (Array.isArray(b.detail)) {
      return b.detail.map((d: { loc?: string[]; msg?: string }) => `${d.loc?.slice(-1)[0] ?? "field"}: ${d.msg}`).join("; ");
    }
    if (b.error?.message) return b.error.message;
  }
  return fallback;
}

function sessionExpired() {
  clearToken();
  if (!window.location.pathname.startsWith("/login")) {
    window.location.assign(`/login?expired=1&next=${encodeURIComponent(window.location.pathname + window.location.search)}`);
  }
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  form?: URLSearchParams;
  auth?: boolean;
  signal?: AbortSignal;
}

export async function rawRequest(path: string, opts: RequestOptions = {}): Promise<Response> {
  const base = await apiBase();
  const headers: Record<string, string> = {};
  const token = getToken();
  if (opts.auth !== false && token) headers.Authorization = `Bearer ${token}`;
  if (typeof window !== "undefined") headers["X-Demo-Visitor"] = visitorId();
  let body: BodyInit | undefined;
  if (opts.form) {
    headers["Content-Type"] = "application/x-www-form-urlencoded";
    body = opts.form;
  } else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const res = await fetch(`${base}${path}`, { method: opts.method || "GET", headers, body, signal: opts.signal });
  if (res.status === 401 && opts.auth !== false && token) {
    sessionExpired();
    throw new ApiError("Your session expired. Please sign in again.", 401, null);
  }
  return res;
}

export async function api<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
  const res = await rawRequest(path, opts);
  const text = await res.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!res.ok) {
    const code = (body as { error?: { code?: string } } | null)?.error?.code;
    const retry = Number(res.headers.get("Retry-After")) || undefined;
    throw new ApiError(errorMessage(body, `Request failed (${res.status})`), res.status, body, code, retry);
  }
  return body as T;
}

export async function login(username: string, password: string) {
  const data = await api<{ access_token: string }>("/token", {
    method: "POST",
    form: new URLSearchParams({ username, password }),
    auth: false,
  });
  setToken(data.access_token);
  return data;
}

export async function demoLogin(role: "admin" | "user") {
  const data = await api<{ access_token: string; token_type: string; username: string }>("/demo/login", {
    method: "POST", body: { role }, auth: false, signal: AbortSignal.timeout(15000),
  });
  if (!data?.access_token) throw new Error("Missing demo token");
  setToken(data.access_token);
}

export async function createFirstAdmin(username: string, password: string) {
  const data = await api<{ access_token: string }>("/setup", { method: "POST", body: { username, password }, auth: false });
  setToken(data.access_token);
  return data;
}

export async function downloadCsv(path: string, filename: string) {
  const res = await rawRequest(path);
  if (!res.ok) throw new ApiError("Export failed", res.status, null);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export interface StreamHandlers {
  onDelta: (text: string) => void;
  onDone: (gateway: GatewayMeta | null, usage: { prompt_tokens: number; completion_tokens: number } | null) => void;
  onError: (err: ApiError) => void;
}

export interface GatewayMeta {
  request_id: string;
  masked_prompt: string;
  provider: string;
  requested_model: string;
  fallback_from: string | null;
  cache_hit: boolean;
  pii_entities: Record<string, number>;
  cost_usd: number | null;
  latency_ms: number;
  warnings: string[];
  trace: TraceStep[];
}

export interface TraceStep {
  stage: string;
  outcome: string;
  ms: number;
  detail?: Record<string, unknown>;
}

/** Stream a chat completion over SSE from /v1/chat/completions. */
export async function streamChat(body: Record<string, unknown>, handlers: StreamHandlers, signal?: AbortSignal) {
  let res: Response;
  try {
    res = await rawRequest("/v1/chat/completions", { method: "POST", body: { ...body, stream: true, stream_options: { include_usage: true } }, signal });
  } catch (e) {
    if ((e as Error).name === "AbortError") return;
    handlers.onError(e instanceof ApiError ? e : new ApiError("Could not reach the gateway", 0, null));
    return;
  }
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => null);
    const code = (body as { error?: { code?: string } } | null)?.error?.code;
    handlers.onError(new ApiError(errorMessage(body, `Request failed (${res.status})`), res.status, body, code,
      Number(res.headers.get("Retry-After")) || undefined));
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let gateway: GatewayMeta | null = null;
  let usage: { prompt_tokens: number; completion_tokens: number } | null = null;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx: number;
      while ((idx = buffer.indexOf("\n\n")) >= 0) {
        const event = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        const data = event.split("\n").filter((l) => l.startsWith("data: ")).map((l) => l.slice(6)).join("\n");
        if (!data || data === "[DONE]") continue;
        const json = JSON.parse(data);
        if (json.error) {
          handlers.onError(new ApiError(json.error.message, 502, json, json.error.code));
          return;
        }
        if (json.usage) usage = json.usage;
        if (json.gateway) gateway = json.gateway;
        const delta = json.choices?.[0]?.delta?.content;
        if (delta) handlers.onDelta(delta);
      }
    }
  } catch (e) {
    if ((e as Error).name === "AbortError") return;
    handlers.onError(new ApiError("The stream was interrupted", 0, null));
    return;
  }
  handlers.onDone(gateway, usage);
}
