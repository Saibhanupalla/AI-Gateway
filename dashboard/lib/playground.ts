import type { GatewayMeta } from "./api";
import type { Model } from "./types";

export const ECHO = "demo/echo";

export function demoModels(models: Model[]) {
  return models.filter((m) => m.available && (m.id.startsWith("gemini-") || m.id === ECHO))
    .sort((a, b) => Number(a.id === ECHO) - Number(b.id === ECHO));
}

export function replyInfo(requested: string, meta?: GatewayMeta | null, streamed?: string) {
  const provider = meta?.trace.filter((s) => s.stage === "provider").at(-1);
  const traced = provider?.detail?.model;
  const echo = traced === ECHO || streamed === ECHO || meta?.provider === "echo";
  const actual = typeof traced === "string" ? traced : streamed;
  const model = echo ? ECHO : meta?.fallback_from && (!actual || actual === meta.fallback_from)
    ? "Fallback model" : actual || requested;
  const fallback = meta?.fallback_from || (echo && requested !== ECHO ? requested : null);
  return { model, fallback };
}
