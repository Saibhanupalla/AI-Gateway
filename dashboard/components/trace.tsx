import { Check, Minus, Repeat, ShieldAlert, X, Zap } from "lucide-react";
import { ENTITY_LABEL } from "@/lib/format";
import type { TraceStep } from "@/lib/api";

const STAGE_LABEL: Record<string, string> = {
  auth: "Auth",
  budget: "Budget and rate limits",
  guardrails: "Input guardrails",
  pii: "PII masking",
  cache: "Cache",
  provider: "Provider",
  output: "Output guardrails",
};

type Attempt = { provider: string; model: string; ok: boolean; error?: string; skipped?: string; ms?: number };

function describe(step: TraceStep): { text: string; list?: string[] } {
  const d = (step.detail ?? {}) as Record<string, unknown>;
  const names = (v: unknown) => (Array.isArray(v) ? (v as string[]) : []);
  switch (step.stage) {
    case "auth":
      if (step.outcome === "blocked") return { text: d.reason === "policy" ? "Denied by an access policy." : "This key isn't allowed to use that model." };
      return { text: d.via === "api_key" ? "Authenticated with an API key." : "Authenticated with a dashboard session." };
    case "budget":
      if (step.outcome === "blocked") return { text: String(d.reason ?? "Over a rate limit.") };
      return { text: d.limits ? `Within ${d.limits} applicable ${d.limits === 1 ? "limit" : "limits"}; usage reserved.` : "No rate limit applies." };
    case "guardrails":
    case "output": {
      const blocked = names(d.blocked), redacted = names(d.redacted), warned = names(d.warned);
      if (step.outcome === "blocked") return { text: `Blocked by ${blocked.length === 1 ? "a rule" : "rules"}:`, list: [...blocked, ...warned.map((w) => `warning: ${w}`)] };
      if (redacted.length || warned.length) {
        return { text: redacted.length ? "Passed after redaction:" : "Passed with warnings:", list: [...redacted.map((r) => `redacted: ${r}`), ...warned.map((w) => `warning: ${w}`)] };
      }
      return { text: d.checked ? `${d.checked} ${d.checked === 1 ? "rule" : "rules"} checked, none triggered.` : "No rules apply." };
    }
    case "pii": {
      if (step.outcome === "error") return { text: "The masking engine failed, so the request was stopped before reaching any model." };
      const ents = Object.entries((d.entities as Record<string, number>) ?? {});
      if (!ents.length) return { text: "No personal data found." };
      return { text: "Replaced with placeholders before the model saw it:", list: ents.map(([k, v]) => `${v} × ${ENTITY_LABEL[k] ?? k}`) };
    }
    case "cache":
      if (step.outcome === "hit") return { text: "Answered from cache; no provider call and no cost." };
      if (step.outcome === "skipped") return { text: "Cache is turned off." };
      return { text: "Not cached yet; the answer will be stored for identical requests." };
    case "provider": {
      if (step.outcome === "skipped") return { text: "Skipped: served from cache." };
      const attempts = (d.attempts as Attempt[]) ?? [];
      const list = attempts.map((a) => `${a.model} via ${a.provider}: ${a.ok ? "ok" : a.skipped ?? a.error ?? "failed"}${a.ms !== undefined ? ` (${a.ms} ms)` : ""}`);
      if (step.outcome === "error") return { text: "Every provider failed:", list };
      if (step.outcome === "fallback") return { text: `Primary failed; fell back to ${d.model}.`, list };
      return { text: `${d.model ?? "Model"} via ${d.provider ?? "provider"}${d.streamed ? ", streamed" : ""}.`, list: list.length > 1 ? list : undefined };
    }
    default:
      return { text: step.outcome };
  }
}

function tone(outcome: string) {
  if (outcome === "blocked" || outcome === "error") return "bad";
  if (["masked", "redacted", "hit", "fallback"].includes(outcome)) return "hot";
  if (outcome === "skipped") return "idle";
  return "";
}

function NodeIcon({ outcome }: { outcome: string }) {
  if (outcome === "blocked" || outcome === "error") return <X aria-hidden />;
  if (outcome === "fallback") return <Repeat aria-hidden />;
  if (outcome === "hit") return <Zap aria-hidden />;
  if (outcome === "masked" || outcome === "redacted") return <ShieldAlert aria-hidden />;
  if (outcome === "skipped") return <Minus aria-hidden />;
  return <Check aria-hidden />;
}

export function Timeline({ trace }: { trace: TraceStep[] }) {
  if (!trace.length) return <p className="muted">No trace was recorded for this request.</p>;
  return (
    <ol className="timeline">
      {trace.map((step, i) => {
        const { text, list } = describe(step);
        return (
          <li key={i}>
            <span className={`tl-node ${tone(step.outcome)}`}><NodeIcon outcome={step.outcome} /></span>
            <div>
              <div className="tl-title">
                {STAGE_LABEL[step.stage] ?? step.stage}
                <span className={`badge ${tone(step.outcome) === "bad" ? "bad" : tone(step.outcome) === "hot" ? "accent" : ""}`}>{step.outcome}</span>
              </div>
              <div className="tl-detail">
                {text}
                {list && list.length > 0 && <ul>{list.map((l, j) => <li key={j} className="mono" style={{ fontSize: 12.5 }}>{l}</li>)}</ul>}
              </div>
            </div>
            <span className="tl-ms">{step.ms} ms</span>
          </li>
        );
      })}
    </ol>
  );
}
