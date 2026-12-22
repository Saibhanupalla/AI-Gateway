"use client";

import { Plus } from "lucide-react";
import { FormEvent, Fragment, useEffect, useState } from "react";
import { applyTheme, ThemePref, useHealth, useSession } from "@/components/session";
import { PageHead } from "@/components/shell";
import { ConfirmDialog, Dialog, ErrorState, Field, Segmented, Skeleton, TableSkeleton, useToast } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { dateTime, ENTITY_LABEL } from "@/lib/format";
import { useApi } from "@/lib/hooks";

interface GatewayConfig {
  demo_mode: boolean;
  providers: Record<string, { type: string; models: string[]; enabled: boolean; requires_key: boolean; has_key: boolean | null; base_url: string | null }>;
  routing: { default_model: string; fallbacks: Record<string, string[]>; retry_max_attempts: number };
  cache: { enabled: boolean; ttl_seconds: number };
  pii: { entities: string[]; restore_pii: boolean };
  cors_origins: string[];
}

interface ProviderKey { id: number; provider: string; key_name: string; is_active: boolean; created_by: string; created_at: string; key_preview: string | null }
interface AuditRow { id: number; username: string | null; action: string; details: string | null; timestamp: string }

function ThemeSetting() {
  const [pref, setPref] = useState<ThemePref>("light");
  useEffect(() => {
    const id = window.setTimeout(() => setPref((localStorage.getItem("gw_theme") as ThemePref) || "light"), 0);
    return () => window.clearTimeout(id);
  }, []);
  return (
    <Segmented label="Theme" value={pref} onChange={(v) => { setPref(v); localStorage.setItem("gw_theme", v); applyTheme(v); }}
      options={[{ value: "light", label: "Light" }, { value: "dark", label: "Dark" }, { value: "system", label: "System" }]} />
  );
}

function ProviderKeyDialog({ open, providers, onClose, onSaved }: { open: boolean; providers: string[]; onClose: () => void; onSaved: () => void }) {
  const [provider, setProvider] = useState(providers[0] ?? "");
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim() || key.length < 8) return setError("Enter a name and the full API key.");
    setBusy(true);
    setError(null);
    try {
      await api("/admin/provider-keys", { method: "POST", body: { provider: provider || providers[0], key_name: name.trim(), api_key: key } });
      setName(""); setKey("");
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onClose={onClose} title="Add a provider key"
      description="Stored encrypted in the gateway database. Environment variables take precedence when both are set."
      footer={<>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="submit" form="pk-form" className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : "Save key"}</button>
      </>}>
      <form id="pk-form" className="stack" onSubmit={submit} noValidate>
        <Field label="Provider" htmlFor="pk-provider">
          <select id="pk-provider" className="select" value={provider || providers[0]} onChange={(e) => setProvider(e.target.value)}>
            {providers.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </Field>
        <Field label="Name" htmlFor="pk-name"><input id="pk-name" className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="production" /></Field>
        <Field label="API key" htmlFor="pk-key"><input id="pk-key" className="input mono" type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} /></Field>
        {error && <p className="error-text" role="alert">{error}</p>}
      </form>
    </Dialog>
  );
}

function AdminSettings() {
  const toast = useToast();
  const { demoMode } = useHealth();
  const { data: cfg, error, reload } = useApi<GatewayConfig>("/gateway/config");
  const { data: pkeys, reload: reloadKeys } = useApi<ProviderKey[]>("/admin/provider-keys");
  const [auditPage, setAuditPage] = useState(0);
  const { data: audit } = useApi<AuditRow[]>(`/audit_logs?limit=20&offset=${auditPage * 20}`);
  const [adding, setAdding] = useState(false);
  const [revoking, setRevoking] = useState<ProviderKey | null>(null);

  if (error && !cfg) return <div className="panel"><ErrorState error={error} onRetry={reload} /></div>;

  async function revoke() {
    if (!revoking) return;
    try {
      await api(`/admin/provider-keys/${revoking.id}`, { method: "DELETE" });
      toast("Provider key revoked");
      setRevoking(null);
      reloadKeys();
      reload();
    } catch (e) {
      toast((e as Error).message, "bad");
    }
  }

  const providers = cfg ? Object.entries(cfg.providers) : [];
  const activeKeys = (pkeys ?? []).filter((k) => k.is_active);
  return (
    <>
      <section className="panel" aria-labelledby="prov-title">
        <div className="panel-head">
          <h2 className="panel-title" id="prov-title">Providers</h2>
          <span className="muted" style={{ fontSize: 12.5 }}>From <code>gateway_config.yaml</code>. Keys come from environment variables or are stored below.</span>
        </div>
        {!cfg ? <TableSkeleton rows={4} cols={4} /> : (
          <div className="table-wrap">
            <table className="data stackable">
              <thead><tr><th scope="col">Provider</th><th scope="col">Type</th><th scope="col">Models</th><th scope="col">Status</th></tr></thead>
              <tbody>
                {providers.map(([name, p]) => {
                  const ready = p.enabled && (!p.requires_key || p.has_key);
                  return (
                    <tr key={name}>
                      <td data-label="Provider"><strong style={{ fontWeight: 600 }}>{name}</strong></td>
                      <td data-label="Type" className="mono">{p.type}</td>
                      <td data-label="Models" className="mono" style={{ fontSize: 12.5 }}>{p.models.join(", ")}</td>
                      <td data-label="Status">
                        <span className="status">
                          <span className={`dot ${ready ? "" : p.enabled ? "warn" : "idle"}`} aria-hidden />
                          {!p.enabled ? "disabled" : ready ? "ready" : "no API key"}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel" aria-labelledby="pk-title">
        <div className="panel-head" style={{ paddingBottom: 12 }}>
          <h2 className="panel-title" id="pk-title">Stored provider keys</h2>
          <button type="button" className="btn btn-sm" onClick={() => setAdding(true)} disabled={demoMode} title={demoMode ? "Disabled in the live demo" : undefined}>
            <Plus aria-hidden /> Add key
          </button>
        </div>
        {activeKeys.length === 0 ? (
          <p className="muted" style={{ padding: "0 20px 18px", fontSize: 13 }}>None stored. Providers use their environment variables (for example <code>OPENAI_API_KEY</code>).</p>
        ) : (
          <div className="table-wrap">
            <table className="data stackable">
              <thead><tr><th scope="col">Provider</th><th scope="col">Name</th><th scope="col">Key</th><th scope="col">Added</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {activeKeys.map((k) => (
                  <tr key={k.id}>
                    <td data-label="Provider">{k.provider}</td>
                    <td data-label="Name">{k.key_name}</td>
                    <td data-label="Key" className="mono">{k.key_preview}</td>
                    <td data-label="Added">{dateTime(k.created_at)} · {k.created_by}</td>
                    <td data-label="" className="num"><button type="button" disabled={demoMode} className="btn btn-sm btn-danger" onClick={() => setRevoking(k)}>Revoke</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="cols-2">
        <section className="panel panel-pad stack" aria-labelledby="routing-title">
          <h2 className="panel-title" id="routing-title">Routing</h2>
          {!cfg ? <Skeleton h={80} /> : (
            <dl className="facts">
              <dt>Default model</dt><dd>{cfg.routing.default_model}</dd>
              <dt>Attempts per provider</dt><dd>{cfg.routing.retry_max_attempts}</dd>
              {Object.entries(cfg.routing.fallbacks).map(([from, to]) => (
                <Fragment key={from}><dt>Fallback for <span className="mono">{from}</span></dt><dd>{to.join(" → ")}</dd></Fragment>
              ))}
            </dl>
          )}
        </section>
        <section className="panel panel-pad stack" aria-labelledby="privacy-title">
          <h2 className="panel-title" id="privacy-title">Cache and privacy</h2>
          {!cfg ? <Skeleton h={80} /> : (
            <>
              <dl className="facts">
                <dt>Response cache</dt><dd>{cfg.cache.enabled ? `on · ${Math.round(cfg.cache.ttl_seconds / 60)} min` : "off"}</dd>
                <dt>Restore PII in replies</dt><dd>{cfg.pii.restore_pii ? "yes, for the caller only" : "no"}</dd>
                <dt>Allowed browser origins</dt><dd>{cfg.cors_origins.length ? cfg.cors_origins.join(", ") : "none"}</dd>
              </dl>
              <div className="row">{cfg.pii.entities.map((e) => <span key={e} className="badge accent">{ENTITY_LABEL[e] ?? e}</span>)}</div>
            </>
          )}
        </section>
      </div>

      <section className="panel" aria-labelledby="audit-title">
        <div className="panel-head" style={{ paddingBottom: 6 }}>
          <h2 className="panel-title" id="audit-title">Audit log</h2>
          <span className="row">
            <button type="button" className="btn btn-sm" disabled={auditPage === 0} onClick={() => setAuditPage((p) => p - 1)}>Newer</button>
            <button type="button" className="btn btn-sm" disabled={(audit?.length ?? 0) < 20} onClick={() => setAuditPage((p) => p + 1)}>Older</button>
          </span>
        </div>
        {!audit ? <TableSkeleton rows={5} cols={4} /> : (
          <div className="table-wrap">
            <table className="data stackable">
              <thead><tr><th scope="col">Time</th><th scope="col">Who</th><th scope="col">Action</th><th scope="col">Details</th></tr></thead>
              <tbody>
                {audit.map((a) => (
                  <tr key={a.id}>
                    <td data-label="Time" className="mono">{dateTime(a.timestamp)}</td>
                    <td data-label="Who">{a.username ?? "—"}</td>
                    <td data-label="Action" className="mono">{a.action}</td>
                    <td data-label="Details" className="mono muted" style={{ fontSize: 12, maxWidth: 420, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={a.details ?? undefined}>{a.details}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ProviderKeyDialog open={adding} providers={providers.filter(([, p]) => p.requires_key).map(([n]) => n)} onClose={() => setAdding(false)}
        onSaved={() => { setAdding(false); reloadKeys(); reload(); toast("Provider key saved"); }} />
      <ConfirmDialog open={!!revoking} onClose={() => setRevoking(null)} onConfirm={revoke} confirmLabel="Revoke"
        title={`Revoke ${revoking?.provider} key "${revoking?.key_name}"?`}
        body="Requests to this provider will use its environment variable, or fail if none is set." />
    </>
  );
}

export default function SettingsPage() {
  const { me, isAdmin } = useSession();
  return (
    <div className="page">
      <PageHead title="Settings" sub={isAdmin ? "How this gateway is configured." : "Your preferences."} />
      <section className="panel panel-pad" aria-labelledby="pref-title">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div>
            <h2 className="panel-title" id="pref-title">Appearance</h2>
            <p className="muted" style={{ fontSize: 13 }}>Signed in as <strong>{me.username}</strong> ({me.role}{me.department ? ` · ${me.department}` : ""}).</p>
          </div>
          <ThemeSetting />
        </div>
      </section>
      {isAdmin && <AdminSettings />}
    </div>
  );
}
