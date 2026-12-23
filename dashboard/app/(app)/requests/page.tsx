"use client";

import { Download, SearchX, X } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { RequestsTable } from "@/components/requests-table";
import Link from "next/link";
import { useTour } from "@/components/tour-context";
import { readHistory } from "../playground/tour";
import { useSession } from "@/components/session";
import { PageHead } from "@/components/shell";
import { EmptyState, ErrorState, TableSkeleton, useToast } from "@/components/ui";
import { downloadCsv } from "@/lib/api";
import { num, STATUS_LABEL } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { RequestDetail, RequestRow } from "@/lib/types";

function TourRequest() {
  const { me } = useSession();
  const { advance } = useTour();
  const id = readHistory(me.id).block?.id;
  const { data, error } = useApi<RequestDetail>(id ? `/analytics/requests/${encodeURIComponent(id)}` : null);
  const fallback = useApi<{ items: RequestRow[] }>(!id || error
    ? "/analytics/requests?status=blocked&page_size=1" : null);
  const row = data ?? fallback.data?.items[0];
  return (
    <section className="panel panel-pad stack" data-tour-target="requests" style={{ overflowWrap: "anywhere" }}>
      {row ? <>
        <strong>{data ? "Your blocked request" : "Latest blocked request"} · {row.request_id}</strong>
        <div>{row.error || row.prompt_preview}</div>
        <div><Link className="btn btn-primary" href={`/requests/${encodeURIComponent(row.request_id)}`}
          onClick={advance}>Open full trace</Link></div>
      </> : fallback.error || fallback.data ? <>
        <p>No blocked request is available.</p>
        <button className="btn" onClick={fallback.reload}>Retry</button>
      </> : "Looking up the blocked request…"}
    </section>
  );
}

const FILTERS = ["q", "model", "user", "key_id", "status", "cache", "pii", "date_from", "date_to"] as const;
const PAGE_SIZE = 25;

interface Options {
  models: string[];
  users: string[];
  keys: { id: number; label: string }[];
  statuses: string[];
}

function Explorer() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const { isAdmin } = useSession();
  const { step } = useTour();
  const toast = useToast();
  const [q, setQ] = useState(params.get("q") ?? "");

  const page = Math.max(1, Number(params.get("page") ?? 1));
  const filterQs = new URLSearchParams();
  FILTERS.forEach((f) => {
    const v = params.get(f);
    if (v) filterQs.set(f, v);
  });
  const active = [...filterQs.keys()].length;
  const listQs = new URLSearchParams(filterQs);
  listQs.set("page", String(page));
  listQs.set("page_size", String(PAGE_SIZE));

  const { data, error, loading, reload } = useApi<{ items: RequestRow[]; total: number }>(`/analytics/requests?${listQs}`);
  const { data: options } = useApi<Options>("/analytics/filters");

  function set(name: string, value: string) {
    const next = new URLSearchParams(params.toString());
    if (value) next.set(name, value);
    else next.delete(name);
    if (name !== "page") next.delete("page");
    router.replace(`${pathname}${next.size ? `?${next}` : ""}`, { scroll: false });
  }

  useEffect(() => {
    const current = params.get("q") ?? "";
    if (q.trim() === current) return;
    const t = window.setTimeout(() => {
      const next = new URLSearchParams(params.toString());
      if (q.trim()) next.set("q", q.trim());
      else next.delete("q");
      next.delete("page");
      router.replace(`${pathname}${next.size ? `?${next}` : ""}`, { scroll: false });
    }, 300);
    return () => window.clearTimeout(t);
  }, [q, params, pathname, router]);

  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const select = (name: string, label: string, opts: { value: string; label: string }[]) => (
    <div className="field">
      <label htmlFor={`f-${name}`} className="sr-only">{label}</label>
      <select id={`f-${name}`} className="select" value={params.get(name) ?? ""} onChange={(e) => set(name, e.target.value)}>
        <option value="">{label}</option>
        {opts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </div>
  );

  return (
    <div className="page">
      <PageHead
        title="Requests"
        sub={isAdmin ? "Every request, with what was masked, blocked, cached and what it cost." : "Your requests, with what was masked, blocked, cached and what it cost."}
        actions={
          <button type="button" className="btn" disabled={!data?.total} onClick={() =>
            downloadCsv(`/analytics/requests.csv?${filterQs}`, "requests.csv").catch((e) => toast(e.message, "bad"))}>
            <Download aria-hidden /> Export CSV
          </button>
        }
      />
      {step === "requests" && <TourRequest />}
      <section className="panel" aria-label="Request log">
        <form className="filters" role="search" onSubmit={(e) => e.preventDefault()}>
          <div className="field search">
            <label htmlFor="f-q" className="sr-only">Search prompts, responses and request IDs</label>
            <input id="f-q" className="input" type="search" placeholder="Search prompts, responses, request IDs…" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          {select("status", "Any status", (options?.statuses ?? Object.keys(STATUS_LABEL)).map((s) => ({ value: s, label: STATUS_LABEL[s]?.text ?? s })))}
          {select("model", "Any model", (options?.models ?? []).map((m) => ({ value: m, label: m })))}
          {isAdmin && select("user", "Any user", (options?.users ?? []).map((u) => ({ value: u, label: u })))}
          {select("key_id", "Any key", (options?.keys ?? []).map((k) => ({ value: String(k.id), label: k.label })))}
          {select("pii", "PII: any", [{ value: "yes", label: "PII masked" }, { value: "no", label: "No PII" }])}
          {select("cache", "Cache: any", [{ value: "hit", label: "Cache hit" }, { value: "miss", label: "Cache miss" }])}
          <div className="field">
            <label htmlFor="f-from" className="sr-only">From date</label>
            <input id="f-from" className="input" type="date" title="From" value={params.get("date_from") ?? ""} onChange={(e) => set("date_from", e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="f-to" className="sr-only">To date</label>
            <input id="f-to" className="input" type="date" title="To" value={params.get("date_to") ?? ""} onChange={(e) => set("date_to", e.target.value)} />
          </div>
        </form>
        <div className="row" style={{ padding: "10px 20px", borderBottom: "1px solid var(--line)", minHeight: 50 }}>
          <span className="muted" aria-live="polite">
            {data ? <><span className="mono">{num(data.total)}</span> {data.total === 1 ? "request" : "requests"}{active ? " match these filters" : ""}</> : "Loading…"}
          </span>
          <span className="spacer" />
          {active > 0 && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => { setQ(""); router.replace(pathname); }}>
              <X aria-hidden /> Clear {active} {active === 1 ? "filter" : "filters"}
            </button>
          )}
        </div>
        {error && !data ? (
          <ErrorState error={error} onRetry={reload} />
        ) : !data ? (
          <TableSkeleton rows={8} cols={7} />
        ) : data.items.length === 0 ? (
          <EmptyState icon={<SearchX aria-hidden />} title={active ? "No requests match" : "No requests yet"}
            action={active ? <button type="button" className="btn" onClick={() => { setQ(""); router.replace(pathname); }}>Clear filters</button> : undefined}>
            {active ? "Try a wider date range or remove a filter." : "Requests appear here as soon as anyone sends one through the gateway."}
          </EmptyState>
        ) : (
          <div style={{ opacity: loading ? 0.55 : 1, transition: "opacity 120ms" }} aria-busy={loading}>
            <RequestsTable rows={data.items} showUser={isAdmin} longDates />
          </div>
        )}
        {data && data.total > PAGE_SIZE && (
          <nav className="row" aria-label="Pagination" style={{ padding: "12px 20px", borderTop: "1px solid var(--line)" }}>
            <span className="muted mono" style={{ fontSize: 12.5 }}>
              {num((page - 1) * PAGE_SIZE + 1)}–{num(Math.min(page * PAGE_SIZE, data.total))} of {num(data.total)}
            </span>
            <span className="spacer" />
            <button type="button" className="btn btn-sm" disabled={page <= 1} onClick={() => set("page", String(page - 1))}>Previous</button>
            <span className="mono" style={{ fontSize: 12.5 }} aria-current="page">Page {page} of {pages}</span>
            <button type="button" className="btn btn-sm" disabled={page >= pages} onClick={() => set("page", String(page + 1))}>Next</button>
          </nav>
        )}
      </section>
    </div>
  );
}

export default function RequestsPage() {
  return (
    <Suspense fallback={<div className="page"><div className="panel"><TableSkeleton /></div></div>}>
      <Explorer />
    </Suspense>
  );
}
