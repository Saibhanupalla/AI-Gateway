"use client";

import { Activity, ArrowRight, FlaskConical, KeyRound } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { PipelineStrip, SpendChart } from "@/components/charts";
import { RequestsTable } from "@/components/requests-table";
import { useHealth, useSession } from "@/components/session";
import { PageHead } from "@/components/shell";
import { EmptyState, ErrorState, Segmented, Skeleton, TableSkeleton } from "@/components/ui";
import { money, ms, num } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Overview } from "@/lib/types";

type Range = "24h" | "7d" | "30d";
const RANGE_TEXT: Record<Range, string> = { "24h": "Hourly · 24 hours", "7d": "Daily · 7 days", "30d": "Daily · 30 days" };

function HeroNumber({ value }: { value: number }) {
  const precise = value > 0 && value < 0.01;
  const [whole, cents] = (precise ? value.toFixed(4) : value.toFixed(2)).split(".");
  return (
    <p className="hero-number mono" aria-label={money(value)}>
      ${Number(whole).toLocaleString("en-US")}<span className="cents">.{cents}</span>
    </p>
  );
}

export default function OverviewPage() {
  const { demoMode } = useHealth();
  const { isAdmin, me } = useSession();
  const [range, setRange] = useState<Range>("30d");
  const { data, error, loading, reload } = useApi<Overview>(`/analytics/overview?range=${range}`);

  const month = data?.month;
  const pct = month?.percent ?? null;
  const tone = pct === null ? "" : pct >= 100 ? "over" : pct >= 85 ? "warn" : "";

  return (
    <div className="page">
      <PageHead
        title="Overview"
        sub={isAdmin ? "Every request through the gateway, as it happens." : `Your requests through the gateway, ${me.username}.`}
        actions={
          <>
            <Link href="/playground" className="btn"><FlaskConical aria-hidden /> Playground</Link>
            <Link href="/keys" className="btn btn-primary"><KeyRound aria-hidden /> {demoMode ? "Keys" : "New API key"}</Link>
          </>
        }
      />

      {error && !data ? (
        <div className="panel"><ErrorState error={error} onRetry={reload} /></div>
      ) : (
        <>
          <section className="panel grid-hero" aria-label="Spend">
            <div className="hero" data-tour-target>
              {month ? (
                <>
                  <HeroNumber value={month.spent_usd} />
                  <p className="hero-caption">
                    {isAdmin ? "Spent this month" : "Your spend this month"}
                    {month.budget_usd ? <> · <span className="mono">{Math.round(pct ?? 0)}%</span> of <span className="mono">{money(month.budget_usd)}</span> budget</> : null}
                  </p>
                  {month.budget_usd ? (
                    <div className={`meter ${tone}`} role="meter" aria-label="Monthly budget used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, pct ?? 0)}>
                      <span style={{ width: `${Math.min(100, pct ?? 0)}%` }} />
                    </div>
                  ) : null}
                  <dl className="facts" style={{ marginTop: 6 }}>
                    <dt>Requests this month</dt><dd>{num(month.requests)}</dd>
                    {data && <><dt>p95 latency · {range}</dt><dd>{ms(data.totals.p95_latency_ms)}</dd></>}
                  </dl>
                </>
              ) : (
                <>
                  <Skeleton h={64} w="70%" />
                  <Skeleton h={14} w="55%" />
                  <Skeleton h={10} />
                </>
              )}
            </div>
            <div className="chart">
              <div className="chart-head">
                <h2 className="panel-title">
                  {RANGE_TEXT[range].replace(" ·", data && !data.series.some((p) => p.cost_usd > 0) ? " requests ·" : " spend ·")}
                </h2>
                <Segmented label="Time range" value={range} onChange={setRange}
                  options={[{ value: "24h", label: "24h" }, { value: "7d", label: "7d" }, { value: "30d", label: "30d" }]} />
              </div>
              {data && data.range === range ? <SpendChart series={data.series} range={range} /> : <Skeleton h={210} />}
            </div>
          </section>

          <section className="panel" aria-labelledby="pipeline-title">
            <div className="panel-head">
              <h2 className="panel-title" id="pipeline-title">Request pipeline <small>· last {range}</small></h2>
              <span className="muted" style={{ fontSize: 12.5 }}>Every request passes these checks in order. Select one to see its requests.</span>
            </div>
            {data ? <PipelineStrip p={data.pipeline} /> : <div style={{ padding: 20 }}><Skeleton h={92} /></div>}
          </section>

          <section className="panel" aria-labelledby="recent-title">
            <div className="panel-head" style={{ paddingBottom: 4 }}>
              <h2 className="panel-title" id="recent-title">Recent requests</h2>
              <Link href="/requests" className="btn btn-ghost btn-sm">All requests <ArrowRight aria-hidden /></Link>
            </div>
            {loading && !data ? (
              <TableSkeleton rows={5} cols={7} />
            ) : data && data.recent.length === 0 ? (
              <EmptyState icon={<Activity aria-hidden />} title="No requests yet"
                action={<Link href="/playground" className="btn btn-primary"><FlaskConical aria-hidden /> Send one from the playground</Link>}>
                Send a prompt from the playground, or point any OpenAI SDK at this gateway with an API key. Each request shows up here with its full trace.
              </EmptyState>
            ) : data ? (
              <>
                <RequestsTable rows={data.recent} showUser={isAdmin} />
                <div className="panel-foot">
                  Showing the latest {num(data.recent.length)} · {num(month?.requests ?? 0)} this month ·{" "}
                  <Link href="/requests">View all requests →</Link>
                </div>
              </>
            ) : null}
          </section>
        </>
      )}
    </div>
  );
}
