"use client";

import { Pencil, Plus, Trash2, Waypoints } from "lucide-react";
import { FormEvent, useState } from "react";
import { useHealth, useSession } from "@/components/session";
import { PageHead } from "@/components/shell";
import { ConfirmDialog, Dialog, EmptyState, ErrorState, Field, Switch, TableSkeleton, useToast } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import type { PolicyRow } from "@/lib/types";

type Draft = { id?: number; effect: "allow" | "deny"; resource: string; action: string; target_role: string; target_department: string; is_active: boolean };
const BLANK: Draft = { effect: "deny", resource: "prompt", action: "create", target_role: "", target_department: "", is_active: true };

function who(p: { target_role: string | null; target_department: string | null }) {
  const parts = [p.target_role && `role ${p.target_role}`, p.target_department && `department ${p.target_department}`].filter(Boolean);
  return parts.length ? parts.join(" in ") : "everyone";
}

function PolicyDialog({ initial, onClose, onSaved }: { initial: Draft; onClose: () => void; onSaved: () => void }) {
  const [d, setD] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<Draft>) => setD((x) => ({ ...x, ...patch }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(d.id ? `/admin/policies/${d.id}` : "/admin/policies", {
        method: d.id ? "PUT" : "POST",
        body: { effect: d.effect, resource: d.resource || null, action: d.action || null, target_role: d.target_role || null,
          target_department: d.target_department || null, is_active: d.is_active },
      });
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onClose={onClose} title={d.id ? "Edit policy" : "New policy"}
      description="Deny rules stop matching requests with 403 before anything else runs. Allow rules document intent; deny always wins."
      footer={<>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="submit" form="policy-form" className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : "Save policy"}</button>
      </>}>
      <form id="policy-form" className="form-grid" onSubmit={submit} noValidate>
        <Field label="Effect" htmlFor="p-effect">
          <select id="p-effect" className="select" value={d.effect} onChange={(e) => set({ effect: e.target.value as Draft["effect"] })}>
            <option value="deny">Deny</option><option value="allow">Allow</option>
          </select>
        </Field>
        <Field label="Role" htmlFor="p-role">
          <select id="p-role" className="select" value={d.target_role} onChange={(e) => set({ target_role: e.target.value })}>
            <option value="">Any role</option><option value="user">user</option><option value="admin">admin</option>
          </select>
        </Field>
        <Field label="Department" htmlFor="p-dept" hint="Empty matches every department.">
          <input id="p-dept" className="input" value={d.target_department} onChange={(e) => set({ target_department: e.target.value })} />
        </Field>
        <div className="field" style={{ justifyContent: "flex-end" }}>
          <label className="row" style={{ minHeight: 36 }}><Switch checked={d.is_active} onChange={(v) => set({ is_active: v })} label="Policy is active" /> Active</label>
        </div>
        <details className="full">
          <summary className="label" style={{ cursor: "pointer" }}>Resource and action</summary>
          <div className="form-grid" style={{ marginTop: 10 }}>
            <Field label="Resource" htmlFor="p-res" hint="The gateway checks resource “prompt”.">
              <input id="p-res" className="input mono" value={d.resource} onChange={(e) => set({ resource: e.target.value })} />
            </Field>
            <Field label="Action" htmlFor="p-act" hint="The gateway checks action “create”.">
              <input id="p-act" className="input mono" value={d.action} onChange={(e) => set({ action: e.target.value })} />
            </Field>
          </div>
        </details>
        {error && <p className="error-text full" role="alert">{error}</p>}
      </form>
    </Dialog>
  );
}

export default function PoliciesPage() {
  const { isAdmin } = useSession();
  const { demoMode } = useHealth();
  const toast = useToast();
  const { data, error, reload } = useApi<PolicyRow[]>(isAdmin ? "/admin/policies" : null);
  const [editing, setEditing] = useState<Draft | null>(null);
  const [deleting, setDeleting] = useState<PolicyRow | null>(null);

  if (!isAdmin) return <div className="page"><PageHead title="Policies" /><div className="panel"><ErrorState title="Admins only" error={{ message: "Ask an admin to change policies." }} /></div></div>;

  async function toggle(p: PolicyRow, active: boolean) {
    try {
      await api(`/admin/policies/${p.id}`, { method: "PUT", body: { ...p, is_active: active } });
      reload();
    } catch (e) {
      toast((e as Error).message, "bad");
    }
  }

  async function remove() {
    if (!deleting) return;
    try {
      await api(`/admin/policies/${deleting.id}`, { method: "DELETE" });
      toast("Policy deleted");
      setDeleting(null);
      reload();
    } catch (e) {
      toast((e as Error).message, "bad");
    }
  }

  return (
    <div className="page">
      <PageHead title="Policies" sub="Decide who may send prompts at all, by role or department."
        actions={<button type="button" disabled={demoMode} className="btn btn-primary" onClick={() => setEditing({ ...BLANK })}><Plus aria-hidden /> New policy</button>} />
      <section className="panel" aria-label="Policies">
        {error && !data ? (
          <ErrorState error={error} onRetry={reload} />
        ) : !data ? (
          <TableSkeleton rows={3} cols={5} />
        ) : data.length === 0 ? (
          <EmptyState icon={<Waypoints aria-hidden />} title="No policies"
            action={!demoMode && <button type="button" className="btn" onClick={() => setEditing({ ...BLANK })}><Plus aria-hidden /> Add a policy</button>}>
            Everyone with an account or key can send prompts. Add a deny rule to shut a role or department out.
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="data stackable">
              <thead>
                <tr>
                  <th scope="col">Effect</th>
                  <th scope="col">Who</th>
                  <th scope="col">Resource · action</th>
                  <th scope="col">Active</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {data.map((p) => (
                  <tr key={p.id}>
                    <td data-label="Effect"><span className={`badge ${p.effect === "deny" ? "bad" : "ok"}`}>{p.effect}</span></td>
                    <td data-label="Who">{who(p)}</td>
                    <td data-label="Resource · action" className="mono">{p.resource || "*"} · {p.action || "*"}</td>
                    <td data-label="Active"><Switch disabled={demoMode} checked={p.is_active} onChange={(v) => toggle(p, v)} label={`Policy ${p.id} active`} /></td>
                    <td data-label="" className="num">
                      <span className="row" style={{ justifyContent: "flex-end", flexWrap: "nowrap" }}>
                        <button type="button" disabled={demoMode} className="btn btn-ghost btn-sm btn-icon" aria-label={`Edit policy ${p.id}`}
                          onClick={() => setEditing({ id: p.id, effect: p.effect, resource: p.resource ?? "", action: p.action ?? "", target_role: p.target_role ?? "", target_department: p.target_department ?? "", is_active: p.is_active })}>
                          <Pencil aria-hidden />
                        </button>
                        <button type="button" disabled={demoMode} className="btn btn-ghost btn-sm btn-icon" aria-label={`Delete policy ${p.id}`} onClick={() => setDeleting(p)}><Trash2 aria-hidden /></button>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {editing && <PolicyDialog initial={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); toast("Policy saved"); }} />}
      <ConfirmDialog open={!!deleting} onClose={() => setDeleting(null)} onConfirm={remove} title="Delete this policy?"
        body={deleting ? `The ${deleting.effect} rule for ${who(deleting)} will stop applying immediately.` : ""} />
    </div>
  );
}
