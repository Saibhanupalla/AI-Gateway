"use client";

import {
  Activity, FlaskConical, Gauge, KeyRound, LayoutGrid, LogOut, Menu, Moon, Settings, ShieldCheck, Sun, Users, Waypoints, X,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ReactNode, useEffect, useRef, useState } from "react";
import { duration, money, num } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Usage } from "@/lib/types";
import { applyTheme, BrandMark, ThemePref, useHealth, useSession } from "./session";

const NAV = [
  { href: "/overview", label: "Overview", icon: LayoutGrid },
  { href: "/requests", label: "Requests", icon: Activity },
  { href: "/playground", label: "Playground", icon: FlaskConical },
  { href: "/keys", label: "Keys", icon: KeyRound },
];

const ADMIN_NAV = [
  { href: "/limits", label: "Limits", icon: Gauge },
  { href: "/guardrails", label: "Guardrails", icon: ShieldCheck },
  { href: "/policies", label: "Policies", icon: Waypoints },
  { href: "/users", label: "Users", icon: Users },
];

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const { isAdmin } = useSession();
  const link = (item: (typeof NAV)[number]) => {
    const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
    return (
      <Link key={item.href} href={item.href} className="nav-link" aria-current={active ? "page" : undefined} onClick={onNavigate}>
        <item.icon aria-hidden />
        {item.label}
      </Link>
    );
  };
  return (
    <nav className="nav" aria-label="Main">
      {NAV.map(link)}
      {isAdmin && (
        <>
          <div className="nav-section">Controls</div>
          {ADMIN_NAV.map(link)}
        </>
      )}
      <hr className="nav-rule" />
      {link({ href: "/settings", label: "Settings", icon: Settings })}
    </nav>
  );
}

function UsageMeter() {
  const { usageVersion } = useSession();
  const { data } = useApi<Usage>(`/users/me/usage?v=${usageVersion}`);
  if (!data) return null;
  const binding = data.limits.find((l) => l.id === data.binding_limit_id);
  const pct = data.percent;
  const tone = pct === null ? "" : pct >= 100 ? "over" : pct >= 80 ? "warn" : "";
  return (
    <div className="usage">
      <div className="usage-btn" tabIndex={0} aria-describedby="usage-pop">
        <div className="usage-row">
          <span>{binding ? `Allowance · per ${binding.window}` : "Today"}</span>
          <strong>{pct === null ? `${num(data.today.requests)} req` : `${Math.round(pct)}%`}</strong>
        </div>
        {pct !== null && (
          <div className={`meter thin ${tone}`} role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, pct)} aria-label="Allowance used">
            <span style={{ width: `${Math.min(100, pct)}%` }} />
          </div>
        )}
      </div>
      <div className="usage-pop" id="usage-pop" role="tooltip">
        {binding ? (
          <>
            <strong>Your fullest limit</strong>
            <dl>
              {binding.max_requests && <><dt>Requests</dt><dd>{num(binding.used_requests)} / {num(binding.max_requests)}</dd></>}
              {binding.max_tokens && <><dt>Tokens</dt><dd>{num(binding.used_tokens)} / {num(binding.max_tokens)}</dd></>}
              <dt>Applies to</dt><dd>{binding.scope}{binding.target ? ` · ${binding.target}` : ""}</dd>
              <dt>Resets in</dt><dd>{duration(binding.resets_in_seconds)}</dd>
            </dl>
          </>
        ) : (
          <span className="muted">No rate limit applies to you.</span>
        )}
        <dl>
          <dt>Today</dt><dd>{num(data.today.requests)} req · {money(data.today.cost_usd)}</dd>
          <dt>All time</dt><dd>{num(data.all_time.requests)} req · {money(data.all_time.cost_usd)}</dd>
        </dl>
      </div>
    </div>
  );
}

function ThemeToggle() {
  const toggle = () => {
    const next: ThemePref = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    localStorage.setItem("gw_theme", next);
    applyTheme(next);
  };
  return (
    <button type="button" className="btn btn-ghost btn-sm btn-icon" onClick={toggle} aria-label="Toggle dark mode" title="Toggle dark mode">
      <Moon aria-hidden className="theme-moon" />
      <Sun aria-hidden className="theme-sun" />
    </button>
  );
}

function SidebarBody({ onNavigate }: { onNavigate?: () => void }) {
  const { me, signOut } = useSession();
  const { demoMode } = useHealth();
  return (
    <div className="sidebar">
      <Link href="/overview" className="brand" onClick={onNavigate} aria-label="AI Gateway home">
        <BrandMark />
        <span className="brand-name">Gateway</span>
      </Link>
      <NavLinks onNavigate={onNavigate} />
      <div className="sidebar-foot">
        <UsageMeter />
        <div className="user-card">
          <span className="avatar" aria-hidden>{me.username.slice(0, 2).toUpperCase()}</span>
          <span className="who">
            <strong>{me.full_name || me.username}</strong>
            <span>{me.role === "admin" ? "Admin" : "Member"}{demoMode ? " · demo" : ""}</span>
          </span>
          <ThemeToggle />
          <button type="button" className="btn btn-ghost btn-sm btn-icon" onClick={signOut} aria-label="Sign out" title="Sign out">
            <LogOut aria-hidden />
          </button>
        </div>
        <div className="version">
          <strong>AI Gateway</strong>v2.0.0
        </div>
      </div>
    </div>
  );
}

function DemoGuide({ expanded }: { expanded: boolean }) {
  const { isAdmin } = useSession();
  return (
    <aside className="notice accent demo-guide" aria-label="Live demo">
      <FlaskConical aria-hidden />
      <div>
        <strong>Shared demo · sample traffic is fictional.</strong> Use fictional data only. Choose local echo to keep prompts off Google’s servers.
        <br />Configuration, users and keys are read-only.
        <details open={expanded}>
          <summary>What to try</summary>
          <ol>
            <li>Open the <Link href="/playground">Playground</Link>, choose “Mask personal data” and send the sample.</li>
            <li>Compare the original and masked prompts in Inspector, then open Full trace to see each check.</li>
            <li>{isAdmin
              ? <>Compare team <Link href="/requests">requests</Link> and inspect the <Link href="/guardrails">guardrails</Link>.</>
              : <>Review your <Link href="/requests">requests</Link>, then sign out and try the admin view.</>}</li>
          </ol>
        </details>
      </div>
    </aside>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { demoMode } = useHealth();
  const [drawer, setDrawer] = useState(false);
  const ref = useRef<HTMLDialogElement>(null);
  const pathname = usePathname();

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (drawer && !d.open) d.showModal();
    if (!drawer && d.open) d.close();
  }, [drawer]);

  return (
    <>
      <a href="#main" className="skip-link">Skip to content</a>
      <div className="shell">
        <aside className="desktop-sidebar" aria-label="Sidebar">
          <SidebarBody />
        </aside>
        <div style={{ minWidth: 0 }}>
          <header className="topbar">
            <Link href="/overview" className="brand" aria-label="AI Gateway home">
              <BrandMark />
              <span className="brand-name">Gateway</span>
            </Link>
            <button type="button" className="btn btn-icon btn-touch" onClick={() => setDrawer(true)} aria-label="Open menu" aria-expanded={drawer}>
              <Menu aria-hidden />
            </button>
          </header>
          <main id="main" className="main" tabIndex={-1} key={pathname}>
            {demoMode && <DemoGuide expanded={pathname === "/overview"} />}
            {children}
          </main>
        </div>
      </div>
      <dialog
        ref={ref}
        className="drawer"
        aria-label="Menu"
        onClose={() => setDrawer(false)}
        onClick={(e) => e.target === ref.current && setDrawer(false)}
      >
        {drawer && (
          <>
            <button type="button" className="btn btn-ghost btn-sm btn-icon drawer-close" onClick={() => setDrawer(false)} aria-label="Close menu" autoFocus>
              <X aria-hidden />
            </button>
            <SidebarBody onNavigate={() => setDrawer(false)} />
          </>
        )}
      </dialog>
    </>
  );
}

export function PageHead({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1 className="page-title">{title}</h1>
        {sub && <p className="page-sub">{sub}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}
