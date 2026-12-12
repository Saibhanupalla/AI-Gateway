"use client";

import { Repeat, Zap } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { dateTime, money, ms, num, time } from "@/lib/format";
import type { RequestRow } from "@/lib/types";
import { Status } from "./ui";

export function RequestsTable({ rows, showUser, longDates }: { rows: RequestRow[]; showUser?: boolean; longDates?: boolean }) {
  const router = useRouter();
  return (
    <div className="table-wrap">
      <table className="data stackable">
        <caption className="sr-only">Requests, newest first. Open a row for its full trace.</caption>
        <thead>
          <tr>
            <th scope="col">Time</th>
            {showUser && <th scope="col">User</th>}
            <th scope="col">Key</th>
            <th scope="col">Model</th>
            <th scope="col" className="num">Tokens</th>
            <th scope="col" className="num">Cost</th>
            <th scope="col" className="num">Latency</th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const href = `/requests/${r.request_id || r.id}`;
            return (
              <tr key={r.id} className="clickable" onClick={(e) => {
                if (!(e.target as HTMLElement).closest("a")) router.push(href);
              }}>
                <td data-label="Time" className="mono">
                  <Link href={href} className="row-link" aria-label={`Request ${r.request_id}, ${dateTime(r.created_at)}`}>
                    {longDates ? dateTime(r.created_at) : time(r.created_at)}
                  </Link>
                </td>
                {showUser && <td data-label="User">{r.username}</td>}
                <td data-label="Key" className="mono">
                  {r.api_key ?? <span className="muted">{r.source === "playground" ? "playground" : "session"}</span>}
                </td>
                <td data-label="Model" className="mono">
                  <span className="row" style={{ gap: 6, flexWrap: "nowrap", justifyContent: "inherit" }}>
                    {r.model ?? r.requested_model ?? "—"}
                    {r.fallback_from && <span title={`Fell back from ${r.fallback_from}`}><Repeat size={13} aria-label={`fell back from ${r.fallback_from}`} /></span>}
                    {r.cache_hit && <span title="Served from cache"><Zap size={13} aria-label="cache hit" /></span>}
                  </span>
                </td>
                <td data-label="Tokens" className="num mono">{num(r.tokens_used)}</td>
                <td data-label="Cost" className="num mono">{r.cache_hit ? "$0.00" : money(r.cost_usd)}</td>
                <td data-label="Latency" className="num mono">{ms(r.latency_ms)}</td>
                <td data-label="Status">
                  <span className="row" style={{ gap: 10, flexWrap: "nowrap", justifyContent: "inherit" }}>
                    <Status status={r.status} error={r.error} />
                    {r.pii_count > 0 && <span className="badge accent">PII masked</span>}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
