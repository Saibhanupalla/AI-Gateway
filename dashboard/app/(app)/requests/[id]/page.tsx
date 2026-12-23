"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Masked } from "@/components/masked";
import { PageHead } from "@/components/shell";
import { Timeline } from "@/components/trace";
import { useTour } from "@/components/tour-context";
import { CopyButton, ErrorState, Skeleton, Status } from "@/components/ui";
import { dateTime, entities, ENTITY_LABEL, money, ms, num } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { RequestDetail } from "@/lib/types";

export default function RequestDetailPage() {
  const { step, advance } = useTour();
  const { id } = useParams<{ id: string }>();
  const { data: r, error, reload } = useApi<RequestDetail>(`/analytics/requests/${encodeURIComponent(id)}`);

  const back = (
    <Link href="/requests" className="btn btn-ghost btn-sm"><ArrowLeft aria-hidden /> All requests</Link>
  );

  if (error && !r) {
    return (
      <div className="page">
        <PageHead title="Request" actions={back} />
        <div className="panel">
          <ErrorState error={error} onRetry={error.status === 404 ? undefined : reload}
            title={error.status === 404 ? "Request not found" : "Couldn't load this request"} />
        </div>
      </div>
    );
  }

  const pii = entities(r?.pii_entities);
  const facts: [string, React.ReactNode][] = r
    ? [
        ["Time", dateTime(r.created_at)],
        ["User", r.username],
        ["Key", r.api_key ?? (r.source === "playground" ? "playground" : "session")],
        ["Model", r.fallback_from ? `${r.model} (from ${r.fallback_from})` : r.model ?? r.requested_model ?? "—"],
        ["Provider", r.provider ?? "—"],
        ["Tokens in / out", `${num(r.input_tokens)} / ${num(r.output_tokens)}`],
        ["Cost", r.cache_hit ? "$0.00 (cached)" : r.cost_usd === null && r.status === "ok" ? "no price set" : money(r.cost_usd)],
        ["Latency", ms(r.latency_ms)],
      ]
    : [];

  return (
    <div className="page">
      <PageHead
        title="Request"
        sub={r ? (
          <span className="row" style={{ gap: 10 }}>
            <span className="mono">{r.request_id}</span>
            <CopyButton text={r.request_id} label="Copy ID" className="btn btn-ghost btn-sm" />
          </span>
        ) : <Skeleton w={220} h={14} />}
        actions={
          <>
            {r && <Status status={r.status} error={r.error} />}
            {r && r.pii_count > 0 && <span className="badge accent">PII masked</span>}
            {back}
          </>
        }
      />

      <section className="panel" aria-label="Summary">
        <dl className="kv" style={{ margin: 0 }}>
          {r
            ? facts.map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd title={typeof v === "string" ? v : undefined}>{v}</dd>
                </div>
              ))
            : Array.from({ length: 8 }).map((_, i) => <div key={i}><Skeleton w="50%" h={10} /><Skeleton w="80%" h={14} style={{ marginTop: 8 }} /></div>)}
        </dl>
      </section>

      {r?.error && (
        <div className={`notice ${r.status === "error" ? "bad" : "accent"}`} role="note">
          <span><strong>{r.status === "ok" ? "Note" : "Why it stopped"}:</strong> {r.error}</span>
        </div>
      )}

      <div className="cols-2" style={{ alignItems: "start" }}>
        <section className="panel panel-pad" aria-labelledby="trace-title" data-tour-target={step === "trace" ? step : undefined}>
          <h2 className="panel-title" id="trace-title" style={{ marginBottom: 14 }}>What the gateway did</h2>
          {r ? <Timeline trace={r.trace} /> : <Skeleton h={240} />}
          {step === "trace" && r && <button className="btn btn-primary" style={{ marginTop: 14 }} onClick={advance}>Continue</button>}
        </section>

        <section className="panel panel-pad stack" aria-labelledby="msg-title">
          <div>
            <h2 className="panel-title" id="msg-title">What the model saw</h2>
            <p className="muted" style={{ fontSize: 13, marginTop: 2 }}>
              {pii.length
                ? <>Personal data was replaced before leaving the gateway: {pii.map((p) => `${p.count} × ${ENTITY_LABEL[p.type] ?? p.type}`).join(", ")}. Originals were never stored.</>
                : "Stored exactly as sent to the provider."}
            </p>
          </div>
          {r ? (
            r.messages.map((m, i) => (
              <div key={i} className="message">
                <div className="message-role">{m.role}</div>
                <Masked text={m.content} />
              </div>
            ))
          ) : (
            <Skeleton h={80} />
          )}
          {r?.response && (
            <div className="message" style={{ background: "var(--panel)" }}>
              <div className="message-role">assistant · as stored</div>
              <Masked text={r.response} />
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
