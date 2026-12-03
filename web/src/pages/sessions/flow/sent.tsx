// Level 3, SENT: what a request carries, on each side of the cache border; for a call that continues a thread, what
// the API holds from the rounds before (walked back call by call).
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Caption, Drawer, Explain, Muted, Note, SeqLink, StackLink } from "./bits";
import { BlockItem, PseudoItem, blockLabel, blockSize } from "./items";
import { fmt, names, plural, size, type Any } from "./knowledge";
import { useFlow, type Flow } from "./state";
import { roundOutputs } from "./tree";

export const sumTokens = (list: Any[]) => list.reduce((s, b) => s + (b.tokens || 0), 0);
/** the exchange of a list of blocks starts at the last message you typed in it */
export function firstMineOf(blocks: Any[]) {
  const typed = blocks.filter((b) => b.section === "messages" && b.author === "human");
  const mine = typed.filter((b) => b.certainty === "certain");
  return (mine.length ? mine : typed).at(-1)?.message ?? 0;
}
/** the reply of a round, held by the API on the next one: in no request; its size, the output tokens of that round */
export const replyPart = (F: Flow, seq: number | null, tokens: number, here: number) => ({
  pseudo: true, section: "messages", author: "model", label: `reply of ${F.roundName(seq, here)}`, tokens,
  event: seq != null && F.rounds.has(seq) ? roundOutputs(F.rounds.get(seq)!.c)[0]?.seq ?? null : null,
});

/** a call that continues a thread carries only what is new: the cache it reads is what the previous round read and
 * stored, back to the round that sent the whole context. Each step: the blocks that round stored, and the reply of the
 * round before it. Oldest first. */
export async function heldChain(F: Flow, a: Any) {
  const steps: Any[] = [];
  let p = a, complete = true;
  for (let guard = 0; p.delta && guard < 500; guard++) {
    if (p.previous == null) { complete = !p.call.cache_read_tokens; break; }
    const q = await F.attribution(p.previous);
    if (q.missing) { complete = false; break; }
    const kept = (b: Any) => b.in_context && (b.cache === "write" || (!q.delta && b.cache === "read"));
    steps.push({ seq: q.call.seq, root: !q.delta, reply: q.delta ? q.held_reply_tokens || 0 : 0, replyOf: q.previous,
      blocks: q.blocks.filter(kept).map((b: Any) => ({ ...b, seq: q.call.seq, shapeEv: q.record?.shape_event ?? null })) });
    p = q;
  }
  return { steps: steps.reverse(), complete };
}

const TITLE: Record<string, string> = { tools: "tools", system: "system prompt", history: "earlier exchanges", exchange: "this exchange, earlier rounds" };

/** blocks of one side of the cache border, in order: tool definitions, system blocks and the conversation already in
 * cache come as groups; what is new in the conversation, block by block */
export function Stack({ list, seq, firstMine, notSent }: { list: Any[]; seq: number; firstMine: number; notSent: Any[] }) {
  const { K } = useFlow();
  const ORIGIN = K.C.request_parts || {};  // the harness builds these before sending, its log may have no line for them
  const key = (b: Any) => (b.section !== "messages" ? b.section : b.cache !== "read" ? "new" : b.message < firstMine ? "history" : "exchange");
  const runs: Any[][] = [];
  for (const b of list) {
    if (runs.length && key(runs.at(-1)![0]) === key(b)) runs.at(-1)!.push(b);
    else runs.push([b]);
  }
  return (
    <>
      {runs.flatMap((blocks, r) => {
        const kind = key(blocks[0]);
        if (kind === "new") return blocks.map((b) => <BlockItem key={`${r}:${b.section}:${b.message}:${b.index}`} b={b} seq={b.seq ?? seq} />);
        const hidden = kind === "tools" ? notSent : [];
        const count = kind === "tools" ? plural(blocks.length, "definition") : plural(blocks.length, "block");
        return [(
          <Drawer key={`g${r}`} cls="dw-item dw-group" head={<><span className="dw-label">{TITLE[kind]}</span>{kind === "tools" && <StackLink target={{ kind: "tool" }} />}
            <span className="dw-meta">{count} · {blockSize(blocks)}</span></>}>
            {() => (
              <>
                {ORIGIN[kind] && <Note>{ORIGIN[kind]}</Note>}
                {blocks.map((b, i) => <BlockItem key={i} b={b} seq={b.seq ?? seq} />)}
                {hidden.length > 0 && (
                  <Drawer cls="dw-item beside" head={<><span className="dw-label">{hidden.length} more declared, not sent</span><span className="dw-meta">loaded on demand</span></>}>
                    {() => hidden.map((b, i) => <BlockItem key={i} b={b} seq={seq} />)}
                  </Drawer>
                )}
              </>
            )}
          </Drawer>
        )];
      })}
    </>
  );
}

function HeldView({ a }: { a: Any }) {
  const F = useFlow();
  const q = useQuery({ queryKey: ["held", a.call.seq], queryFn: () => heldChain(F, a), staleTime: Infinity });
  if (q.error) return <div className="dw-error">{(q.error as Error).message}</div>;
  if (!q.data) return <div className="text-fog">loading…</div>;
  const { steps, complete } = q.data;
  const here = a.call.seq, read = a.call.cache_read_tokens || 0;
  const items = (st: Any) => [...(st.reply ? [replyPart(F, st.replyOf, st.reply, here)] : []), ...st.blocks];
  const total = steps.reduce((s: number, st: Any) => s + sumTokens(items(st)), 0);
  // a round that continues the thread may send the tool definitions or a system block again: named as such
  const short = (b: Any) => (b.pseudo ? "reply" : b.section === "tools" ? "tool definitions sent again" : b.section === "system" ? "system block" : blockLabel(F.K, b));
  return (
    <>
      <Explain text={`In the order the model reads it: the context one round sent in full, then what each later round of the thread added (the reply before it, its new blocks). ≈${size(total)} tok estimated, ${fmt(read)} reported.`} />
      {steps.map((st: Any) => st.root ? (
        <div key={st.seq}>
          <Caption>sent in full by {F.roundName(st.seq, here)}</Caption>
          <Stack list={st.blocks.map((b: Any) => ({ ...b, cache: "read" }))} seq={st.seq} firstMine={firstMineOf(st.blocks)} notSent={[]} />
        </div>
      ) : (
        <Drawer key={st.seq} cls="dw-item dw-group" head={<><span className="dw-label">added by {F.roundName(st.seq, here)}</span>
          <span className="dw-path">{names(items(st).map(short))}</span><SeqLink seq={st.seq} /><span className="dw-meta">≈{size(sumTokens(items(st)))} tok</span></>}>
          {() => items(st).map((b: Any, i: number) => (b.pseudo ? <PseudoItem key={i} b={b} /> : <BlockItem key={i} b={b} seq={b.seq} />))}
        </Drawer>
      ))}
      {!complete && <Note>Before that: not known (the round that stored it was not captured, or its token counts do not match).</Note>}
    </>
  );
}

export function SentView({ a }: { a: Any }) {
  if (a.missing) return <Muted>{a.missing}</Muted>;
  const c = a.call, seq = c.seq;
  const shown = a.blocks.filter((b: Any) => b.in_context), notSent = a.blocks.filter((b: Any) => !b.in_context);
  const carries = a.delta
    ? `This request carries only what is new (${plural(shown.length, "block")}): it continues a thread, the API still holds what the earlier calls sent. The model reads everything all the same.`
    : `This request carries the whole context (${plural(shown.length, "block")}), in the order the model reads it: tools, system prompt, then the conversation.`;
  const label = (more = "") => `${a.delta ? "⛓ thread: new part only" : "whole context"} · ${plural(shown.length, "block")}${a.cache.rule ? ` · cache: ${a.cache.rule.name}` : ""}${more}`;
  if (c.tokens_in == null) {  // no usable response (interrupted, refused): nothing says what the cache did
    const blocks = shown.map((b: Any) => ({ ...b, tokens: null }));
    return <><Explain text={`${carries} The API reported no token count for this call, so there is no cache border to draw.`} short={label(" · no token count")} />
      <Stack list={blocks} seq={seq} firstMine={0} notSent={notSent} /></>;
  }
  if (a.cache.certainty === "unknown") {  // the provider reports how many tokens it took back, not which ones
    return <><Explain text={`${carries} ${a.cache.rule?.explain ?? ""} Reported: ${fmt(c.cache_read_tokens || 0)} tok taken back from the cache, ${fmt(c.tokens_in || 0)} tok computed. No cache border is drawn.`}
      short={label(` · ${size(c.cache_read_tokens || 0)} from the cache, ${size(c.tokens_in || 0)} computed`)} />
      <Stack list={shown} seq={seq} firstMine={0} notSent={notSent} /></>;
  }
  const cached = shown.filter((b: Any) => b.cache === "read"), fresh = shown.filter((b: Any) => b.cache !== "read");
  const read = c.cache_read_tokens || 0, added = (c.cache_creation_tokens || 0) + (c.tokens_in || 0);
  const firstMine = firstMineOf(shown);
  const rule = a.cache.rule;
  const border = `${a.cache.certainty === "inferred" ? "Estimated" : "Certain"}: ${a.cache.method}.`
    + (a.cache.gap != null ? ` Gap with the reported tokens: ${(a.cache.gap * 100).toFixed(1)}%.` : "") + (rule ? ` Cache rule: ${rule.name} (${rule.source}).` : "");
  let above: ReactNode;
  if (a.delta) above = read ? <Drawer cls="dw-item dw-group" head={<><span className="dw-label">held by the API, not sent again</span>
    <span className="dw-path">everything the previous round had read</span><span className="dw-meta">open: what it holds</span></>}>{() => <HeldView a={a} />}</Drawer> : <Note>Nothing.</Note>;
  else if (!cached.length) above = <Note>Nothing: first call of the session, or the cache had expired.</Note>;
  else above = <Stack list={cached} seq={seq} firstMine={firstMine} notSent={notSent} />;
  return (
    <>
      <Explain text={carries + (rule ? ` Cache of the provider: ${rule.name}. ${rule.explain}` : "")} short={label()} />
      <div className="dw-zone cached"><b>already in cache</b><span>{fmt(read)} tok · read again, not recomputed</span></div>
      <div className="dw-stack cached">{above}</div>
      <div className="dw-frontier" title={border}>the cache ends here {a.cache.certainty === "inferred" && <small>(position estimated)</small>}</div>
      <div className="dw-zone new"><b>new on this call</b><span>{fmt(added)} tok · computed now, stored for the next call</span></div>
      <div className="dw-stack new">
        {a.delta && a.held_reply_tokens != null && <Note>The model's previous reply (≈{size(a.held_reply_tokens)} tok): held by the API too, not sent again.</Note>}
        <Stack list={fresh} seq={seq} firstMine={firstMine} notSent={cached.some((b: Any) => b.section === "tools") ? [] : notSent} />
      </div>
    </>
  );
}

/** what the harness builds for a request without a line in its log (tool definitions, system prompt): said at the top
 * of SENT, so they do not seem to come out of nowhere there */
export function UnloggedNote({ a }: { a: Any }) {
  const { K } = useFlow();
  const tools = (a.blocks || []).filter((b: Any) => b.section === "tools" && b.in_context).length;
  const system = (a.blocks || []).filter((b: Any) => b.section === "system").length;
  if (a.missing || a.delta || !(tools + system) || !K.C.request_parts || a.record?.shape_event != null) return null;
  const record = recordOf(K.C, a);
  return <Note>Also built here: {plural(tools, "tool definition")} and the system prompt ({plural(system, "block")}). No line shown for them
    {record ? ` (${K.C.log} has them in its ${record.shape} line, not found for this call)` : ""}: listed under SENT, read from the request itself.</Note>;
}

/** what has no line LucidIA reads may still be in the harness's own record of the request, from a given version on */
const versionAtLeast = (v: string, min: string) => {
  const a = String(v).split(".").map(Number), b = String(min).split(".").map(Number);
  for (let i = 0; i < Math.max(a.length, b.length); i++) if ((a[i] || 0) !== (b[i] || 0)) return (a[i] || 0) > (b[i] || 0);
  return true;
};
export const recordOf = (C: Any, a: Any) => {
  const line = C.request_line;
  return line && a.client_version && versionAtLeast(a.client_version, line.since) ? line : null;
};
