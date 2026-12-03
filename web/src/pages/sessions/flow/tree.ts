// The tree of a session (/api/flow: exchanges, their calls, what the harness did around each), read without drawing:
// the facts of a round in log order and their line numbers, which round a call is, where each log entry is shown.
import type { Any } from "./knowledge";

/** the parts of the reply a round's call brought */
export const roundOutputs = (c: Any): Any[] => (c.children || []).filter((o: Any) => o.node === "model_turn" || o.node === "tool_call");
/** the log entries a line shows: its own, or those of the lines folded into it */
export const seqsOf = (n: Any): number[] => (n.node === "aside" ? (n.children || []).flatMap(seqsOf) : n.seq != null ? [n.seq] : []);
/** the place of a line in the chain: its own, or the first of a fold of lines */
export const rank = (n: Any): number => n.order ?? Math.min(...(n.children || []).map(rank));
export const sideCalls = (x: Any): Any[] => x.children.find((c: Any) => c.node === "side_calls")?.children || [];

/** what ran on your machine around one call: before it, on its reply, the tools after it, the end of turn. What is
 * dated after the request left (a record written when the reply came in) goes after the reply. */
export function harnessParts(c: Any, k: number, n: number, x: Any) {
  const inputs = (c.children || []).find((i: Any) => i.node === "inputs")?.children || [];
  const sent = new Date(c.at).getTime(), early = (i: Any) => new Date(i.at).getTime() <= sent;
  // what is filed with your message but was logged after the request left goes on the reply: it is sent with the next request
  const pending = [...(k === 1 && x.prompt ? [x.prompt, ...(x.prompt.children || [])] : []), ...inputs];
  const before = pending.filter(early), onReply = pending.filter((i) => !early(i));
  const tools = (c.children || []).filter((o: Any) => o.node === "tool_call");
  const end = k === n ? x.children.find((i: Any) => i.node === "end")?.children || [] : [];
  return { before, onReply, tools, end };
}

export type Fact = { kind: "HARNESS" | "SENT" | "RECEIVED"; node: Any | null; order: number; i: number; line: number };

/** the facts of a round in log order, numbered from 1: the lines of the round, what an element of the request points
 * to. A fact holds its event (node), or none: the request itself (SENT), a reply the log has no line for. */
export function roundFacts(c: Any, x: Any, k: number, n: number, outputs: Any[]): Fact[] {
  const { before, onReply, tools, end } = harnessParts(c, k, n, x);
  const facts: Fact[] = [];
  const add = (kind: Fact["kind"], node: Any, order: number) => facts.push({ kind, node, order, i: facts.length, line: 0 });
  const harness = (e: Any) => add("HARNESS", e, rank(e));
  before.forEach(harness);
  // the request left just before the first part of its reply: no line of the log stands for it
  const firstOut = Math.min(...outputs.map(rank));
  const sentAt = Number.isFinite(firstOut) ? firstOut - 0.5 : Math.max(-1, ...before.map(rank)) + 0.5;
  add("SENT", null, sentAt);
  outputs.forEach((o) => add("RECEIVED", o, rank(o)));
  if (!outputs.length) add("RECEIVED", null, sentAt + 0.25);
  onReply.forEach(harness);
  tools.forEach((tool: Any) => (tool.children || []).forEach((e: Any) => harness(e.node === "tool_result" ? { ...e, of: tool.name } : e)));
  end.forEach(harness);
  facts.sort((a, b) => a.order - b.order || a.i - b.i);
  facts.forEach((f, i) => { f.line = i + 1; });
  return facts;
}

export type LineAt = { c: Any; x: Any; k: number; line: number };
export type RoundAt = { x: Any; k: number; c: Any };

/** every log entry shown as a line of a round, by its seq; every call of the loop, by its seq */
export function indexLines(exchanges: Any[]) {
  const lines = new Map<number, LineAt>(), rounds = new Map<number, RoundAt>();
  for (const x of exchanges) {
    const calls = (x.children || []).filter((c: Any) => c.node === "call");
    calls.forEach((c: Any, i: number) => { if (c.seq != null) rounds.set(c.seq, { x, k: i + 1, c }); });
    calls.forEach((c: Any, i: number) => roundFacts(c, x, i + 1, calls.length, roundOutputs(c)).forEach((f) => {
      if (f.node) seqsOf(f.node).forEach((s) => lines.set(s, { c, x, k: i + 1, line: f.line }));
    }));
  }
  return { lines, rounds };
}

/** the exchange, the call and the part of the exchange (prompt, end...) a harness-side event hangs under */
export function whereIs(flow: Any, seq: number): { x: number; call: number | null; part: string | null } | null {
  let at: { x: number; call: number | null; part: string | null } | null = null;
  const walk = (node: Any, call: number | null, part: string | null, x: number) => {
    if (at) return;
    if (node.seq === seq && node.node !== "call") { at = { x, call, part }; return; }
    for (const c of node.children || []) walk(c, node.node === "call" ? node.seq : call, part ?? (node === flow.exchanges[x] ? c.node : null), x);
  };
  flow.exchanges.forEach((x: Any, n: number) => walk(x, null, null, n));
  return at;
}
