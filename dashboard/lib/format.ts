const usd2 = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const int = new Intl.NumberFormat("en-US");

/** Money: two decimals from $1, four below (so $0.0021 doesn't read as $0.00). */
export function money(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  if (v === 0) return "$0.00";
  if (Math.abs(v) < 0.0001) return "<$0.0001";
  if (Math.abs(v) < 1) return `$${v.toFixed(4)}`;
  return usd2.format(v);
}

export function num(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : int.format(v);
}

export function ms(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return v >= 10000 ? `${(v / 1000).toFixed(1)} s` : `${int.format(Math.round(v))} ms`;
}

export function time(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return `${d.toLocaleDateString("en-GB", { day: "2-digit", month: "short" })} ${time(iso)}`;
}

export function relative(iso: string | null | undefined): string {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.ceil(seconds / 60)} min`;
  return `${Math.floor(seconds / 3600)} h ${Math.ceil((seconds % 3600) / 60)} min`;
}

export const STATUS_LABEL: Record<string, { text: string; tone: "ok" | "warn" | "bad" }> = {
  ok: { text: "200 OK", tone: "ok" },
  blocked: { text: "422 Blocked by guardrail", tone: "warn" },
  rate_limited: { text: "429 Rate limit exceeded", tone: "warn" },
  denied: { text: "403 Denied by policy", tone: "warn" },
  error: { text: "502 Provider error", tone: "bad" },
  cancelled: { text: "499 Client cancelled", tone: "warn" },
};

export function statusLabel(status: string, error?: string | null) {
  if (status === "error" && error?.startsWith("PII masking")) return { text: "503 Masking unavailable", tone: "bad" as const };
  return STATUS_LABEL[status] ?? { text: status, tone: "bad" as const };
}

export function entities(summary: string | null | undefined): { type: string; count: number }[] {
  if (!summary) return [];
  return summary.split(",").filter(Boolean).map((p) => {
    const [type, count] = p.split(":");
    return { type, count: Number(count) };
  });
}

export const ENTITY_LABEL: Record<string, string> = {
  EMAIL_ADDRESS: "Email",
  PHONE_NUMBER: "Phone",
  PERSON: "Name",
  CREDIT_CARD: "Card",
  IP_ADDRESS: "IP address",
  US_SSN: "SSN",
  IBAN_CODE: "IBAN",
  LOCATION: "Location",
};
