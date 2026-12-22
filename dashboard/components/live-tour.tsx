"use client";

import { ArrowRight, Pause, Play, RotateCcw } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type GatewayMeta } from "@/lib/api";
import { ms } from "@/lib/format";
import { ECHO } from "@/lib/playground";
import { Masked } from "./masked";
import { useSession } from "./session";
import { Timeline } from "./trace";
import { Dialog } from "./ui";

const sample = "Send a refund receipt to jane@example.com.";
const stages = ["Prompt", "Checks", "Masking", "Result"];

export function LiveTour() {
  const { bumpUsage, isAdmin } = useSession();
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [result, setResult] = useState<GatewayMeta | null>(null);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  const last = step === stages.length - 1;

  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (!open || !playing || last || !result) return;
    const timer = window.setTimeout(() => setStep(step + 1), 6000);
    return () => window.clearTimeout(timer);
  }, [open, playing, last, step, result]);

  async function start() {
    setStep(0);
    setError("");
    setPlaying(!window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    setOpen(true);
    // Replays never send another prompt. Keep the run separate from Playground history.
    if (result || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    try {
      const response = await api<{ gateway: GatewayMeta }>("/v1/chat/completions", {
        method: "POST", signal: controller.signal,
        body: { model: ECHO, messages: [{ role: "user", content: sample }] },
      });
      if (!response?.gateway?.request_id) throw new Error("Missing trace");
      if (!controller.signal.aborted) setResult(response.gateway);
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err instanceof ApiError && err.status === 429
          ? "The shared demo has reached a request limit. Try again later."
          : "The gateway couldn’t return a trace. Try the sample again.");
      }
    } finally {
      if (!controller.signal.aborted) {
        pending.current = null;
        bumpUsage();
      }
    }
  }

  function close() {
    pending.current?.abort();
    pending.current = null;
    setOpen(false);
  }

  function move(index: number) {
    setPlaying(false);
    setStep(index);
  }

  return (
    <>
      <button className="btn btn-primary btn-sm tour-launch" onClick={start}>
        <Play aria-hidden />{result ? "Replay tour" : "Start live tour"}
      </button>
      <Dialog open={open} onClose={close} title="Follow a prompt through AI Gateway"
        description="One fictional request · Local echo · No Gemini call">
        <div className="tour-track">
          {stages.map((label, index) => (
            <button key={label} aria-current={step === index ? "step" : undefined}
              disabled={!result} onClick={() => move(index)}
              className={index <= step ? "reached" : ""}>{label}</button>
          ))}
        </div>
        <div aria-live="polite" aria-atomic="true">
          <div className="tour-scene" key={step}>
            {step === 0 && <>
              <h3>What happens when you press Send?</h3>
              <p>Your app sends a prompt to the gateway first. That gives your team a chance to check it before it reaches an AI model.</p>
              <div className="tour-example">{sample}</div>
              {error ? <div role="alert">{error} <button className="btn btn-sm" onClick={start}>Retry</button></div>
                : <span className="muted">{result ? "Request complete. Follow its recorded steps below." : "Running the sample on the gateway…"}</span>}
            </>}
            {result && step === 1 && <>
              <h3>Is this request allowed?</h3>
              <p>The gateway checks who’s asking, how much they can use, and whether the message breaks a rule. A blocked request stops here.</p>
              <Timeline trace={result.trace.filter(s => ["auth", "budget", "guardrails"].includes(s.stage))} />
            </>}
            {result && step === 2 && <>
              <h3>What can the model see?</h3>
              <p>Compare the original with the masked prompt in the Playground’s Inspector. The gateway replaces personal details it detects, but it can miss some.</p>
              <div className="tour-example">
                <small>Original</small>{sample}
                <small>Masked prompt</small><div><Masked text={result.masked_prompt} /></div>
              </div>
            </>}
            {result && last && <>
              <h3>{result.cache_hit ? "A saved reply was ready" : "Local echo handled the prompt"}</h3>
              <p>{result.cache_hit ? "An identical request was already cached, so no model ran." : "Echo reports what it received without sending anything to Google. In Playground, choose Gemini when available for an AI answer."}</p>
              <div className="tour-example mono">{result.cache_hit ? "Cache hit" : ECHO} · {ms(result.latency_ms)} · $0</div>
              <p>Open the trace to inspect each check, or try a fictional prompt of your own.</p>
              <div className="row">
                <Link className="btn btn-sm btn-primary" href={`/requests/${result.request_id}`} onClick={close}>View full trace</Link>
                <Link className="btn btn-sm" href="/playground" onClick={close}>Playground</Link>
                {isAdmin && <Link className="btn btn-sm" href="/guardrails" onClick={close}>Guardrails</Link>}
              </div>
            </>}
          </div>
        </div>
        <div className="row tour-controls">
          <button className="btn btn-sm" disabled={!step} onClick={() => move(step - 1)}>Back</button>
          {last ? <button className="btn btn-sm" onClick={start}><RotateCcw aria-hidden />Replay</button> : <>
            <button className="btn btn-sm btn-ghost" disabled={!result} onClick={() => setPlaying(!playing)}>
              {playing ? <><Pause aria-hidden />Pause</> : <><Play aria-hidden />Play</>}
            </button>
            <button className="btn btn-primary btn-sm" disabled={!result} onClick={() => move(step + 1)}>Next <ArrowRight aria-hidden /></button>
          </>}
        </div>
      </Dialog>
    </>
  );
}
