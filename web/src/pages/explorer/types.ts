// What /api/explorer and its friends answer (dashboard/routes.py, analysis/explorer.py).

export type Tab = "all" | "calls" | "gateway" | "events" | "server";
export type Kind = "llm" | "harness" | "server";

/** a stored row: the fields its parser read, plus what the dashboard works out (seq, kind, source name, cost...) */
export type Row = {
  seq: number;
  kind: Kind;
  source: string;
  source_name: string;
  started_at: string | null;
  session_id?: string | null;
  raw_ref?: string | null;
  [field: string]: unknown;
};

export type Counters = {
  rows: number;
  sessions: number;
  calls?: number;
  context?: number;
  cache_share?: number | null;
  tokens_out?: number;
  cost?: number | null;
  unpriced?: number;
  latency_p50?: number | null;
  latency_p95?: number | null;
  errors?: number;
  events?: number;
  chars?: number;
  server_requests?: number;
};

export type Source = { id: string; name: string; kind?: Kind; rows: number };

export type ExplorerPage = {
  rows: Row[];
  page: number;
  last_page: number;
  counters: Counters;
  sources: Source[];
  tabs: Record<Tab | "other", number>;
};

export type Picked = { in: Value[] } | { out: Value[] };
export type Value = string | number | null;
/** a column's filter: a text expression (>1000, a..b, null, text, !text) or values picked in its menu */
export type Filter = string | Picked;

export type Values = { values: { value: Value; label: string | null; rows: number }[]; more: boolean; min?: number | null; max?: number | null };

export type View = { tab: Tab; source: string | null; other: boolean; q: string; bodies: boolean; filters: Record<string, Filter> };

export type LabelRule = { id: number; vendor: string; method: string; path: string; label: string; description: string; calls?: number };
