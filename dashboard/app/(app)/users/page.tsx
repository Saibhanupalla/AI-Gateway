"use client";

import { Pencil, Plus, Users } from "lucide-react";
import Link from "next/link";
import { FormEvent, useState } from "react";
import { useHealth, useSession } from "@/components/session";
import { PageHead } from "@/components/shell";
import { ConfirmDialog, Dialog, EmptyState, ErrorState, Field, TableSkeleton, useToast } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { money, num } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { UserRow } from "@/lib/types";

type Draft = { id?: number; username: string; password: string; full_name: string; email: string; role: string; department: string };
const BLANK: Draft = { username: "", password: "", full_name: "", email: "", role: "user", department: "" };

function UserDialog({ initial, onClose, onSaved }: { initial: Draft; onClose: () => void; onSaved: () => void }) {
  const [d, setD] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<Draft>) => setD((x) => ({ ...x, ...patch }));
  const editing = !!d.id;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!editing && d.username.trim().length < 3) return setError("Usernames need at least 3 characters.");
    if (!editing && d.password.length < 8) return setError("Passwords need at least 8 characters.");
    setBusy(true);
    setError(null);
    try {
      const common = { full_name: d.full_name || null, email: d.email || null, role: d.role, department: d.department || null };
      if (editing) await api(`/users/${d.id}`, { method: "PATCH", body: common });
      else await api("/users", { method: "POST", body: { ...common, username: d.username.trim(), password: d.password } });
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onClose={onClose} title={editing ? `Edit ${d.username}` : "Add a user"}
      description={editing ? undefined : "Share the password with them privately. They can create their own API keys after signing in."}
      footer={<>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="submit" form="user-form" className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : editing ? "Save changes" : "Add user"}</button>
      </>}>
      <form id="user-form" className="form-grid" onSubmit={submit} noValidate>
        {!editing && (
          <>
            <Field label="Username" htmlFor="u-name">
              <input id="u-name" className="input" autoComplete="off" value={d.username} onChange={(e) => set({ username: e.target.value })} />
            </Field>
            <Field label="Password" htmlFor="u-pass" hint="At least 8 characters.">
              <input id="u-pass" className="input" type="password" autoComplete="new-password" value={d.password} onChange={(e) => set({ password: e.target.value })} />
            </Field>
          </>
        )}
        <Field label="Full name" htmlFor="u-full">
          <input id="u-full" className="input" value={d.full_name} onChange={(e) => set({ full_name: e.target.value })} />
        </Field>
        <Field label="Email" htmlFor="u-email">
          <input id="u-email" className="input" type="email" value={d.email} onChange={(e) => set({ email: e.target.value })} />
        </Field>
        <Field label="Role" htmlFor="u-role" hint="Admins manage keys, limits, guardrails and users.">
          <select id="u-role" className="select" value={d.role} onChange={(e) => set({ role: e.target.value })}>
            <option value="user">user</option><option value="admin">admin</option>
          </select>
        </Field>
        <Field label="Department" htmlFor="u-dept" hint="Used by department limits and policies.">
          <input id="u-dept" className="input" value={d.department} onChange={(e) => set({ department: e.target.value })} />
        </Field>
        {error && <p className="error-text full" role="alert">{error}</p>}
      </form>
    </Dialog>
  );
}

import { Sandbox } from "@/components/sandbox";

export default function UsersPage() {
  const { demoMode } = useHealth();
  const { isAdmin } = useSession();
  if (demoMode && isAdmin) return <Sandbox page="users" />;
  return <ManagementPage />;
}

function ManagementPage() {
  const { isAdmin, me } = useSession();
  const { demoMode } = useHealth();
  const toast = useToast();
  const { data, error, reload } = useApi<UserRow[]>(isAdmin ? "/analytics/users" : null);
  const [editing, setEditing] = useState<Draft | null>(null);
  const [disabling, setDisabling] = useState<UserRow | null>(null);

  if (!isAdmin) return <div className="page"><PageHead title="Users" /><div className="panel"><ErrorState title="Admins only" error={{ message: "Ask an admin to manage users." }} /></div></div>;

  async function setDisabled(u: UserRow, disabled: boolean) {
    try {
      await api(`/users/${u.id}`, { method: "PATCH", body: { disabled } });
      toast(disabled ? `${u.username} can no longer sign in or use their keys` : `${u.username} is active again`);
      setDisabling(null);
      reload();
    } catch (e) {
      toast((e as Error).message, "bad");
    }
  }

  return (
    <div className="page">
      <PageHead title="Users" sub="Who can sign in, what they can manage, and what they've spent."
        actions={<button type="button" disabled={demoMode} className="btn btn-primary" onClick={() => setEditing({ ...BLANK })}><Plus aria-hidden /> Add user</button>} />
      <section className="panel" aria-label="Users">
        {error && !data ? (
          <ErrorState error={error} onRetry={reload} />
        ) : !data ? (
          <TableSkeleton rows={4} cols={6} />
        ) : data.length === 0 ? (
          <EmptyState icon={<Users aria-hidden />} title="No users" />
        ) : (
          <div className="table-wrap">
            <table className="data stackable">
              <thead>
                <tr>
                  <th scope="col">User</th>
                  <th scope="col">Role</th>
                  <th scope="col">Department</th>
                  <th scope="col" className="num">Requests</th>
                  <th scope="col" className="num">Tokens</th>
                  <th scope="col" className="num">Spend</th>
                  <th scope="col">Status</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {data.map((u) => (
                  <tr key={u.id} style={{ opacity: u.disabled ? 0.6 : 1 }}>
                    <td data-label="User">
                      <Link href={`/requests?user=${encodeURIComponent(u.username)}`} className="row-link"><strong style={{ fontWeight: 600 }}>{u.username}</strong></Link>
                      {u.full_name && <div className="muted" style={{ fontSize: 12 }}>{u.full_name}</div>}
                    </td>
                    <td data-label="Role"><span className={`badge ${u.role === "admin" ? "solid" : ""}`}>{u.role}</span></td>
                    <td data-label="Department">{u.department ?? <span className="muted">—</span>}</td>
                    <td data-label="Requests" className="num mono">{num(u.total_requests)}</td>
                    <td data-label="Tokens" className="num mono">{num(u.total_tokens)}</td>
                    <td data-label="Spend" className="num mono">{money(u.total_cost_usd)}</td>
                    <td data-label="Status"><span className="status"><span className={`dot ${u.disabled ? "idle" : ""}`} aria-hidden />{u.disabled ? "disabled" : "active"}</span></td>
                    <td data-label="" className="num">
                      <span className="row" style={{ justifyContent: "flex-end", flexWrap: "nowrap" }}>
                        <button type="button" disabled={demoMode} className="btn btn-ghost btn-sm btn-icon" aria-label={`Edit ${u.username}`}
                          onClick={() => setEditing({ id: u.id, username: u.username, password: "", full_name: u.full_name ?? "", email: u.email ?? "", role: u.role, department: u.department ?? "" })}>
                          <Pencil aria-hidden />
                        </button>
                        {u.id !== me.id && (u.disabled
                          ? <button type="button" disabled={demoMode} className="btn btn-sm" onClick={() => setDisabled(u, false)}>Enable</button>
                          : <button type="button" disabled={demoMode} className="btn btn-sm btn-danger" onClick={() => setDisabling(u)}>Disable</button>)}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {editing && <UserDialog initial={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); toast("User saved"); }} />}
      <ConfirmDialog open={!!disabling} onClose={() => setDisabling(null)} onConfirm={() => disabling && setDisabled(disabling, true)}
        confirmLabel="Disable user" title={`Disable ${disabling?.username}?`}
        body="They're signed out on their next request and their API keys stop working. You can enable them again later." />
    </div>
  );
}
