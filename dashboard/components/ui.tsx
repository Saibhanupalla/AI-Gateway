"use client";

import { AlertTriangle, Check, CheckCircle2, Copy, Info, RotateCw, X } from "lucide-react";
import {
  createContext, ReactNode, useCallback, useContext, useEffect, useId, useRef, useState,
} from "react";
import { statusLabel } from "@/lib/format";

/* ─── Toasts ────────────────────────────────────────────────────────────── */

type Toast = { id: number; text: string; tone: "ok" | "bad" | "info" };
const ToastCtx = createContext<(text: string, tone?: Toast["tone"]) => void>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const push = useCallback((text: string, tone: Toast["tone"] = "ok") => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, text, tone }]);
    window.setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), tone === "bad" ? 7000 : 4000);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.tone}`}>
            {t.tone === "bad" ? <AlertTriangle aria-hidden /> : t.tone === "ok" ? <CheckCircle2 aria-hidden /> : <Info aria-hidden />}
            <span>{t.text}</span>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

export const useToast = () => useContext(ToastCtx);

/* ─── Dialog ────────────────────────────────────────────────────────────── */

/** Native modal <dialog>: the browser traps focus, closes on Escape and makes the page inert. */
export function Dialog({
  open, onClose, title, description, children, footer, wide,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const opener = useRef<Element | null>(null);
  const titleId = useId();
  const descId = useId();

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      opener.current = document.activeElement;
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
      (opener.current as HTMLElement | null)?.focus?.();
    }
  }, [open]);

  useEffect(() => () => (opener.current as HTMLElement | null)?.focus?.(), []);

  return (
    <dialog
      ref={ref}
      className={`modal${wide ? " wide" : ""}`}
      aria-labelledby={titleId}
      aria-describedby={description ? descId : undefined}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose();
      }}
    >
      {open && (
        <>
          <div className="modal-head">
            <div>
              <h2 id={titleId} className="modal-title">{title}</h2>
              {description && <p id={descId} className="muted" style={{ marginTop: 4 }}>{description}</p>}
            </div>
            <button type="button" className="btn btn-ghost btn-sm btn-icon" onClick={onClose} aria-label="Close dialog">
              <X aria-hidden />
            </button>
          </div>
          <div className="modal-body">{children}</div>
          {footer && <div className="modal-foot">{footer}</div>}
        </>
      )}
    </dialog>
  );
}

export function ConfirmDialog({
  open, title, body, confirmLabel = "Delete", onConfirm, onClose, busy,
}: {
  open: boolean;
  title: string;
  body: ReactNode;
  confirmLabel?: string;
  onConfirm: () => void;
  onClose: () => void;
  busy?: boolean;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={title}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="button" className="btn btn-primary" onClick={onConfirm} disabled={busy}>
            {busy ? "Working…" : confirmLabel}
          </button>
        </>
      }
    >
      <p className="muted">{body}</p>
    </Dialog>
  );
}

/* ─── States ────────────────────────────────────────────────────────────── */

export function Skeleton({ w = "100%", h = 14, style }: { w?: number | string; h?: number | string; style?: React.CSSProperties }) {
  return <div className="skeleton" style={{ width: w, height: h, ...style }} aria-hidden />;
}

export function TableSkeleton({ rows = 6, cols = 6 }: { rows?: number; cols?: number }) {
  return (
    <div role="status" aria-label="Loading" style={{ padding: "8px 20px 16px" }}>
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} style={{ display: "grid", gridTemplateColumns: `repeat(${cols}, 1fr)`, gap: 16, padding: "12px 0", borderBottom: "1px solid var(--line)" }}>
          {Array.from({ length: cols }).map((__, c) => <Skeleton key={c} h={12} w={c === 0 ? "70%" : "55%"} />)}
        </div>
      ))}
    </div>
  );
}

export function EmptyState({ icon, title, children, action }: { icon: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      {icon}
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function ErrorState({ error, onRetry, title = "Couldn't load this" }: { error: { message: string }; onRetry?: () => void; title?: string }) {
  return (
    <div className="error-state" role="alert">
      <AlertTriangle aria-hidden />
      <h3>{title}</h3>
      <p>{error.message}</p>
      {onRetry && (
        <button type="button" className="btn btn-sm" onClick={onRetry}>
          <RotateCw aria-hidden /> Retry
        </button>
      )}
    </div>
  );
}

/* ─── Small pieces ──────────────────────────────────────────────────────── */

export function Status({ status, error }: { status: string; error?: string | null }) {
  const s = statusLabel(status, error);
  return (
    <span className="status">
      <span className={`dot ${s.tone === "ok" ? "" : s.tone}`} aria-hidden />
      {s.text}
    </span>
  );
}

export function CopyButton({ text, label = "Copy", className = "btn btn-sm" }: { text: string; label?: string; className?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={className}
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1600);
      }}
      aria-label={copied ? "Copied" : label}
    >
      {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
      <span aria-live="polite">{copied ? "Copied" : label}</span>
    </button>
  );
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <span className="switch">
      <input type="checkbox" role="switch" checked={checked} aria-checked={checked} aria-label={label} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span aria-hidden />
    </span>
  );
}

export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={value === o.value} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Field({ label, hint, error, children, className, htmlFor }: { label: string; hint?: ReactNode; error?: string | null; children: ReactNode; className?: string; htmlFor: string }) {
  return (
    <div className={`field ${className ?? ""}`}>
      <label htmlFor={htmlFor}>{label}</label>
      {children}
      {error ? <span className="error-text" id={`${htmlFor}-error`}>{error}</span> : hint ? <span className="hint" id={`${htmlFor}-hint`}>{hint}</span> : null}
    </div>
  );
}

export function CodeBlock({ code, label }: { code: string; label: string }) {
  return (
    <div style={{ position: "relative" }}>
      <pre className="code" aria-label={label} tabIndex={0}>{code}</pre>
      <div style={{ position: "absolute", top: 8, right: 8 }}>
        <CopyButton text={code} className="btn btn-sm copy" />
      </div>
    </div>
  );
}

export function DemoLockNotice({ children }: { children?: ReactNode }) {
  return (
    <div className="notice accent" role="note">
      <Info aria-hidden />
      <span>{children ?? "Disabled in the live demo — run it yourself to try this."}</span>
    </div>
  );
}
