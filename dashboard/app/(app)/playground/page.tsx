"use client";

import { Code2, Eraser, Send, Square } from "lucide-react";
import Link from "next/link";
import { FormEvent, KeyboardEvent, useEffect, useRef, useState } from "react";
import { Masked } from "@/components/masked";
import { useTour } from "@/components/tour-context";
import { TourChat } from "./tour";
import { useHealth, useSession } from "@/components/session";
import { PageHead } from "@/components/shell";
import { Timeline } from "@/components/trace";
import { CodeBlock, Dialog, Field, Segmented } from "@/components/ui";
import { apiBase, ApiError, GatewayMeta, streamChat } from "@/lib/api";
import { ENTITY_LABEL, money, ms, num } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { demoModels, ECHO, replyInfo } from "@/lib/playground";
import type { ApiKeyRow, Model } from "@/lib/types";

interface Turn {
  role: "user" | "assistant" | "error";
  content: string;
  meta?: GatewayMeta | null;
  usage?: { prompt_tokens: number; completion_tokens: number } | null;
  model?: string;
  streamedModel?: string;
}

const SUGGESTIONS = [
  { label: "Mask personal data", text: "Draft a short reply to Jane Cooper (jane.cooper@acme.io, +1 415 555 0134) confirming her refund." },
  { label: "Summarise", text: "Summarise in two sentences why an LLM gateway is useful for a team." },
  { label: "Card number", text: "My card 4111 1111 1111 1111 was charged twice. Which details should I send support?" },
];

const DEMO_SUGGESTIONS = [
  { label: "Mask personal data", text: "Contact Jane Cooper at jane@example.com or +1 415 555 0134." },
  { label: "Explain the gateway", text: "Explain what an AI gateway does in two sentences." },
];

function snippet(lang: string, base: string, model: string, prompt: string, key?: ApiKeyRow) {
  const p = JSON.stringify(prompt || "Hello!");
  const note = key ? `${key.name}, ${key.prefix}…${key.last4}` : "your gateway key";
  if (lang === "curl") {
    return `# AI_GATEWAY_KEY = ${note}
curl ${base}/v1/chat/completions \\
  -H "Authorization: Bearer $AI_GATEWAY_KEY" \\
  -H "Content-Type: application/json" \\
  -d '${JSON.stringify({ model, messages: [{ role: "user", content: prompt || "Hello!" }] }).replace(/'/g, "'\\''")}'`;
  }
  if (lang === "python") {
    return `import os
from openai import OpenAI

client = OpenAI(base_url="${base}/v1", api_key=os.environ["AI_GATEWAY_KEY"])  # ${note}
reply = client.chat.completions.create(
    model="${model}",
    messages=[{"role": "user", "content": ${p}}],
)
print(reply.choices[0].message.content)`;
  }
  return `import OpenAI from "openai";

const client = new OpenAI({ baseURL: "${base}/v1", apiKey: process.env.AI_GATEWAY_KEY }); // ${note}
const reply = await client.chat.completions.create({
  model: "${model}",
  messages: [{ role: "user", content: ${p} }],
});
console.log(reply.choices[0].message.content);`;
}

function explain(err: ApiError): string {
  if (err.status === 429) return `${err.message}${err.retryAfter ? ` Try again in ${err.retryAfter} s.` : ""}`;
  if (err.status === 422) return `Blocked by a guardrail before reaching the model. ${err.message}`;
  if (err.status === 403) return `Not allowed: ${err.message}`;
  if (err.status === 502) return `The model provider failed. ${err.message}`;
  if (err.status === 503) return `PII masking is unavailable, so nothing was sent. ${err.message}`;
  return err.message;
}

export default function PlaygroundPage() {
  const { step } = useTour();
  const { bumpUsage } = useSession();
  const { demoMode } = useHealth();
  const { data: models, error, reload, loading } = useApi<{ data: Model[] }>("/v1/models");
  const [model, setModel] = useState("");
  const [system, setSystem] = useState("");
  const [temperature, setTemperature] = useState(0.7);
  const [maxTokens, setMaxTokens] = useState(400);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [codeOpen, setCodeOpen] = useState(false);
  const [lang, setLang] = useState<"curl" | "python" | "js">("python");
  const [base, setBase] = useState("");
  const abort = useRef<AbortController | null>(null);
  const log = useRef<HTMLDivElement>(null);

  const { data: keys } = useApi<ApiKeyRow[]>(codeOpen ? "/keys" : null);
  const [keyId, setKeyId] = useState("");
  const list = demoMode ? demoModels(models?.data ?? []) : [...(models?.data ?? [])]
    .sort((a, b) => Number(b.available) - Number(a.available));
  const chosen = model || (demoMode ? list[0]?.id : list.find((m) => m.default && m.available)?.id || list.find((m) => m.available)?.id) || "";
  const tokenLimit = demoMode ? 512 : 4096;
  const activeKeys = (keys ?? []).filter((k) => k.status === "active" && (!k.allowed_models || !chosen || k.allowed_models.includes(chosen)));
  const selectedKey = activeKeys.find((k) => String(k.id) === keyId) ?? activeKeys[0];
  const chosenModel = list.find((m) => m.id === chosen);

  useEffect(() => {
    apiBase().then(setBase);
  }, []);

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [turns]);

  const lastAssistant = turns[turns.length - 1]?.role === "assistant" ? turns[turns.length - 1] : undefined;
  const lastUser = [...turns].reverse().find((t) => t.role === "user");

  async function send(text: string) {
    const content = text.trim();
    if (!content || streaming || !chosen) return;
    const history = turns.filter((t) => t.role !== "error").map((t) => ({ role: t.role, content: t.content }));
    const messages = [...(system.trim() ? [{ role: "system", content: system.trim() }] : []), ...history, { role: "user", content }];
    setTurns((t) => [...t, { role: "user", content }, { role: "assistant", content: "", model: chosen }]);
    setInput("");
    setStreaming(true);
    const ctrl = new AbortController();
    abort.current = ctrl;
    const update = (fn: (last: Turn) => Turn) => setTurns((t) => [...t.slice(0, -1), fn(t[t.length - 1])]);
    await streamChat(
      { model: chosen, messages, temperature, max_tokens: Math.min(maxTokens, tokenLimit) },
      {
        onDelta: (d) => update((last) => ({ ...last, content: last.content + d })),
        onDone: (meta, usage, streamedModel) => update((last) => ({ ...last, meta, usage, streamedModel })),
        onError: (err) => update(() => ({ role: "error", content: explain(err) })),
      },
      ctrl.signal,
    );
    setStreaming(false);
    abort.current = null;
    bumpUsage();
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    send(input);
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send(input);
    }
  }

  const meta = lastAssistant?.meta;
  const result = replyInfo(lastAssistant?.model ?? chosen, meta, lastAssistant?.streamedModel);
  const ents = Object.entries(meta?.pii_entities ?? {});

  if (demoMode && (step === "send" || step === "block" || step === "cache")) {
    return <div className="page">
      <PageHead title="Playground" sub="Local echo stays on the gateway." />
      <TourChat key={step} step={step} />
    </div>;
  }

  return (
    <div className="page">
      <PageHead
        title="Playground"
        sub={demoMode ? "Try a fictional prompt and inspect how the gateway handles it. Switching models clears the chat and draft."
          : "Talk to any configured model through the full gateway pipeline and see exactly what it did."}
        actions={
          <>
            <button type="button" className="btn" onClick={() => setTurns([])} disabled={!turns.length || streaming}>
              <Eraser aria-hidden /> Clear
            </button>
            {!demoMode && <button type="button" className="btn" onClick={() => setCodeOpen(true)}>
              <Code2 aria-hidden /> Copy as code
            </button>}
          </>
        }
      />

      <div className="playground">
        <section className="panel chat" aria-label="Chat">
          {demoMode && !chosen ? (
            <div className="notice">
              {loading ? "Loading models…" : (
                <>
                  <span role="alert">{error?.message || "No demo model available."}</span>
                  <button className="btn btn-sm" type="button" onClick={reload}>Retry</button>
                </>
              )}
            </div>
          ) : <div className="chat-controls">
            <Field label="Model" htmlFor="pg-model" className="model">
              <select id="pg-model" className="select mono" value={chosen} disabled={!list.length || (demoMode && streaming)}
                onChange={(e) => {
                  if (demoMode) {
                    setTurns([]);
                    setInput("");
                  }
                  setModel(e.target.value);
                }}>
                {!list.length && <option>Loading models…</option>}
                {list.map((m) => (
                  <option key={m.id} value={m.id} disabled={!m.available}>
                    {m.id}{demoMode && m.id === ECHO ? " — local only" : m.available ? "" : " — no API key"}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={`Temperature · ${temperature.toFixed(1)}`} htmlFor="pg-temp">
              <input id="pg-temp" type="range" min={0} max={2} step={0.1} value={temperature} onChange={(e) => setTemperature(Number(e.target.value))} />
            </Field>
            <Field label={demoMode ? "Max tokens (≤512)" : "Max tokens"} htmlFor="pg-max">
              <input id="pg-max" className="input mono" type="number" min={1} max={tokenLimit} value={maxTokens}
                onChange={(e) => setMaxTokens(Math.max(1, Math.min(tokenLimit, Number(e.target.value) || 1)))} />
            </Field>
            {!demoMode && <details style={{ gridColumn: "1 / -1" }}>
              <summary className="label" style={{ cursor: "pointer" }}>System prompt{system ? " · set" : ""}</summary>
              <label htmlFor="pg-system" className="sr-only">System prompt</label>
              <textarea id="pg-system" className="textarea" style={{ marginTop: 8, minHeight: 64 }} placeholder="You are a concise assistant…"
                value={system} onChange={(e) => setSystem(e.target.value)} />
            </details>}
          </div>}

          <div className="chat-log" ref={log} aria-live="polite" aria-busy={streaming}>
            {turns.length === 0 ? (
              <div className="empty" style={{ margin: "auto" }}>
                <h3>Send a prompt to see the pipeline work</h3>
                <p>{demoMode ? "Choose a sample below, then press Send. Don’t enter personal or sensitive information."
                  : "Include a name, email or card number: the gateway masks it before the model sees it, then restores it in the reply for you."}</p>
                <div className="row" style={{ justifyContent: "center", marginTop: 4 }}>
                  {(demoMode ? DEMO_SUGGESTIONS : SUGGESTIONS).map((s) => (
                    <button key={s.label} type="button" className="btn btn-sm" onClick={() => setInput(s.text)}>{s.label}</button>
                  ))}
                </div>
              </div>
            ) : (
              turns.map((t, i) => {
                const live = streaming && i === turns.length - 1;
                const reply = replyInfo(t.model ?? chosen, t.meta, t.streamedModel);
                if (t.role === "error") {
                  return <div key={i} className="bubble system-note" role="alert">{t.content}</div>;
                }
                return (
                  <div key={i} className={`bubble ${t.role}`}>
                    {reply.fallback && <div className="notice" role="status">
                      Fallback: {reply.model === ECHO ? "Local echo" : "Another model"} replied instead of {reply.fallback}.
                    </div>}
                    <span className={live ? "caret" : undefined}>{t.content || (live ? "" : "(empty reply)")}</span>
                    {t.role === "assistant" && t.meta && (
                      <div className="bubble-meta">
                        <span>{reply.model} · {t.meta.provider}</span>
                        {t.usage && <span>{num(t.usage.prompt_tokens)} in / {num(t.usage.completion_tokens)} out</span>}
                        <span>{ms(t.meta.latency_ms)}</span>
                        <span>{t.meta.cache_hit ? "cached · $0.00" : money(t.meta.cost_usd)}</span>
                        {Object.keys(t.meta.pii_entities).length > 0 && <span className="accent">PII masked</span>}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>

          {demoMode && chosen && <div className="notice accent" role="status">
            <span><strong>Fictional data only.</strong> PII detection can miss personal information. {chosen === ECHO
              ? "Local echo stays on the gateway. Nothing is sent to Google."
              : "Gemini sends this chat to Google, which may use submitted content to improve its products."}</span>
          </div>}
          <form className="composer" onSubmit={onSubmit}>
            <label htmlFor="pg-input" className="sr-only">Message</label>
            <textarea id="pg-input" className="textarea" rows={1} placeholder={demoMode ? "Fictional examples only — no sensitive data" : chosen ? `Message ${chosen}…  (Enter to send, Shift+Enter for a new line)` : "No model available"}
              value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={onKey} disabled={!chosen} />
            {streaming ? (
              <button type="button" className="btn btn-icon" onClick={() => abort.current?.abort()} aria-label="Stop generating"><Square aria-hidden /></button>
            ) : (
              <button type="submit" className="btn btn-primary btn-icon" disabled={!input.trim() || !chosen} aria-label="Send"><Send aria-hidden /></button>
            )}
          </form>
        </section>

        <aside className="panel inspector" aria-label="Inspector">
          <section>
            <h3>Inspector <span className="badge">{meta ? "last reply" : "waiting"}</span></h3>
            {!meta && <p className="muted" style={{ fontSize: 13 }}>{demoMode ? "After a reply, compare the original and masked prompts and see which checks ran." : "After a reply, this shows what left the gateway, which checks ran and what it cost."}</p>}
            {chosenModel?.pricing && (
              <p className="muted mono" style={{ fontSize: 12 }}>
                {chosen}: ${chosenModel.pricing.input_per_1m}/M in · ${chosenModel.pricing.output_per_1m}/M out
              </p>
            )}
          </section>
          {meta && lastUser && (
            <>
              <section>
                <h3>You sent</h3>
                <div className="diff"><div className="message">{lastUser.content}</div></div>
                <h3 style={{ marginTop: 12 }}>{demoMode ? "Masked prompt" : "The model saw"}</h3>
                <div className="diff"><div className="message"><Masked text={meta.masked_prompt} /></div></div>
                {ents.length > 0 && (
                  <div className="row" style={{ marginTop: 10 }}>
                    {ents.map(([k, v]) => <span key={k} className="badge accent">{v} × {ENTITY_LABEL[k] ?? k}</span>)}
                  </div>
                )}
              </section>
              <section>
                <h3>Result</h3>
                <dl className="facts">
                  <dt>Provider</dt><dd>{meta.provider}</dd>
                  <dt>Model</dt><dd>{result.model}{result.fallback ? " (fallback)" : ""}</dd>
                  <dt>Tokens in / out</dt><dd>{num(lastAssistant?.usage?.prompt_tokens)} / {num(lastAssistant?.usage?.completion_tokens)}</dd>
                  <dt>Cost</dt><dd>{meta.cache_hit ? "$0.00" : money(meta.cost_usd)}</dd>
                  <dt>Latency</dt><dd>{ms(meta.latency_ms)}</dd>
                  <dt>Cache</dt><dd>{meta.cache_hit ? "hit" : "miss"}</dd>
                </dl>
                {meta.warnings.length > 0 && <p className="hint" style={{ marginTop: 8 }}>Warnings: {meta.warnings.join("; ")}</p>}
              </section>
              <section>
                <h3>
                  Pipeline
                  <Link href={`/requests/${meta.request_id}`} className="btn btn-ghost btn-sm">Full trace</Link>
                </h3>
                <Timeline trace={meta.trace} />
              </section>
            </>
          )}
        </aside>
      </div>

      <Dialog open={codeOpen} onClose={() => setCodeOpen(false)} wide title="Call this from your code"
        description={<>Any OpenAI SDK works: point it at the gateway and use a gateway key. <Link href="/keys">Create a key</Link> and export it as <code>AI_GATEWAY_KEY</code>.</>}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <Segmented label="Language" value={lang} onChange={setLang}
            options={[{ value: "python", label: "Python" }, { value: "js", label: "JavaScript" }, { value: "curl", label: "curl" }]} />
          {activeKeys.length > 0 ? (
            <span className="row" style={{ gap: 6 }}>
              <label htmlFor="pg-key" className="label">Key</label>
              <select id="pg-key" className="select mono" style={{ width: "auto", minHeight: 30, fontSize: 12.5 }}
                value={selectedKey ? String(selectedKey.id) : ""} onChange={(e) => setKeyId(e.target.value)}>
                {activeKeys.map((k) => <option key={k.id} value={String(k.id)}>{k.name} ({k.prefix}…{k.last4})</option>)}
              </select>
            </span>
          ) : keys ? (
            <span className="hint">No key can call {chosen || "this model"} yet. <Link href="/keys">Create one</Link>.</span>
          ) : null}
        </div>
        <CodeBlock label={`${lang} example`} code={snippet(lang, base, chosen || "demo/echo", input || lastUser?.content || "", selectedKey)} />
      </Dialog>
    </div>
  );
}
