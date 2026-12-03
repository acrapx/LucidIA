// The columns of Explorer: what each shows, the field the server sorts and filters it on (none: shown only), its
// width, and how its menu filters: a list of values to pick (a few of them), a text to type (values too scattered: ids,
// paths; a list with more than a page of values turns to it too), a number with an operator, a period for a date.
import type { ReactNode } from "react";
import { Link } from "react-router";
import { Logo } from "@/components/ui/marks";
import { NONE, clock, hue, int, ms, pct, usd, whenExact } from "@/lib/format";
import type { Row, Tab } from "./types";

export const KIND_WORD: Record<string, string> = { llm: "call", harness: "event", server: "server" };

export type Column = {
  title: string;
  field?: string;            // the server's name of it: sortable and filterable
  number?: boolean;          // right-aligned; its menu filters with an operator
  listed?: boolean;          // a number whose menu lists its values (status: a few codes)
  typed?: boolean;           // values too scattered to list (ids, paths): its menu asks for a text first
  date?: boolean;            // an instant: its menu takes a period (the last hour...) or a from and a to
  size: number;              // default width, px
  grow?: boolean;            // takes the room left
  tip?: string;
  text?: (r: Row, labels: Map<number, string>) => string | null | undefined;
  node?: (r: Row) => ReactNode;
  full?: (r: Row) => string; // the tooltip: the complete value
};

const n = (v: unknown, f: (x: number) => string = int) => (v == null ? NONE : f(v as number));
const s = (v: unknown) => (v == null ? undefined : String(v));

export function what(r: Row, labels: Map<number, string>) {
  const parts = r.kind === "llm" ? [labels.get(r.label_id as number), r.request_class]
    : r.kind === "harness" ? [r.event, r.name] : [r.route];
  return parts.filter(Boolean).join(" · ");
}

export function SessionLink({ r }: { r: Row }) {
  if (!r.session_id) return null;
  const id = r.session_id;
  return (
    <Link to={`/session?session=${encodeURIComponent(id)}&event=${r.seq}`} target="_blank" rel="noopener"
      title={`${id}\nClick: this session, at this row (new tab)`} onClick={(e) => e.stopPropagation()}
      className="inline-flex items-center gap-1 text-lucid underline-offset-2 hover:underline">
      <i className="h-2 w-2 rounded-full" style={{ background: `hsl(${hue(id)} 60% 60%)` }} />{id.slice(0, 8)}
    </Link>
  );
}

const KIND_COLOUR: Record<string, string> = { llm: "text-lucid bg-lucid/15", harness: "text-check bg-check/15", server: "text-live bg-live/15" };

/** a name with the mark of what it is (a harness, a provider, a gateway, a model's maker), when it has one */
function Marked({ id, text }: { id: unknown; text: string | null | undefined }) {
  if (!text) return null;
  return <span className="inline-flex max-w-full items-center gap-1.5"><Logo id={id as string | undefined} className="h-3.5 w-3.5" /><span className="truncate">{text}</span></span>;
}

export const COLUMNS: Record<string, Column> = {
  seq: { title: "#", field: "seq", number: true, size: 72, text: (r) => int(r.seq), tip: "Order of arrival, shared by every kind of row" },
  time: { title: "time", field: "started_at", date: true, size: 84, text: (r) => clock(r.started_at), full: (r) => whenExact(r.started_at) },
  kind: { title: "kind", field: "kind", size: 72, node: (r) => <span className={`rounded-sm px-1 text-meta ${KIND_COLOUR[r.kind] ?? ""}`}>{KIND_WORD[r.kind] ?? r.kind}</span> },
  source: { title: "source", field: "source", size: 130, text: (r) => r.source_name, node: (r) => <Marked id={r.source} text={r.source_name} />, tip: "The provider, the harness or the server" },
  harness: { title: "harness", size: 120, text: (r) => s(r.harness_name), node: (r) => <Marked id={r.harness} text={s(r.harness_name)} />, tip: "The harness whose session it is, as its log says" },
  what: { title: "what", size: 200, grow: true, text: what, tip: "Its type (request type rules), its role; an event and its name; a server route" },
  model: { title: "model", field: "model", size: 170, text: (r) => s(r.model), node: (r) => <Marked id={r.model_maker} text={s(r.model)} />, tip: "The model that answered, with the mark of its maker" },
  gateway: { title: "via", field: "gateway", size: 100, text: (r) => s(r.gateway_name), node: (r) => <Marked id={r.gateway} text={s(r.gateway_name)} />, tip: "The gateway the call went through" },
  gateway_model: { title: "asked for", field: "gateway_model", size: 130, text: (r) => s(r.gateway_model), tip: "The model asked of the gateway" },
  event: { title: "entry", field: "event", size: 110, text: (r) => s(r.event) },
  name: { title: "name", field: "name", size: 160, text: (r) => s(r.name) },
  layer: { title: "by", size: 110, text: (r) => s(r.layer), tip: "Who produced the event: you, the model, the harness, or a layer on top of it" },
  route: { title: "route", field: "route", size: 130, text: (r) => s(r.route) },
  endpoint: { title: "path", field: "endpoint", typed: true, size: 180, text: (r) => s(r.endpoint) },
  method: { title: "method", field: "http_method", size: 72, text: (r) => s(r.http_method) },
  role: { title: "role", field: "request_class", size: 90, text: (r) => s(r.request_class) },
  session: { title: "session", field: "session_id", typed: true, size: 110, node: (r) => <SessionLink r={r} />, full: (r) => r.session_id ?? "" },
  status: {
    title: "status", field: "status_code", number: true, listed: true, size: 64,
    node: (r) => <span className={(r.status_code as number) >= 400 ? "text-off" : undefined}>{n(r.status_code, String)}</span>,
  },
  messages: { title: "messages", field: "message_count", number: true, size: 80, text: (r) => n(r.message_count) },
  ctx: { title: "context", field: "ctx_tokens", number: true, size: 92, text: (r) => n(r.ctx_tokens), tip: "What the model read: new + cache read + cache write, in tokens" },
  cache: {
    title: "cache", field: "cache_hit", number: true, size: 70, tip: "Share of the context read from the cache",
    text: (r) => (r.ctx_tokens ? pct((r.cache_read_tokens as number) || 0, r.ctx_tokens as number) : NONE),
  },
  tokens_in: { title: "new", field: "tokens_in", number: true, size: 76, text: (r) => n(r.tokens_in), tip: "Input tokens neither read from nor written to the cache" },
  out: { title: "out", field: "tokens_out", number: true, size: 70, text: (r) => n(r.tokens_out) },
  thinking: { title: "thinking", field: "thinking_tokens", number: true, size: 80, text: (r) => n(r.thinking_tokens) },
  cost: { title: "cost", field: "cost", number: true, size: 76, text: (r) => n(r.cost, usd), tip: "The API price of the call (System › Prices)" },
  gateway_cost: { title: "gateway cost", field: "gateway_cost", number: true, size: 96, text: (r) => n(r.gateway_cost, usd), tip: "The price the gateway reported" },
  latency: { title: "latency", field: "latency_ms", number: true, size: 80, text: (r) => n(r.latency_ms, ms) },
  duration: { title: "duration", field: "duration_ms", number: true, size: 80, text: (r) => n(r.duration_ms, ms) },
  chars: { title: "chars", field: "chars", number: true, size: 84, text: (r) => n(r.chars), tip: "Characters the event adds to the context" },
  tokens: { title: "tokens", field: "tokens", number: true, size: 76, text: (r) => n(r.tokens) },
  tools: { title: "tools", field: "tool_calls", size: 130, text: (r) => (Array.isArray(r.tool_calls) ? r.tool_calls.join(", ") : s(r.tool_calls)) },
  request_id: { title: "request id", field: "request_id", typed: true, size: 150, text: (r) => s(r.request_id) },
};

export const DEFAULTS: Record<Tab, string[]> = {
  all: ["seq", "time", "kind", "harness", "source", "what", "model", "session", "status", "ctx", "cost", "latency"],
  calls: ["seq", "time", "harness", "source", "what", "model", "session", "status", "ctx", "cache", "out", "cost", "latency"],
  gateway: ["seq", "time", "harness", "gateway", "source", "gateway_model", "model", "session", "status", "cost", "gateway_cost", "latency"],
  events: ["seq", "time", "source", "event", "name", "layer", "session", "chars", "duration"],
  server: ["seq", "time", "source", "route", "model", "tokens", "status", "duration"],
};

/** the name a value of a field reads as in a menu (a kind: call, event, server) */
export function valueText(field: string, value: unknown, label: string | null) {
  if (value === null || value === undefined) return NONE;
  if (field === "kind") return KIND_WORD[String(value)] ?? String(value);
  return label ?? String(value);
}
