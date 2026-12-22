"use client";

import { useRouter } from "next/navigation";
import { FormEvent, useEffect, useState } from "react";
import { BrandMark, useHealth } from "@/components/session";
import { Field } from "@/components/ui";
import { api, ApiError, createFirstAdmin } from "@/lib/api";

export default function SetupPage() {
  const { demoMode } = useHealth();
  const router = useRouter();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (demoMode) {
      router.replace("/login");
      return;
    }
    api<{ needs_setup: boolean }>("/setup/status", { auth: false })
      .then((s) => !s.needs_setup && router.replace("/login"))
      .catch(() => {});
  }, [router, demoMode]);

  if (demoMode) return null;

  const tooShort = password.length > 0 && password.length < 8;
  const mismatch = confirm.length > 0 && confirm !== password;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (password.length < 8 || mismatch) return;
    setBusy(true);
    setError(null);
    try {
      await createFirstAdmin(username.trim(), password);
      router.replace("/overview");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not reach the gateway");
      setBusy(false);
    }
  }

  return (
    <main className="center-screen">
      <div className="panel auth-card">
        <div className="brand">
          <BrandMark size={30} />
          <span className="brand-name">Gateway</span>
        </div>
        <h1>Create the first admin</h1>
        <p className="muted" style={{ marginTop: 4, marginBottom: 20 }}>
          This gateway has no admin yet. The account you create here manages keys, limits, guardrails and users.
        </p>
        <form className="stack" onSubmit={submit} noValidate>
          <Field label="Username" htmlFor="username">
            <input id="username" className="input" autoComplete="username" required value={username} onChange={(e) => setUsername(e.target.value)} />
          </Field>
          <Field label="Password" htmlFor="password" hint="At least 8 characters." error={tooShort ? "Use at least 8 characters." : null}>
            <input id="password" className="input" type="password" autoComplete="new-password" required value={password}
              onChange={(e) => setPassword(e.target.value)} aria-invalid={tooShort}
              aria-describedby={tooShort ? "password-error" : "password-hint"} />
          </Field>
          <Field label="Confirm password" htmlFor="confirm" error={mismatch ? "The passwords don't match." : null}>
            <input id="confirm" className="input" type="password" autoComplete="new-password" required value={confirm}
              onChange={(e) => setConfirm(e.target.value)} aria-invalid={mismatch} aria-describedby={mismatch ? "confirm-error" : undefined} />
          </Field>
          {error && <p className="error-text" role="alert">{error}</p>}
          <button type="submit" className="btn btn-primary btn-block" style={{ height: 40 }}
            disabled={busy || !username || password.length < 8 || confirm !== password}>
            {busy ? "Creating…" : "Create admin and sign in"}
          </button>
        </form>
      </div>
    </main>
  );
}
