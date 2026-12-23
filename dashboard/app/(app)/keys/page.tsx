"use client";

import { KeyRound, Plus, TriangleAlert } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { useHealth, useSession } from "@/components/session";
import { PageHead } from "@/components/shell";
import { CodeBlock, ConfirmDialog, CopyButton, Dialog, EmptyState, ErrorState, Field, Segmented, TableSkeleton, useToast } from "@/components/ui";
import { api, apiBase, ApiError } from "@/lib/api";
import { dateTime, money, num, relative } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { ApiKeyRow, Model } from "@/lib/types";

type Created = ApiKeyRow & { key: string };

function CreateKeyDialog({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: (k: Created) => void }) {
  const toast = useToast();
  const { data: models } = useApi<{ data: Model[] }>(open ? "/v1/models" : null);
  const [name, setName] = useState("");
  const [restrict, setRestrict] = useState(false);
  const [allowed, setAllowed] = useState<string[]>([]);
  const [expires, setExpires] = useState("");
  const [limit, setLimit] = useState(false);
  const [win, setWin] = useState<"minute" | "hour" | "day">("minute");
  const [maxReq, setMaxReq] = useState("60");
  const [maxTok, setMaxTok] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      setError("Give the key a name so you can recognise it later.");
      return;
    }
    if (restrict && !allowed.length) {
      setError("Pick at least one model, or allow all models.");
      return;
    }
    if (limit && !Number(maxReq) && !Number(maxTok)) {
      setError("Set a request or token limit, or turn the limit off.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await api<Created>("/keys", {
        method: "POST",
        body: {
          name: name.trim(),
          allowed_models: restrict ? allowed : null,
          expires_at: expires ? new Date(`${expires}T23:59:59`).toISOString() : null,
          rate_limit: limit ? { window: win, max_requests: Number(maxReq) || null, max_tokens: Number(maxTok) || null } : null,
        },
      });
      onCreated(created);
      setName(""); setRestrict(false); setAllowed([]); setExpires(""); setLimit(false);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Could not create the key";
      setError(msg);
      if (!(err instanceof ApiError)) toast(msg, "bad");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onClose={onClose} title="New API key" description="Use it from any OpenAI-compatible SDK. Requests made with it count against your limits."
      footer={<>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="submit" form="create-key" className="btn btn-primary" disabled={busy}>{busy ? "Creating…" : "Create key"}</button>
      </>}>
      <form id="create-key" className="stack" onSubmit={submit} noValidate>
        <Field label="Name" htmlFor="key-name" hint="For example: support-bot production">
          <input id="key-name" className="input" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} autoFocus />
        </Field>
        <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0, gap: 8 }}>
          <legend className="label" style={{ marginBottom: 6 }}>Models</legend>
          <label className="row"><input type="radio" name="restrict" checked={!restrict} onChange={() => setRestrict(false)} /> All models</label>
          <label className="row"><input type="radio" name="restrict" checked={restrict} onChange={() => setRestrict(true)} /> Only these:</label>
          {restrict && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(170px, 1fr))", gap: 6, paddingLeft: 24 }}>
              {(models?.data ?? []).map((m) => (
                <label key={m.id} className="row mono" style={{ fontSize: 12.5, flexWrap: "nowrap" }}>
                  <input type="checkbox" checked={allowed.includes(m.id)}
                    onChange={(e) => setAllowed((a) => (e.target.checked ? [...a, m.id] : a.filter((x) => x !== m.id)))} />
                  {m.id}
                </label>
              ))}
            </div>
          )}
        </fieldset>
        <div className="form-grid">
          <Field label="Expires (optional)" htmlFor="key-exp" hint="Leave empty for no expiry.">
            <input id="key-exp" className="input" type="date" value={expires} min={new Date().toISOString().slice(0, 10)} onChange={(e) => setExpires(e.target.value)} />
          </Field>
          <div className="field">
            <span className="label">Rate limit for this key</span>
            <label className="row" style={{ minHeight: 36 }}><input type="checkbox" checked={limit} onChange={(e) => setLimit(e.target.checked)} /> Limit this key</label>
          </div>
        </div>
        {limit && (
          <div className="form-grid" style={{ gridTemplateColumns: "repeat(3, minmax(0, 1fr))" }}>
            <Field label="Per" htmlFor="key-win">
              <select id="key-win" className="select" value={win} onChange={(e) => setWin(e.target.value as typeof win)}>
                <option value="minute">minute</option><option value="hour">hour</option><option value="day">day</option>
              </select>
            </Field>
            <Field label="Max requests" htmlFor="key-req">
              <input id="key-req" className="input mono" type="number" min={1} value={maxReq} onChange={(e) => setMaxReq(e.target.value)} />
            </Field>
            <Field label="Max tokens" htmlFor="key-tok">
              <input id="key-tok" className="input mono" type="number" min={1} value={maxTok} placeholder="no limit" onChange={(e) => setMaxTok(e.target.value)} />
            </Field>
          </div>
        )}
        {error && <p className="error-text" role="alert">{error}</p>}
      </form>
    </Dialog>
  );
}

function RevealDialog({ created, onClose }: { created: Created | null; onClose: () => void }) {
  const [base, setBase] = useState("");
  useEffect(() => {
    apiBase().then(setBase);
  }, []);
  return (
    <Dialog open={!!created} onClose={onClose} wide title="Copy your new key now"
      description="This is the only time the full key is shown. The gateway stores just a hash of it."
      footer={<button type="button" className="btn btn-primary" onClick={onClose}>I&apos;ve stored it</button>}>
      {created && (
        <>
          <div className="secret">
            <span style={{ flex: 1 }}>{created.key}</span>
            <CopyButton text={created.key} label="Copy key" />
          </div>
          <div className="notice"><TriangleAlert aria-hidden /><span>If you lose it, revoke it and create a new one.</span></div>
          <CodeBlock label="Python example" code={`from openai import OpenAI

client = OpenAI(base_url="${base}/v1", api_key="${created.key}")
print(client.chat.completions.create(
    model="${created.allowed_models?.[0] ?? "demo/echo"}",
    messages=[{"role": "user", "content": "Hello!"}],
).choices[0].message.content)`} />
        </>
      )}
    </Dialog>
  );
}

import { Sandbox } from "@/components/sandbox";

export default function KeysPage() {
  const { demoMode } = useHealth();
  const { isAdmin } = useSession();
  if (demoMode && isAdmin) return <Sandbox page="keys" />;
  return <ManagementPage />;
}

function ManagementPage() {
  const { isAdmin, bumpUsage } = useSession();
  const { demoMode } = useHealth();
  const toast = useToast();
  const [scope, setScope] = useState<"mine" | "all">("mine");
  const { data, error, reload } = useApi<ApiKeyRow[]>(`/keys${scope === "all" ? "?all=true" : ""}`);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<Created | null>(null);
  const [revoking, setRevoking] = useState<ApiKeyRow | null>(null);
  const [busy, setBusy] = useState(false);

  async function revoke() {
    if (!revoking) return;
    setBusy(true);
    try {
      await api(`/keys/${revoking.id}`, { method: "DELETE" });
      toast(`Revoked "${revoking.name}". Apps using it will get 401 from now on.`);
      setRevoking(null);
      reload();
      bumpUsage();
    } catch (e) {
      toast((e as Error).message, "bad");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page">
      <PageHead
        title="API keys"
        sub="Give each app its own key: scope it to models, cap it, and revoke it without touching the others."
        actions={<>
          {isAdmin && <Segmented label="Show keys" value={scope} onChange={setScope} options={[{ value: "mine", label: "Mine" }, { value: "all", label: "Everyone's" }]} />}
          <button type="button" disabled={demoMode} className="btn btn-primary" onClick={() => setCreating(true)}><Plus aria-hidden /> New key</button>
        </>}
      />
      <section className="panel" aria-label="Keys">
        {error && !data ? (
          <ErrorState error={error} onRetry={reload} />
        ) : !data ? (
          <TableSkeleton rows={4} cols={6} />
        ) : data.length === 0 ? (
          <EmptyState icon={<KeyRound aria-hidden />} title="No API keys yet"
            action={!demoMode && <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}><Plus aria-hidden /> Create your first key</button>}>
            Keys let your apps call the gateway with any OpenAI SDK. Each key gets its own usage, limits and audit trail.
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="data stackable">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Key</th>
                  {scope === "all" && <th scope="col">Owner</th>}
                  <th scope="col">Models</th>
                  <th scope="col">Limit</th>
                  <th scope="col">Last used</th>
                  <th scope="col" className="num">Requests</th>
                  <th scope="col" className="num">Cost</th>
                  <th scope="col">Status</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {data.map((k) => (
                  <tr key={k.id} style={{ opacity: k.status === "active" ? 1 : 0.6 }}>
                    <td data-label="Name"><strong style={{ fontWeight: 600 }}>{k.name}</strong></td>
                    <td data-label="Key" className="mono">{k.prefix}…{k.last4}</td>
                    {scope === "all" && <td data-label="Owner">{k.owner}</td>}
                    <td data-label="Models" className="mono" title={k.allowed_models?.join(", ")}>
                      {k.allowed_models ? (k.allowed_models.length > 2 ? `${k.allowed_models.slice(0, 2).join(", ")} +${k.allowed_models.length - 2}` : k.allowed_models.join(", ")) : <span className="muted">all</span>}
                    </td>
                    <td data-label="Limit" className="mono">
                      {k.rate_limit ? [k.rate_limit.max_requests && `${num(k.rate_limit.max_requests)} req`, k.rate_limit.max_tokens && `${num(k.rate_limit.max_tokens)} tok`].filter(Boolean).join(" · ") + ` / ${k.rate_limit.window}` : <span className="muted">none</span>}
                    </td>
                    <td data-label="Last used" title={dateTime(k.last_used_at)}>{relative(k.last_used_at)}</td>
                    <td data-label="Requests" className="num mono">{num(k.usage.requests)}</td>
                    <td data-label="Cost" className="num mono">{money(k.usage.cost_usd)}</td>
                    <td data-label="Status">
                      <span className="status"><span className={`dot ${k.status === "active" ? "" : k.status === "expired" ? "warn" : "idle"}`} aria-hidden />{k.status}</span>
                    </td>
                    <td data-label="" className="num">
                      {k.status !== "revoked" && (
                        <button type="button" disabled={demoMode} className="btn btn-sm btn-danger" onClick={() => setRevoking(k)} aria-label={`Revoke key ${k.name}`}>Revoke</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <CreateKeyDialog open={creating} onClose={() => setCreating(false)} onCreated={(k) => {
        setCreating(false);
        setCreated(k);
        reload();
      }} />
      <RevealDialog created={created} onClose={() => setCreated(null)} />
      <ConfirmDialog open={!!revoking} onClose={() => setRevoking(null)} onConfirm={revoke} busy={busy} confirmLabel="Revoke key"
        title={`Revoke "${revoking?.name}"?`}
        body={<>Any app using <span className="mono">{revoking?.prefix}…{revoking?.last4}</span> will be rejected immediately. This can&apos;t be undone.</>} />
    </div>
  );
}
