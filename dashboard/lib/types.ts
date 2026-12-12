export interface Me {
  id: number;
  username: string;
  full_name?: string | null;
  email?: string | null;
  role: "admin" | "user" | string;
  department?: string | null;
}

export interface RequestRow {
  id: number;
  request_id: string;
  created_at: string;
  username: string;
  api_key: string | null;
  source: string | null;
  model: string | null;
  requested_model: string | null;
  provider: string | null;
  fallback_from: string | null;
  status: "ok" | "error" | "blocked" | "rate_limited" | "denied" | "cancelled" | string;
  error: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  tokens_used: number | null;
  cost_usd: number | null;
  cache_hit: boolean;
  latency_ms: number | null;
  pii_count: number;
  pii_entities: string | null;
  prompt_preview: string;
}

export interface RequestDetail extends RequestRow {
  messages: { role: string; content: string }[];
  response: string | null;
  trace: { stage: string; outcome: string; ms: number; detail?: Record<string, unknown> }[];
}

export interface Pipeline {
  auth: { passed: number; blocked: number };
  budget: { passed: number; blocked: number };
  guardrails: { passed: number; blocked: number; redacted: number };
  pii: { checked: number; masked: number; entities: number };
  cache: { checked: number; hits: number; hit_rate: number | null };
  provider: { calls: number; errors: number; fallbacks: number; p95_ms: number | null };
}

export interface Overview {
  range: string;
  scope: "all" | "own";
  month: { spent_usd: number; budget_usd: number | null; percent: number | null; requests: number };
  totals: { requests: number; successful: number; tokens: number; cost_usd: number; unpriced: number; p95_latency_ms: number | null };
  series: { t: string; cost_usd: number; requests: number }[];
  pipeline: Pipeline;
  recent: RequestRow[];
}

export interface Model {
  id: string;
  owned_by: string;
  available: boolean;
  default: boolean;
  pricing: { input_per_1m: number; output_per_1m: number } | null;
}

export interface ApiKeyRow {
  id: number;
  name: string;
  prefix: string;
  last4: string;
  owner: string | null;
  allowed_models: string[] | null;
  rate_limit: { window: string; max_requests: number | null; max_tokens: number | null } | null;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  created_at: string;
  status: "active" | "revoked" | "expired";
  usage: { requests: number; tokens: number; cost_usd: number };
}

export interface LimitRow {
  id: number;
  scope: "user" | "department" | "key" | "global";
  target: string | null;
  window: "minute" | "hour" | "day";
  max_tokens: number | null;
  max_requests: number | null;
  is_active: boolean;
}

export interface GuardrailRow {
  id: number;
  name: string;
  stage: "pre" | "post";
  check_type: string;
  config_json: string | null;
  action: "block" | "redact" | "warn";
  target_model: string | null;
  target_department: string | null;
  is_active: boolean;
}

export interface PolicyRow {
  id: number;
  effect: "allow" | "deny";
  resource: string | null;
  action: string | null;
  target_role: string | null;
  target_department: string | null;
  is_active: boolean;
}

export interface UserRow {
  id: number;
  username: string;
  full_name: string | null;
  email: string | null;
  role: string;
  department: string | null;
  disabled: boolean;
  created_at: string | null;
  total_requests: number;
  total_tokens: number;
  total_cost_usd: number;
}

export interface Usage {
  percent: number | null;
  binding_limit_id: number | null;
  limits: {
    id: number; scope: string; target: string | null; window: string;
    max_tokens: number | null; max_requests: number | null;
    used_tokens: number; used_requests: number; own_tokens: number; own_requests: number;
    resets_in_seconds: number; percent: number | null;
  }[];
  today: { requests: number; tokens: number; cost_usd: number };
  all_time: { requests: number; tokens: number; cost_usd: number };
}
