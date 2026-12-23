"use client";

import { Gauge, Pencil, Plus, Trash2 } from "lucide-react";
import { FormEvent, useState } from "react";
import { useHealth, useSession } from "@/components/session";
import { PageHead } from "@/components/shell";
import { ConfirmDialog, Dialog, EmptyState, ErrorState, Field, Switch, TableSkeleton, useToast } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { money, num } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { ApiKeyRow, LimitRow, Overview, UserRow } from "@/lib/types";

type Draft = Omit<LimitRow, "id" | "max_tokens" | "max_requests"> & { id?: number; max_tokens: string; max_requests: string };

const EMPTY: Draft = { scope: "user", target: "", window: "hour", max_tokens: "", max_requests: "100", is_active: true };
const SCOPE_TEXT: Record<string, string> = { user: "One user", department: "A department", key: "One API key", global: "Everyone combined" };

function body(d: Draft) {
  return {
    scope: d.scope,
    target: d.scope === "global" ? null : d.target || null,
    window: d.window,
    max_tokens: Number(d.max_tokens) || null,
    max_requests: Number(d.max_requests) || null,
    is_active: d.is_active,
  };
}

function LimitDialog({ draft, onClose, onSaved }: { draft: Draft | null; onClose: () => void; onSaved: () => void }) {
  const [d, setD] = useState<Draft>(draft ?? EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { data: users } = useApi<UserRow[]>(draft ? "/analytics/users" : null);
  const { data: keys } = useApi<ApiKeyRow[]>(draft ? "/keys?all=true" : null);
  const set = (patch: Partial<Draft>) => setD((x) => ({ ...x, ...patch }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (d.scope !== "global" && !d.target) return setError("Choose who this limit applies to.");
    if (!Number(d.max_requests) && !Number(d.max_tokens)) return setError("Set a request limit, a token limit, or both.");
    setBusy(true);
    setError(null);
    try {
      await api(d.id ? `/admin/rate-limits/${d.id}` : "/admin/rate-limits", { method: d.id ? "PUT" : "POST", body: body(d) });
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={!!draft} onClose={onClose} title={d.id ? "Edit limit" : "New limit"}
      description="Requests over a limit are rejected with 429 before reaching any model."
      footer={<>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="submit" form="limit-form" className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : "Save limit"}</button>
      </>}>
      <form id="limit-form" className="form-grid" onSubmit={submit} noValidate>
        <Field label="Applies to" htmlFor="l-scope">
          <select id="l-scope" className="select" value={d.scope} onChange={(e) => set({ scope: e.target.value as Draft["scope"], target: "" })}>
            {Object.entries(SCOPE_TEXT).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
          </select>
        </Field>
        {d.scope === "user" && (
          <Field label="User" htmlFor="l-target">
            <select id="l-target" className="select" value={d.target ?? ""} onChange={(e) => set({ target: e.target.value })}>
              <option value="">Choose a user…</option>
              {users?.map((u) => <option key={u.id} value={u.username}>{u.username}</option>)}
            </select>
          </Field>
        )}
        {d.scope === "department" && (
          <Field label="Department" htmlFor="l-target">
            <input id="l-target" className="input" value={d.target ?? ""} onChange={(e) => set({ target: e.target.value })} placeholder="e.g. support" />
          </Field>
        )}
        {d.scope === "key" && (
          <Field label="API key" htmlFor="l-target">
            <select id="l-target" className="select" value={d.target ?? ""} onChange={(e) => set({ target: e.target.value })}>
              <option value="">Choose a key…</option>
              {keys?.filter((k) => k.status === "active").map((k) => <option key={k.id} value={String(k.id)}>{k.name} ({k.prefix}…{k.last4})</option>)}
            </select>
          </Field>
        )}
        {d.scope === "global" && <div className="field"><span className="label">&nbsp;</span><span className="hint" style={{ paddingTop: 8 }}>Total across all users and keys.</span></div>}
        <Field label="Window" htmlFor="l-window">
          <select id="l-window" className="select" value={d.window} onChange={(e) => set({ window: e.target.value as Draft["window"] })}>
            <option value="minute">Per minute</option><option value="hour">Per hour</option><option value="day">Per day</option>
          </select>
        </Field>
        <Field label="Max requests" htmlFor="l-req" hint="Empty for no request cap.">
          <input id="l-req" className="input mono" type="number" min={1} value={d.max_requests} onChange={(e) => set({ max_requests: e.target.value })} />
        </Field>
        <Field label="Max tokens" htmlFor="l-tok" hint="Input + output. Empty for no token cap.">
          <input id="l-tok" className="input mono" type="number" min={1} value={d.max_tokens} onChange={(e) => set({ max_tokens: e.target.value })} />
        </Field>
        <div className="field" style={{ justifyContent: "flex-end" }}>
          <label className="row" style={{ minHeight: 36 }}>
            <Switch checked={d.is_active} onChange={(v) => set({ is_active: v })} label="Limit is active" /> Active
          </label>
        </div>
        {error && <p className="error-text full" role="alert">{error}</p>}
      </form>
    </Dialog>
  );
}

import { Sandbox } from "@/components/sandbox";

export default function LimitsPage() {
  const { demoMode } = useHealth();
  const { isAdmin } = useSession();
  if (demoMode && isAdmin) return <Sandbox page="limits" />;
  return <ManagementPage />;
}

function ManagementPage() {
  const { isAdmin } = useSession();
  const { demoMode } = useHealth();
  const toast = useToast();
  const { data, error, reload } = useApi<LimitRow[]>(isAdmin ? "/admin/rate-limits" : null);
  const { data: overview } = useApi<Overview>("/analytics/overview?range=30d");
  const { data: keys } = useApi<ApiKeyRow[]>(isAdmin ? "/keys?all=true" : null);
  const [editing, setEditing] = useState<Draft | null>(null);
  const [deleting, setDeleting] = useState<LimitRow | null>(null);

  if (!isAdmin) return <div className="page"><PageHead title="Limits" /><div className="panel"><ErrorState title="Admins only" error={{ message: "Ask an admin to change limits." }} /></div></div>;

  const keyName = (id: string | null) => {
    const k = keys?.find((x) => String(x.id) === id);
    return k ? `${k.name} (${k.prefix}…${k.last4})` : `key #${id}`;
  };

  async function toggle(l: LimitRow, active: boolean) {
    try {
      await api(`/admin/rate-limits/${l.id}`, { method: "PUT", body: { ...l, is_active: active } });
      reload();
    } catch (e) {
      toast((e as Error).message, "bad");
    }
  }

  async function remove() {
    if (!deleting) return;
    try {
      await api(`/admin/rate-limits/${deleting.id}`, { method: "DELETE" });
      toast("Limit deleted");
      setDeleting(null);
      reload();
    } catch (e) {
      toast((e as Error).message, "bad");
    }
  }

  const month = overview?.month;
  return (
    <div className="page">
      <PageHead title="Budgets and limits" sub="Cap requests and tokens per user, department, key or for everyone."
        actions={<button type="button" disabled={demoMode} className="btn btn-primary" onClick={() => setEditing({ ...EMPTY })}><Plus aria-hidden /> New limit</button>} />

      <section className="panel panel-pad" aria-labelledby="budget-title">
        <div className="row" style={{ alignItems: "flex-start" }}>
          <div className="stack" style={{ gap: 6, flex: "1 1 280px" }}>
            <h2 className="panel-title" id="budget-title">Monthly budget</h2>
            <p className="muted" style={{ fontSize: 13 }}>
              Set with <code>budget.monthly_usd</code> in <code>gateway_config.yaml</code> or the <code>MONTHLY_BUDGET_USD</code> environment variable.
              It drives the overview meter; use limits below to enforce hard caps.
            </p>
          </div>
          <div className="stack" style={{ gap: 8, flex: "1 1 320px" }}>
            <div className="row mono" style={{ fontSize: 22, fontWeight: 600, letterSpacing: "-0.02em" }}>
              {month ? money(month.spent_usd) : "—"}
              <span className="muted" style={{ fontSize: 14, fontWeight: 400 }}>of {month?.budget_usd ? money(month.budget_usd) : "no budget set"}</span>
            </div>
            {month?.budget_usd ? (
              <div className={`meter ${(month.percent ?? 0) >= 100 ? "over" : (month.percent ?? 0) >= 85 ? "warn" : ""}`} role="meter"
                aria-label="Monthly budget used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, month.percent ?? 0)}>
                <span style={{ width: `${Math.min(100, month.percent ?? 0)}%` }} />
              </div>
            ) : null}
          </div>
        </div>
      </section>

      <section className="panel" aria-label="Rate limits">
        {error && !data ? (
          <ErrorState error={error} onRetry={reload} />
        ) : !data ? (
          <TableSkeleton rows={4} cols={6} />
        ) : data.length === 0 ? (
          <EmptyState icon={<Gauge aria-hidden />} title="No limits yet"
            action={!demoMode && <button type="button" className="btn btn-primary" onClick={() => setEditing({ ...EMPTY })}><Plus aria-hidden /> Add a limit</button>}>
            Without limits, anyone with access can spend as much as the providers allow. Start with a per-user hourly cap.
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="data stackable">
              <thead>
                <tr>
                  <th scope="col">Applies to</th>
                  <th scope="col">Window</th>
                  <th scope="col" className="num">Max requests</th>
                  <th scope="col" className="num">Max tokens</th>
                  <th scope="col">Active</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {data.map((l) => (
                  <tr key={l.id}>
                    <td data-label="Applies to">
                      <span className="muted">{l.scope}</span>{" "}
                      <strong style={{ fontWeight: 600 }}>{l.scope === "global" ? "everyone" : l.scope === "key" ? keyName(l.target) : l.target}</strong>
                    </td>
                    <td data-label="Window" className="mono">per {l.window}</td>
                    <td data-label="Max requests" className="num mono">{l.max_requests ? num(l.max_requests) : "—"}</td>
                    <td data-label="Max tokens" className="num mono">{l.max_tokens ? num(l.max_tokens) : "—"}</td>
                    <td data-label="Active"><Switch disabled={demoMode} checked={l.is_active} onChange={(v) => toggle(l, v)} label={`Limit ${l.id} active`} /></td>
                    <td data-label="" className="num">
                      <span className="row" style={{ justifyContent: "flex-end", flexWrap: "nowrap" }}>
                        <button type="button" disabled={demoMode} className="btn btn-ghost btn-sm btn-icon" aria-label={`Edit limit ${l.id}`}
                          onClick={() => setEditing({ ...l, target: l.target ?? "", max_requests: l.max_requests ? String(l.max_requests) : "", max_tokens: l.max_tokens ? String(l.max_tokens) : "" })}>
                          <Pencil aria-hidden />
                        </button>
                        <button type="button" disabled={demoMode} className="btn btn-ghost btn-sm btn-icon" aria-label={`Delete limit ${l.id}`} onClick={() => setDeleting(l)}>
                          <Trash2 aria-hidden />
                        </button>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {editing && <LimitDialog draft={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); toast("Limit saved"); }} />}
      <ConfirmDialog open={!!deleting} onClose={() => setDeleting(null)} onConfirm={remove} title="Delete this limit?"
        body="Requests it covered will no longer be capped by it. Usage history for the limit is cleared." />
    </div>
  );
}
