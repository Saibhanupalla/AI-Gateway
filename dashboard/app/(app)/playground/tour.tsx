"use client";

import { useEffect, useState } from "react";
import { Masked } from "@/components/masked";
import { useSession } from "@/components/session";
import { useTour } from "@/components/tour-context";
import { api, ApiError, type GatewayMeta } from "@/lib/api";
import { money, ms } from "@/lib/format";
import { ECHO } from "@/lib/playground";

const refund = "Draft a refund confirmation for jane@example.com.";
const restricted = "Summarize Project Lantern for a customer.";
type Result = { meta: GatewayMeta; reply: string };
type History = { send?: Result; cache?: Result; block?: { message: string; id?: string } };

export function readHistory(user: number): History {
  try {
    return JSON.parse(sessionStorage.getItem(`tour.echo.${user}`) || "{}") ?? {};
  } catch {
    return {};
  }
}

function metrics(meta: GatewayMeta) {
  return `Cache ${meta.cache_hit ? "hit" : "miss"} · ${ms(meta.latency_ms)} · ${meta.cache_hit ? "$0.00" : money(meta.cost_usd)}`;
}

export function TourChat({ step }: { step: "send" | "block" | "cache" }) {
  const { me, isAdmin, bumpUsage } = useSession();
  const { advance } = useTour();
  const [history, setHistory] = useState(() => readHistory(me.id));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const prompt = step === "block" ? restricted : refund;
  const [length, setLength] = useState(() =>
    typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches ? prompt.length : 1);
  const result = step === "block" ? undefined : history[step];
  const done = history[step];

  useEffect(() => {
    if (step !== "send" || done || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let index = 1;
    const timer = window.setInterval(() => {
      setLength(++index);
      if (index >= prompt.length) window.clearInterval(timer);
    }, 28);
    return () => window.clearInterval(timer);
  }, [step, done, prompt]);

  function save(next: History) {
    setHistory(next);
    try {
      sessionStorage.setItem(`tour.echo.${me.id}`, JSON.stringify(next));
    } catch { /* Storage may be disabled. */ }
  }

  async function send() {
    setBusy(true);
    setError("");
    try {
      const response = await api<{ gateway: GatewayMeta; choices: { message: { content: string } }[] }>(
        "/v1/chat/completions", {
          method: "POST",
          body: { model: ECHO, messages: [{ role: "user", content: prompt }], temperature: 0, max_tokens: 256 },
        });
      if (step === "block") setError("The gateway accepted this request. Check the demo guardrail and retry.");
      else save({ ...history, [step]: { meta: response.gateway, reply: response.choices[0].message.content } });
    } catch (e) {
      if (step === "block" && e instanceof ApiError && e.code === "guardrail_blocked") {
        const id = (e.body as { error?: { request_id?: string } })?.error?.request_id;
        save({ ...history, block: { message: e.message, id } });
      } else setError(e instanceof Error ? e.message : "Request failed. Try again.");
    } finally {
      setBusy(false);
      bumpUsage();
    }
  }

  return (
    <section className="panel panel-pad stack" data-tour-target={step} style={{ overflowWrap: "anywhere" }}>
      <h2 className="panel-title">Local echo · {isAdmin ? "Support agent (simulated)" : "Support agent"}</h2>
      <div className="message">
        <div className="message-role">Fictional customer request</div>
        {step === "send" && !done && !busy && length ? prompt.slice(0, length) : prompt}
      </div>
      {result && <>
        <div><strong>Masked prompt</strong><div><Masked text={result.meta.masked_prompt} /></div></div>
        <div><strong>Echo response</strong><div>{result.reply}</div></div>
        <div className="muted">
          {step === "cache" && history.send && <div>Original: {metrics(history.send.meta)}</div>}
          <div>{step === "cache" && "Repeat: "}{metrics(result.meta)}</div>
        </div>
      </>}
      {step === "block" && history.block && <div className="notice bad">{history.block.message}</div>}
      {error && <div role="alert" className="notice bad">{error}</div>}
      <div>
        {done ? <button className="btn btn-primary" onClick={advance}>Continue</button> :
          <button className="btn btn-primary" disabled={busy} onClick={send}>
            {busy ? "Sending…" : step === "cache" ? "Repeat request" : "Send request"}
          </button>}
      </div>
    </section>
  );
}
