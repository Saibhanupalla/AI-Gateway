"use client";

import { usePathname, useRouter } from "next/navigation";
import { ReactNode, useEffect, useState } from "react";
import { demoLogin } from "@/lib/api";
import { useSession } from "./session";
import { initial, State, storageKey, TourContext } from "./tour-context";
import css from "./tour.module.css";

const guide = {
  welcome: ["/overview", "Welcome to your sandbox", ""],
  overview: ["/overview", "Start with a clean slate", "Only your session’s traffic appears here. Come back after testing to see what changed."],
  users: ["/users", "Bring your team on board", "Add Alex, Sarah and James together. These fictional members exist only in this tab."],
  keys: ["/keys", "Give each member a key", "Generate three sandbox labels to see how ownership works. These labels cannot authenticate."],
  limits: ["/limits", "Set a request cap", "Choose a limit to apply to your sandbox traffic."],
  guardrails: ["/guardrails", "Keep a project private", "Enable the rule to stop prompts mentioning Project Lantern before they reach a model."],
  send: ["/playground", "Send a safe prompt", "Run the fictional example through the gateway. Look for the masked details in the result."],
  block: ["/playground", "Test the guardrail", "Send the Project Lantern example. The gateway should stop it before it leaves."],
  cache: ["/playground", "Reuse the first reply", "Repeat the safe request to see how a cache hit avoids another model call."],
  requests: ["/requests", "Investigate the block", "Open the highlighted blocked request to see exactly where it stopped."],
  trace: ["", "Read the trace", "Find the guardrail decision. The pipeline stopped there, before the model could receive the prompt."],
  finish: ["/overview", "Your traffic, measured", "These numbers come from your own requests. Try another prompt or review the full history."],
} as const;
type Step = keyof typeof guide;
const admin: Step[] = ["welcome","overview","users","keys","limits","guardrails","send","block","cache","requests","trace","finish"];
const member: Step[] = ["welcome","send","block","requests","trace","finish"];

function Spotlight({ step }: { step: Step }) {
  const [rect, setRect] = useState<DOMRect>();
  useEffect(() => {
    let target: Element | null = null;
    let frame: number;
    function measure() {
      const panel = document.querySelector("[data-tour-target]");
      const el = panel && panel.clientHeight > window.innerHeight * .45
        ? panel.querySelector("button.btn-primary, a.btn-primary") ?? panel : panel;
      if (el && el !== target) {
        target = el;
        el.scrollIntoView({ block: "center", inline: "nearest" });
      }
      setRect(el?.getBoundingClientRect());
    }
    function schedule() {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(measure);
    }
    const observer = new MutationObserver(schedule);
    observer.observe(document.getElementById("main")!, { childList: true, subtree: true, attributes: true });
    window.addEventListener("scroll", schedule, true);
    window.addEventListener("resize", schedule);
    window.addEventListener("animationend", schedule);
    schedule();
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      window.removeEventListener("scroll", schedule, true);
      window.removeEventListener("resize", schedule);
      window.removeEventListener("animationend", schedule);
    };
  }, [step]);
  if (!rect) return null;
  return <div aria-hidden data-low={rect.top > window.innerHeight - rect.bottom} className={css.ring} style={{ top: rect.top - 5, left: rect.left - 5, width: rect.width + 10, height: rect.height + 10 }} />;
}

export function LiveTour({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  const { isAdmin } = useSession();
  const path = usePathname();
  const router = useRouter();
  const steps = isAdmin ? admin : member;
  const [state, setState] = useState<State>(() => {
    if (enabled && typeof window !== "undefined") {
      try { return { ...initial, ...JSON.parse(sessionStorage.getItem(storageKey) || "{}") }; } catch {}
    }
    return initial;
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const step = steps[state.index] ?? "welcome";
  const [route, title, text] = guide[step];
  const active = enabled && !state.paused && (route ? path === route : path.startsWith("/requests/"));

  useEffect(() => {
    if (enabled) sessionStorage.setItem(storageKey, JSON.stringify(state));
  }, [enabled, state]);
  if (active && step === "trace" && state.detail !== path)
    setState({ ...state, detail: path });

  if (!enabled) return children;
  function update(patch: Partial<State>) {
    setState(prev => ({ ...prev, ...patch }));
  }
  function go(index: number, clicked = false) {
    const next = steps[index];
    if (!next) return;
    update({ index, paused: false });
    const dest = guide[next][0] || (!clicked && state.detail);
    if (dest && dest !== path) router.push(dest);
  }
  function advance() {
    if (active) go(state.index + 1, step === "requests");
  }
  async function restart() {
    setBusy(true);
    setError("");
    try {
      await demoLogin(isAdmin ? "admin" : "user");
      sessionStorage.removeItem(storageKey);
      window.location.replace("/overview");
    } catch {
      setError("Couldn’t restart. Please retry.");
      setBusy(false);
    }
  }
  const welcome = step === "welcome";
  const finish = step === "finish";
  const pause = () => update({ paused: true });
  const restartButton = <button className="btn btn-sm" disabled={busy} onClick={restart}>{busy ? "Starting…" : "Restart tour"}</button>;
  return <TourContext.Provider value={{ step: active ? step : "", advance, state, update }}>
    {children}
    {active && !welcome && <Spotlight key={step} step={step} />}
    {active && welcome && <div className={css.veil} onClick={pause} />}
    <aside aria-label="Sandbox tour" className={`${css.card} ${!active ? css.small : welcome ? css.welcome : ""}`}>
      {!active ? <div className={css.actions}>
        <button className="btn btn-sm btn-primary" onClick={() => go(step === "trace" && !state.detail ? state.index - 1 : state.index)}>Resume tour</button>
        {restartButton}
      </div> : <>
        <div className={css.label}>Sandbox · {isAdmin ? "Admin" : "User"} <span>{state.index + 1} / {steps.length}</span></div>
        <div className={css.track}><i style={{ width: `${100 * (state.index + 1) / steps.length}%` }} /></div>
        <div key={step} aria-live="polite" className={css.scene}>
          <h2>{title}</h2>
          <p>{welcome ? (isAdmin ? "Build a fictional team, set a limit and test a guardrail with real gateway requests." : "Send a safe prompt, test a preconfigured rule and follow the blocked request through the gateway.") + " Use fictional data only." : text}</p>
        </div>
        <div className={css.actions}>
          {welcome ? <>
            <button className="btn btn-primary" onClick={advance}>Start tour →</button>
            <button className="btn" onClick={pause}>Explore freely</button>
          </> : <>
            <button className="btn btn-sm" onClick={() => go(state.index - 1)}>Back</button>
            {!finish && <>
              <button className="btn btn-sm btn-ghost" onClick={pause}>Pause</button>
              <button className="btn btn-sm btn-ghost" onClick={() => update({ paused: true, index: 0 })}>Skip tour</button>
            </>}
            {(step === "overview" || step === "trace") && <button className="btn btn-primary btn-sm" onClick={advance}>Next →</button>}
            {finish && <>
              {restartButton}
              <a className="btn btn-sm" href="https://github.com/Saibhanupalla/AI-Gateway/tree/v2" target="_blank" rel="noreferrer">GitHub</a>
              {["Playground","Requests"].map(label => <button key={label} className="btn btn-sm btn-primary" onClick={() => { pause(); router.push("/" + label.toLowerCase()); }}>{label}</button>)}
              <button className="btn btn-sm" onClick={pause}>Done</button>
            </>}
          </>}
        </div>
      </>}
      {error && <p role="alert">{error}</p>}
    </aside>
  </TourContext.Provider>;
}
