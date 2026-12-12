"use client";

import { Info } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useEffect, useState } from "react";
import { BrandMark } from "@/components/session";
import { Field } from "@/components/ui";
import { api, ApiError, getToken, login } from "@/lib/api";

function safeNext(next: string | null) {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/overview";
}

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (getToken()) {
      router.replace(next);
      return;
    }
    api<{ needs_setup: boolean }>("/setup/status", { auth: false })
      .then((s) => s.needs_setup && router.replace("/setup"))
      .catch(() => {});
  }, [router, next]);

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
        <h1>Sign in</h1>
        <p className="muted" style={{ marginTop: 4, marginBottom: 20 }}>Use the account your gateway admin gave you.</p>
        {params.get("expired") && (
          <div className="notice" role="status" style={{ marginBottom: 16 }}>
            <Info aria-hidden />
            <span>Your session expired. Sign in again to continue where you left off.</span>
          </div>
        )}
        <form className="stack" onSubmit={submit} noValidate>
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
        </form>
        <p className="auth-foot">Self-hosted AI Gateway · your prompts stay on your server</p>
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
