"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { api, clearToken, getToken } from "@/lib/api";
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

const MAX_CHECKS = 10;

export function BackendGate({ children }: { children: ReactNode }) {
  const [health, setHealth] = useState<Health | null>(null);
  const [attempt, setAttempt] = useState(1);
  const [failure, setFailure] = useState("");

  useEffect(() => {
    const lifetime = new AbortController();
    let timer: number;
    const stop = (message: string) => {
      lifetime.abort();
      window.clearTimeout(deadline);
      window.clearTimeout(timer);
      setFailure(message);
    };
    const timeoutMessage = "The gateway hasn’t responded yet. It may still be starting. Try again in a moment.";
    const deadline = window.setTimeout(() => stop(timeoutMessage), 90000);
    const ping = async (count: number) => {
      const ctrl = new AbortController();
      const abort = window.setTimeout(() => ctrl.abort(), 12000);
      const cancel = () => ctrl.abort();
      lifetime.signal.addEventListener("abort", cancel);
      let message = timeoutMessage;
      try {
        const res = await fetch("/api/gateway/health", { signal: ctrl.signal, cache: "no-store" });
        if (!res.ok) {
          message = `The gateway returned HTTP ${res.status}. Please try again shortly.`;
          throw new Error(message);
        }
        const body = await res.json();
        if (body.status !== "healthy") throw new Error("Not ready");
        window.clearTimeout(deadline);
        if (!lifetime.signal.aborted) setHealth({ demoMode: !!body.demo_mode });
      } catch {
        if (lifetime.signal.aborted) return;
        if (!navigator.onLine) return stop("You’re offline. Reconnect to the internet, then retry.");
        if (count >= MAX_CHECKS) {
          return stop(message === timeoutMessage && !ctrl.signal.aborted
            ? "The connection failed. Check your network or browser content settings, then retry."
            : message);
        }
        timer = window.setTimeout(() => {
          setAttempt(count + 1);
          ping(count + 1);
        }, Math.min(1000 * 2 ** count, 10000));
      } finally {
        window.clearTimeout(abort);
        lifetime.signal.removeEventListener("abort", cancel);
      }
    };
    ping(1);
    return () => {
      lifetime.abort();
      window.clearTimeout(timer);
      window.clearTimeout(deadline);
    };
  }, []);

  if (!health) return <WakeScreen attempt={attempt} failure={failure} />;
  return <HealthCtx.Provider value={health}>{children}</HealthCtx.Provider>;
}

function WakeScreen({ attempt, failure }: { attempt: number; failure: string }) {
  return (
    <main className="center-screen">
      <div className="wake" role="status" aria-live="polite">
        <BrandMark size={34} />
        <h1 style={{ fontSize: 22, letterSpacing: "-0.02em" }}>
          {failure ? "Couldn’t connect" : attempt === 1 ? "Connecting to AI Gateway" : "Starting the gateway"}
        </h1>
        <p className="muted">{failure || "The first visit after a break can take about a minute. This page opens automatically when ready."}</p>
        {!failure && <>
          <div className="wake-bar" aria-hidden />
          <p className="muted mono">Connection check {attempt} of {MAX_CHECKS}</p>
        </>}
        <button className="btn" type="button" onClick={() => window.location.reload()}>Retry now</button>
        <p className="muted" style={{ fontSize: 13 }}>
          Meanwhile:{" "}
          <a href="https://github.com/Saibhanupalla/AI-Gateway#readme" target="_blank" rel="noreferrer">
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
    api<Me>("/users/me").then(setMe).catch(() => {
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
