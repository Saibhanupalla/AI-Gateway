"use client";

import { Database, Lock, ScanEye, Server, ShieldCheck, Wallet } from "lucide-react";
import Link from "next/link";
import { KeyboardEvent, useEffect, useRef, useState } from "react";
import { money, ms, num } from "@/lib/format";
import type { Overview, Pipeline } from "@/lib/types";

/* ─── Spend chart ───────────────────────────────────────────────────────── */

/** Top of the y axis: four equal steps, each a "nice" number (1, 2, 2.5 or 5 × 10ⁿ). */
function niceMax(v: number): number {
  if (v <= 0) return 4;
  const raw = v / 4;
  const exp = Math.pow(10, Math.floor(Math.log10(raw)));
  const f = raw / exp;
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * exp;
  return step * 4;
}

function axisMoney(v: number, max: number): string {
  if (max >= 10) return `$${Math.round(v)}`;
  if (max >= 1) return `$${v.toFixed(1)}`;
  if (max >= 0.01) return `$${v.toFixed(2)}`;
  return `$${v.toFixed(4)}`;
}

function bucketLabel(iso: string, hourly: boolean): string {
  const d = new Date(iso);
  return hourly
    ? d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export function SpendChart({ series, range }: { series: Overview["series"]; range: string }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  const [active, setActive] = useState<number | null>(null);
  const hourly = range === "24h";
  const hasCost = series.some((p) => p.cost_usd > 0);
  const metric = hasCost ? "cost" : "requests";

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.max(280, entry.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const H = 210;
  const pad = { top: 30, right: 14, bottom: 26, left: 52 };
  const values = series.map((p) => (metric === "cost" ? p.cost_usd : p.requests));
  const max = niceMax(Math.max(...values, 0) * 1.08);
  const iw = width - pad.left - pad.right;
  const ih = H - pad.top - pad.bottom;
  const x = (i: number) => pad.left + (series.length <= 1 ? iw : (i / (series.length - 1)) * iw);
  const y = (v: number) => pad.top + ih - (v / max) * ih;

  const path = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const area = `${path} L${x(values.length - 1).toFixed(1)},${pad.top + ih} L${pad.left},${pad.top + ih} Z`;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * max);
  const labelEvery = Math.max(1, Math.ceil(series.length / Math.max(2, Math.floor(iw / 72))));
  const last = series.length - 1;
  const fmt = (v: number) => (metric === "cost" ? money(v) : `${num(v)} req`);
  const total = values.reduce((a, b) => a + b, 0);

  function pick(clientX: number) {
    const rect = wrap.current?.getBoundingClientRect();
    if (!rect) return;
    const rel = clientX - rect.left - pad.left;
    setActive(Math.max(0, Math.min(last, Math.round((rel / iw) * last))));
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === "ArrowLeft") setActive((a) => Math.max(0, (a ?? last) - 1));
    else if (e.key === "ArrowRight") setActive((a) => Math.min(last, (a ?? last) + 1));
    else if (e.key === "Home") setActive(0);
    else if (e.key === "End") setActive(last);
    else return;
    e.preventDefault();
  }

  const shown = active ?? null;
  return (
    <div ref={wrap} style={{ position: "relative" }}>
      <svg
        viewBox={`0 0 ${width} ${H}`}
        height={H}
        role="img"
        tabIndex={0}
        aria-label={`${metric === "cost" ? "Spend" : "Requests"} per ${hourly ? "hour" : "day"}, ${series.length} points, total ${fmt(total)}. Use the arrow keys to read values.`}
        onPointerMove={(e) => pick(e.clientX)}
        onPointerLeave={() => setActive(null)}
        onKeyDown={onKey}
        onBlur={() => setActive(null)}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line className="grid-line" x1={pad.left} x2={width - pad.right} y1={y(t)} y2={y(t)} />
            <text className="axis-label" x={pad.left - 10} y={y(t) + 4} textAnchor="end">
              {metric === "cost" ? axisMoney(t, max) : num(Math.round(t))}
            </text>
          </g>
        ))}
        {series.map((p, i) =>
          i % labelEvery === 0 && i !== last && last - i >= labelEvery / 2 ? (
            <text key={p.t} className="axis-label" x={x(i)} y={H - 6} textAnchor="middle">{bucketLabel(p.t, hourly)}</text>
          ) : null,
        )}
        <path className="area" d={area} />
        <path className="line" d={path} />
        {series.length <= 31 && values.map((v, i) => i !== last && <circle key={i} className="dot" cx={x(i)} cy={y(v)} r={2.2} />)}
        {shown !== null && <line className="hover-line" x1={x(shown)} x2={x(shown)} y1={pad.top - 6} y2={pad.top + ih} />}
        {shown !== null && shown !== last && <circle className="dot" cx={x(shown)} cy={y(values[shown])} r={4} />}
        <g className="today-pill" transform={`translate(${Math.min(x(last), width - 26)}, ${Math.max(12, y(values[last]) - 20)})`}>
          <rect x={-24} y={-10} width={48} height={20} rx={10} />
          <text textAnchor="middle" y={4}>{hourly ? "Now" : "Today"}</text>
        </g>
        <circle className="dot-today" cx={x(last)} cy={y(values[last])} r={5} />
        <text className="axis-label" x={x(last)} y={H - 6} textAnchor="end">{hourly ? "now" : "today"}</text>
      </svg>
      {shown !== null && (
        <div className="chart-tip" style={{ left: x(shown), top: y(values[shown]) }} aria-live="polite">
          <strong className="mono">{fmt(values[shown])}</strong>
          <span style={{ opacity: 0.7 }}> · {bucketLabel(series[shown].t, hourly)}
            {metric === "cost" ? ` · ${num(series[shown].requests)} req` : ""}</span>
        </div>
      )}
    </div>
  );
}

/* ─── Pipeline strip ────────────────────────────────────────────────────── */

export function compact(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return String(n);
}

function Connector() {
  return (
    <div className="connector" aria-hidden>
      <svg viewBox="0 0 34 28" preserveAspectRatio="none">
        <circle cx="3" cy="14" r="2.4" />
        <path d="M5 14 H14 V7 H20 V21 H29" />
        <circle cx="31" cy="14" r="2.4" />
      </svg>
    </div>
  );
}

export function PipelineStrip({ p }: { p: Pipeline }) {
  const stages = [
    { name: "Auth", icon: Lock, href: "/requests?status=denied",
      stat: p.auth.blocked ? `${compact(p.auth.blocked)} denied` : `${compact(p.auth.passed)} passed`, hot: p.auth.blocked > 0 },
    { name: "Budget", icon: Wallet, href: "/requests?status=rate_limited",
      stat: `${compact(p.budget.blocked)} blocked`, hot: p.budget.blocked > 0 },
    { name: "Guardrails", icon: ShieldCheck, href: "/requests?status=blocked",
      stat: p.guardrails.blocked ? `${compact(p.guardrails.blocked)} blocked` : `${compact(p.guardrails.passed)} passed`, hot: p.guardrails.blocked > 0 },
    { name: "PII masking", icon: ScanEye, href: "/requests?pii=yes",
      stat: `${compact(p.pii.masked)} masked`, hot: p.pii.masked > 0 },
    { name: "Cache", icon: Database, href: "/requests?cache=hit",
      stat: p.cache.hit_rate === null ? "no traffic" : `${Math.round(p.cache.hit_rate)}% hit`, hot: false },
    { name: "Provider", icon: Server, href: "/requests?status=error",
      stat: p.provider.p95_ms === null ? `${compact(p.provider.calls)} calls` : `p95 ${ms(p.provider.p95_ms)}`, hot: p.provider.errors > 0 },
  ];
  const titles: Record<string, string> = {
    Auth: `${num(p.auth.passed)} passed, ${num(p.auth.blocked)} denied by policy or key scope`,
    Budget: `${num(p.budget.passed)} passed, ${num(p.budget.blocked)} over a rate limit`,
    Guardrails: `${num(p.guardrails.passed)} passed, ${num(p.guardrails.blocked)} blocked, ${num(p.guardrails.redacted)} redacted`,
    "PII masking": `${num(p.pii.masked)} of ${num(p.pii.checked)} requests had personal data masked (${num(p.pii.entities)} items)`,
    Cache: `${num(p.cache.hits)} of ${num(p.cache.checked)} answered from cache`,
    Provider: `${num(p.provider.calls)} calls, ${num(p.provider.errors)} failed, ${num(p.provider.fallbacks)} fell back to another model`,
  };
  return (
    <ol className="pipeline" aria-label="Request pipeline, in order">
      {stages.map((s, i) => (
        <li key={s.name} style={{ display: "contents" }}>
          {i > 0 && <Connector />}
          <Link href={s.href} className="stage" title={titles[s.name]} aria-label={`${s.name}: ${titles[s.name]}`}>
            <s.icon aria-hidden />
            <span className="stage-name">{s.name}</span>
            <span className={`stage-stat${s.hot ? " hot" : ""}`}>{s.stat}</span>
          </Link>
        </li>
      ))}
    </ol>
  );
}