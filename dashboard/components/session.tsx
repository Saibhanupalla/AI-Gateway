"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { api, apiBase, clearToken, getToken } from "@/lib/api";
import type { Me } from "@/lib/types";

/* ─── Theme ─────────────────────────────────────────────────────────────── */

export type ThemePref = "light" | "dark" | "system";

export function applyTheme(pref: ThemePref) {
  const dark = pref === "dark" || (pref === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

/** Runs before paint (inlined in <head>) so the saved theme never flashes. */
export const THEME_SCRIPT = `try{var p=localStorage.getItem("gw_theme")||"light";var d=p==="dark"||(p==="system"&&matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.dataset.theme=d?"dark":"light"}catch(e){}`;

/* ─── Backend status (the live demo's backend sleeps when idle) ─────────── */

interface Health {
  demoMode: boolean;
}

const HealthCtx = createContext<Health>({ demoMode: false });
export const useHealth = () => useContext(HealthCtx);

export function BackendGate({ children }: { children: ReactNode }) {
  const [health, setHealth] = useState<Health | null>(null);
  const [slow, setSlow] = useState(false);

  useEffect(() => {
    let alive = true;
    let timer: number;
    const started = Date.now();
    const ping = async () => {
      try {
        const base = await apiBase();
        const ctrl = new AbortController();
        const abort = window.setTimeout(() => ctrl.abort(), 8000);
        const res = await fetch(`${base}/health`, { signal: ctrl.signal, cache: "no-store" });
        window.clearTimeout(abort);
        if (!res.ok) throw new Error(String(res.status));
        const body = await res.json();
        if (alive) setHealth({ demoMode: !!body.demo_mode });
      } catch {
        if (!alive) return;
        if (Date.now() - started > 1500) setSlow(true);
        timer = window.setTimeout(ping, 3000);
      }
    };
    const slowTimer = window.setTimeout(() => alive && setSlow(true), 1500);
    ping();
    return () => {
      alive = false;
      window.clearTimeout(timer);
      window.clearTimeout(slowTimer);
    };
  }, []);

  if (!health) {
    return slow ? <WakeScreen /> : <div className="center-screen" aria-busy="true" />;
  }
  return <HealthCtx.Provider value={health}>{children}</HealthCtx.Provider>;
}

function WakeScreen() {
  return (
    <main className="center-screen">
      <div className="wake" role="status" aria-live="polite">
        <BrandMark size={34} />
        <h1 style={{ fontSize: 22, letterSpacing: "-0.02em" }}>Waking the gateway up</h1>
        <p className="muted">
          The live demo can take about a minute to start after being idle.
          We’ll keep retrying automatically.
        </p>
        <div className="wake-bar" aria-hidden />
        <button className="btn" type="button" onClick={() => window.location.reload()}>Retry now</button>
        <p className="muted" style={{ fontSize: 13 }}>
          Meanwhile:{" "}
          <a href="https://github.com/Saibhanupalla/AI-Gateway-Python#readme" target="_blank" rel="noreferrer">
            read how it works in the README
          </a>
          .
        </p>
      </div>
    </main>
  );
}

/* ─── Session ───────────────────────────────────────────────────────────── */

interface Session {
  me: Me;
  isAdmin: boolean;
  usageVersion: number;
  bumpUsage: () => void;
  signOut: () => void;
}

const SessionCtx = createContext<Session | null>(null);

export function useSession(): Session {
  const s = useContext(SessionCtx);
  if (!s) throw new Error("useSession outside SessionProvider");
  return s;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [me, setMe] = useState<Me | null>(null);
  const [usageVersion, setUsageVersion] = useState(0);

  useEffect(() => {
    if (!getToken()) {
      router.replace(`/login?next=${encodeURIComponent(pathname)}`);
      return;
    }
    api<Me>("/users/me/").then(setMe).catch(() => {
      clearToken();
      router.replace("/login");
    });
    // pathname is intentionally excluded: the session loads once per app mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router]);

  const signOut = useCallback(() => {
    clearToken();
    router.replace("/login");
  }, [router]);
  const bumpUsage = useCallback(() => setUsageVersion((v) => v + 1), []);

  if (!me) return <div className="center-screen" aria-busy="true" aria-label="Loading your session" />;
  return (
    <SessionCtx.Provider value={{ me, isAdmin: me.role === "admin", usageVersion, bumpUsage, signOut }}>
      {children}
    </SessionCtx.Provider>
  );
}

export function BrandMark({ size = 26 }: { size?: number }) {
  return (
    <svg className="brand-mark" width={size} height={size} viewBox="0 0 26 26" fill="none" aria-hidden>
      <path d="M3 3v20" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
      <path d="M8.5 5.5 15.5 13l-7 7.5" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M15 5.5 22 13l-7 7.5" stroke="var(--accent)" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
