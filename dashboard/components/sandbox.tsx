"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { useSession } from "./session";
import { useTour } from "./tour-context";
import css from "./tour.module.css";

const members = [["Alex Morgan", "Engineering"], ["Sarah Chen", "Support"], ["James Wilson", "Marketing"]];
const titles = { users: "Users", keys: "Keys", limits: "Budgets and limits", guardrails: "Guardrails" };

export function Sandbox({ page }: { page: keyof typeof titles }) {
  const { state, update, step, advance } = useTour();
  const { bumpUsage } = useSession();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const keys = page === "keys";
  const limits = page === "limits";

  async function save(limit: number) {
    setSaving(true);
    setError("");
    const body = { limit, protected: !limits || state.protected };
    try {
      await api("/demo/setup", { method: "POST", body });
      update(body);
      bumpUsage();
      if (step === page) advance();
    } catch {
      setError("Couldn’t apply the change. Try again.");
    } finally {
      setSaving(false);
    }
  }
  return <div className="page">
    <h1 className="page-title">{titles[page]}</h1>
    <section className={`panel ${css.setup}`}>
      <div className={css.label}>Session sandbox</div>
      {page === "users" || keys ? <>
        <h2>{keys ? "Team key labels" : "Product team"}</h2>
        <p>Fictional members and inert labels only. Saved in this tab, with no real accounts or credentials.</p>
        {state.team ? members.map(([name, role], i) => <div className={css.member} key={`${name}-${state.keys}`} style={{ animationDelay: `${i * 130}ms` }}>
          <span className="avatar">{name[0]}</span><strong>{name}</strong>
          <code>{keys ? state.keys ? `sandbox-${name.split(" ")[0].toLowerCase()}` : "Not generated" : role}</code>
        </div>) : <p>No members yet. Add Engineering, Support and Marketing in one click.</p>}
        {(keys ? state.keys : state.team) ? <>
          <strong role="status">{keys ? "3 sandbox labels generated" : "3 members added"}</strong>
          {step === page && <button data-tour-target className="btn btn-primary" onClick={advance}>Next →</button>}
        </> : <button data-tour-target className="btn btn-primary" onClick={() =>
          update(keys ? { team: true, keys: true } : { team: true })
        }>{keys ? "Generate 3 sandbox labels" : "Add team of 3"}</button>}
      </> : limits ? <>
        <h2>Request allowance</h2>
        <p>{state.limit ? `Current cap: ${state.limit} requests.` : "Select a cap for this demo session."}</p>
        <p>The public demo still allows at most 20 prompts per session. Shared daily limits also apply.</p>
        <div className={css.actions} data-tour-target>
          {[10,50,100].map(n => <button className={`btn ${state.limit === n ? "btn-primary" : ""}`} key={n} disabled={saving} onClick={() => save(n)}>{n}</button>)}
        </div>
      </> : <>
        <h2>Project Lantern</h2>
        <p>Block incoming prompts containing this fictional project name. Applies only to this sandbox.</p>
        <button data-tour-target className="btn btn-primary" disabled={saving} onClick={() => save(state.limit || 50)}>{state.protected ? "Keep protection enabled" : "Enable block"}</button>
      </>}
      {saving && <p role="status">Applying…</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  </div>;
}
