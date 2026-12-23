"use client";

import { Info } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useEffect, useState } from "react";
import { BrandMark, useHealth } from "@/components/session";
import { Field } from "@/components/ui";
import { api, ApiError, demoLogin, getToken, login } from "@/lib/api";
import { safeNext } from "@/lib/redirect";

import { storageKey } from "@/components/tour-context";

function DemoLogin() {
  const router = useRouter();
  const [pending, setPending] = useState<"admin" | "user" | null>(null);
  const [error, setError] = useState("");

  async function enter(role: "admin" | "user") {
    setError("");
    setPending(role);
    try {
      await demoLogin(role);
      sessionStorage.removeItem(storageKey);
      router.replace("/overview");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The gateway may still be waking up. Try again in a moment.");
      setPending(null);
    }
  }

  return (
    <div className="stack">
      <h1>Explore the live demo</h1>
      <p className="muted">Set up a fictional team as an admin, or test a protected prompt as a user. Take the guided tour or explore freely.</p>
      <div className="notice accent">
        <Info aria-hidden />
        <span>Each login starts with an empty sandbox. Use fictional data only: PII detection can miss details. If you use Gemini, Google may use submitted content to improve its products. Local echo stays on the gateway.</span>
      </div>
      {(["admin", "user"] as const).map((role) => (
        <button key={role} type="button" className={`btn btn-block ${role === "admin" ? "btn-primary" : ""}`}
          disabled={!!pending} onClick={() => enter(role)}>
          {pending === role ? "Signing in…" : `Try as ${role}`}
        </button>
      ))}
      {error && <p className="error-text" role="alert">{error}</p>}
    </div>
  );
}

function LoginForm() {
  const { demoMode } = useHealth();
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"), typeof window === "undefined" ? "http://localhost" : window.location.origin);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (getToken()) {
      router.replace(next);
      return;
    }
    if (demoMode) return;
    api<{ needs_setup: boolean }>("/setup/status", { auth: false })
      .then((s) => s.needs_setup && router.replace("/setup"))
      .catch(() => {});
  }, [router, next, demoMode]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password);
      router.replace(next);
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
        {!demoMode && <>
          <h1>Sign in</h1>
          <p className="muted" style={{ marginTop: 4, marginBottom: 20 }}>Use the account your gateway admin gave you.</p>
        </>}
        {params.get("expired") && (
          <div className="notice" role="status" style={{ marginBottom: 16 }}>
            <Info aria-hidden />
            <span>Your session expired. Sign in again to continue where you left off.</span>
          </div>
        )}
        {demoMode ? <DemoLogin /> : <form className="stack" onSubmit={submit} noValidate>
          <Field label="Username" htmlFor="username">
            <input id="username" className="input" autoComplete="username" required autoFocus value={username}
              onChange={(e) => setUsername(e.target.value)} aria-invalid={!!error} />
          </Field>
          <Field label="Password" htmlFor="password">
            <input id="password" className="input" type="password" autoComplete="current-password" required value={password}
              onChange={(e) => setPassword(e.target.value)} aria-invalid={!!error} aria-describedby={error ? "login-error" : undefined} />
          </Field>
          {error && <p className="error-text" id="login-error" role="alert">{error}</p>}
          <button type="submit" className="btn btn-primary btn-block" disabled={busy || !username || !password} style={{ height: 40 }}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>}
        {!demoMode && <p className="auth-foot">Self-hosted AI Gateway · your prompts stay on your server</p>}
      </div>
    </main>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
