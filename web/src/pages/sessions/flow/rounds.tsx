// Level 2 and 3: one round, a call of the agent loop. Its facts in the order the harness chained them in its log,
// each tagged with its kind: what the harness did (HARNESS), the request (SENT), each part of the reply (RECEIVED);
// the request beside or under it (⇄); then its cache, the gateway's side, its cost, its exact count.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, type ReactNode } from "react";
import { Drawer, KindTag, Muted, SeqLink } from "./bits";
import { CacheBars, CostView, CountView, GatewayTags, ViaView, gatewayName, viaGist } from "./costs";
import { EventItem, RoundWire, type Dest } from "./items";
import { fmt, names, plural, secs, size, stamp, time, usd, type Any } from "./knowledge";
import { SentView, UnloggedNote } from "./sent";
import { attributionQuery, flash, useFlow } from "./state";
import { roundFacts, roundOutputs } from "./tree";
import { RawView, buildWire, lightUp } from "./wire";

/** what the model sent back on one call, in words: "thinks · asks for Read, Bash ×2", or "thinks · answers" */
function replyWords(outputs: Any[], final: boolean) {
  const tools = outputs.filter((o) => o.node === "tool_call").map((o) => o.name);
  return [outputs.some((o) => o.name === "thinking") ? "thinks" : "", outputs.some((o) => o.node === "model_turn" && o.name === "text") ? (final ? "answers" : "writes text") : "",
    tools.length ? `asks for ${names(tools)}` : ""].filter(Boolean).join(" · ");
}

/** "context 83.9k tok = 63.3k already in cache + 20.6k new": what the model read on this call */
function CacheSentence({ c }: { c: Any }) {
  if (c.context == null) return <span className="dw-sentence">{c.captured ? "no token count reported" : "request not captured"}</span>;
  const fresh = (c.cache_write || 0) + (c.uncached || 0);
  return (
    <span className="dw-sentence" title={`${fmt(c.context)} tokens read by the model = ${fmt(c.cache_read || 0)} read from the cache + ${fmt(fresh)} new`}>
      context <b>{size(c.context)} tok</b> = <span className="dw-cached">{size(c.cache_read || 0)} already in cache</span> + <span className="dw-new">{size(fresh)} new</span>
    </span>
  );
}

const SentTokens = ({ c }: { c: Any }) => {
  if (c.context == null) return null;
  const fresh = (c.cache_write || 0) + (c.uncached || 0);
  return <span className="dw-tok" title={`Context the model read on this call, from the API: ${fmt(c.context)} tokens = ${fmt(c.cache_read || 0)} read from the cache + ${fmt(fresh)} new`}>
    {size(c.context)} tok · <span className="dw-new">{size(fresh)} new</span></span>;
};
const ReceivedTokens = ({ c }: { c: Any }) => (c.out == null ? null : (
  <span className="dw-tok" title={`Output of this call, from the API: ${fmt(c.out)} tokens${c.thinking ? `, ${fmt(c.thinking)} of them thinking` : ""}. For the whole reply, not this line alone.`}>
    {size(c.out)} tok out{c.thinking ? ` · ${size(c.thinking)} thinking` : ""}</span>
));

/** one step of a round: when, its kind, what it is, then its content */
function Step({ kind, at, what, gist, seq, post, children }: { kind: string; at?: string | null; what: string; gist?: ReactNode; seq?: number | null; post?: ReactNode; children: () => ReactNode }) {
  return (
    <Drawer cls="dw-part" head={<><span className="dw-step-time">{at ? time(at) : ""}</span><KindTag kind={kind} /><span className="dw-step-what">{what}</span>
      <span className="dw-gist text-dense text-fog">{gist}</span>{post}{seq != null && <SeqLink seq={seq} />}</>}>
      {children}
    </Drawer>
  );
}

function Sent({ c }: { c: Any }) {
  const q = useQuery(attributionQuery(c.seq));
  if (!c.captured) return <Muted>The request was not captured.</Muted>;
  if (q.error) return <div className="dw-error">{(q.error as Error).message}</div>;
  if (!q.data) return <div className="text-fog">loading…</div>;
  return <><UnloggedNote a={q.data} /><SentView a={q.data} /></>;
}

function Received({ c, outputs }: { c: Any; outputs: Any[] }) {
  const F = useFlow();
  if (outputs.length) return <>{outputs.map((o, i) => <EventItem key={o.seq ?? i} n={o} />)}</>;
  return <Muted>{c.captured ? `Not in ${F.K.C.log} for this call. ` : "The request was not captured. "}
    {c.captured && <a href={`/explorer?tab=all&f.seq=${c.seq}`} target="_blank" rel="noopener" className="text-lucid underline">Open the raw response in Explorer</a>}</Muted>;
}

/** the facts of a round in log order, each with its line number, its time, its kind. The harness may stamp a fact
 * before the one it chains it after: the line says so, it is not moved. */
function Timeline({ c, x, k, n, outputs, sentGist, replied }: { c: Any; x: Any; k: number; n: number; outputs: Any[]; sentGist: string; replied: string | null }) {
  const F = useFlow();
  let last: number | null = null, received = false;
  return (
    <>
      {roundFacts(c, x, k, n, outputs).map((f) => {
        const at = f.node ? f.node.at : f.kind === "SENT" ? (c.captured ? c.at : null) : replied;
        const t = at ? new Date(at).getTime() : null;
        const earlier = t != null && last != null && t < last ? last - t : 0;
        if (t != null) last = t;
        const pre = (
          <>
            <span className="dw-ln" title={`Line ${f.line} of this round: the number an element of the request points to (⇄ request as sent)`}>{f.line}</span>
            <span className="dw-step-time">{at ? stamp(at) : ""}</span><KindTag kind={f.kind} />
          </>
        );
        const tokens = f.kind === "SENT" ? <SentTokens c={c} /> : f.kind === "RECEIVED" && !received ? (received = true, <ReceivedTokens c={c} />) : null;
        const post = (
          <>
            {earlier > 0 && <span className="dw-tag dw-earlier" title={`Stamped ${secs(earlier)} before the line above, yet placed after it by the chain of ${F.K.C.log}: the harness prepared it earlier, or it arrived earlier and was only sent then`}>⟲ {secs(earlier)} before the line above</span>}
            {tokens}
          </>
        );
        if (f.node) return <EventItem key={`f${f.line}`} n={f.node} pre={pre} post={post} />;
        if (f.kind === "SENT") {
          return (
            <Drawer key={`f${f.line}`} cls="dw-item" head={<>{pre}<span className="dw-label">request to the model</span><span className="dw-path">{sentGist}</span>{post}
              <span className="dw-meta">{c.model || ""}</span>{c.captured && <SeqLink seq={c.seq} />}</>}>
              {() => <Sent c={c} />}
            </Drawer>
          );
        }
        return <Drawer key={`f${f.line}`} cls="dw-item" head={<>{pre}<span className="dw-label">reply of the model</span>{post}</>}>{() => <Received c={c} outputs={outputs} />}</Drawer>;
      })}
    </>
  );
}

/** the round in log order, with the toggles that show its request: off, beside the round, or under it as sent vs raw.
 * One choice for the page: the toggle of any round sets it for every round. */
function RoundView({ c, x, k, lines }: { c: Any; x: Any; k: number; lines: ReactNode }) {
  const F = useFlow();
  const mode = c.captured ? F.wire : "off";
  const split = useRef<HTMLDivElement>(null), side = useRef<HTMLDivElement>(null);
  const q = useQuery({ ...attributionQuery(c.seq), enabled: mode !== "off" });
  const wire = useMemo(() => (q.data ? buildWire(F, q.data, { x, k }) : null), [q.data, F, x, k]);
  useEffect(() => (split.current ? lightUp(split.current) : undefined), []);
  /** a line's "→ m1": the element of the request it went into, scrolled to and flashed */
  const show = (seqs: number[]) => {
    const pane = side.current;
    if (!pane) return;
    const rows = [...pane.querySelectorAll<HTMLElement>(seqs.map((s) => `[data-src~="${s}"]`).join(","))];
    const row = rows.sort((a, b) => a.dataset.src!.split(" ").length - b.dataset.src!.split(" ").length)[0];
    if (!row) return;
    for (let d = row.closest("details"); d; d = d.parentElement?.closest("details") ?? null) if (pane.contains(d)) d.open = true;
    row.scrollIntoView({ block: "center", behavior: "smooth" });
    flash(row);
  };
  const toggles: [typeof mode, string, string][] = [
    ["sent", "⇄ request as sent", "Show the request beside the round: each of its elements says which line it was built from"],
    ["raw", "⇄ as sent vs raw", "Under the round, the request as sent and its JSON body side by side: hover an element on either side, its counterpart lights up"],
  ];
  const wirePane = (
    <div ref={side} className="dw-wire">
      {q.error ? <div className="dw-error">{(q.error as Error).message}</div> : wire ? wire.panel : <div className="text-fog">loading…</div>}
    </div>
  );
  return (
    <RoundWire.Provider value={{ dest: mode !== "off" ? (wire?.dest ?? null) as Dest | null : null, show }}>
      <div className="dw-views">
        {toggles.map(([m, text, help]) => (
          <button key={m} type="button" disabled={!c.captured} className={`dw-view-btn${mode === m ? " on" : ""}`}
            title={c.captured ? help : "The request of this round was not captured: nothing to show"} onClick={() => F.setWire(F.wire === m ? "off" : m)}>{text}</button>
        ))}
      </div>
      <div ref={split} className={`dw-split${mode !== "off" ? " on" : ""}${mode === "raw" ? " raw" : ""}`}>
        <div className="dw-view min-w-0">{lines}</div>
        {mode === "sent" && wirePane}
        {mode === "raw" && <div className="dw-wire-raw">{wirePane}<div className="dw-rawpane"><RawView seq={c.seq} /></div></div>}
      </div>
    </RoundWire.Provider>
  );
}

/** one call as a drawer. In the agent loop: round k of n of the exchange x, with what the harness did around it.
 * Outside the conversation (an auxiliary call): no round number, no harness. */
export function RoundDrawer({ c, title, x, k = 0, n = 0, prevTools = [] }: { c: Any; title: string; x: Any | null; k?: number; n?: number; prevTools?: string[] }) {
  const F = useFlow();
  const outputs = roundOutputs(c);
  const final = x != null && k === n && outputs.length > 0 && !outputs.some((o) => o.node === "tool_call");
  const hidden = F.model != null && c.model !== F.model;
  const head = (
    <>
      <b className="dw-round-name">{title}</b>
      <span className="dw-words">{replyWords(outputs, final) || (x ? `reply not in ${F.K.C.log}` : c.model || "")}</span>
      {final && <span className="dw-final">final answer</span>}
      {c.status >= 400 && <span className="dw-tag">refused: HTTP {c.status}</span>}
      <GatewayTags c={c} />
      <CacheSentence c={c} />
      <span className="dw-meta">{[secs(c.ms), c.cost ? usd(c.cost.total) : c.gateway_cost != null ? `${usd(c.gateway_cost)} by ${gatewayName(F, c)}` : ""].filter(Boolean).join(" · ")}</span>
      {c.seq != null && <SeqLink seq={c.seq} />}
    </>
  );
  const body = () => {
    const replied = c.ms != null ? new Date(new Date(c.at).getTime() + c.ms).toISOString() : outputs[0]?.at ?? null;
    const sentGist = !x ? "" : k === 1 ? `new: your message, and what ${F.K.C.name} adds to it`
      : prevTools.length ? `new: ${prevTools.length > 1 ? "results" : "result"} of ${names(prevTools)}` : "new: what was added since the previous round";
    const footer = (
      <>
        {c.context != null && <CacheBars c={c} />}
        {c.gateway && <Step kind="VIA" what={`${gatewayName(F, c)}: what it did with this call`} gist={viaGist(F, c)}>{() => <ViaView c={c} />}</Step>}
        <Step kind="COST" what="of this call" gist={c.cost ? usd(c.cost.total) : ""}>{() => <CostView c={c} />}</Step>
        {c.captured && c.context != null && <Step kind="COUNT" what="exact count by the provider" gist="on demand">{() => <CountView c={c} />}</Step>}
      </>
    );
    if (!x) {
      const records = (c.children || []).find((i: Any) => i.node === "inputs")?.children || [];
      return (
        <>
          {records.length > 0 && <Step kind="HARNESS" at={records[0].at} what="prepares the request" gist={harnessGist(records)}>{() => records.map((e: Any, i: number) => <EventItem key={e.seq ?? i} n={e} />)}</Step>}
          <Step kind="SENT" at={c.captured ? c.at : null} what="request to the model" gist={sentGist} seq={c.captured ? c.seq : null} post={<SentTokens c={c} />}>{() => <Sent c={c} />}</Step>
          <Step kind="RECEIVED" at={replied} what="reply of the model" gist={replyWords(outputs, final)} seq={c.captured ? c.seq : null} post={<ReceivedTokens c={c} />}>{() => <Received c={c} outputs={outputs} />}</Step>
          {footer}
        </>
      );
    }
    return <><RoundView c={c} x={x} k={k} lines={<Timeline c={c} x={x} k={k} n={n} outputs={outputs} sentGist={sentGist} replied={replied} />} />{footer}</>;
  };
  return (
    <div hidden={hidden}>
      <Drawer id={c.seq != null ? `r:${c.seq}` : undefined} round={c.seq} cls="dw-round" head={head}>{body}</Drawer>
    </div>
  );
}

const flat = (nodes: Any[]): Any[] => nodes.flatMap((i) => [i, ...flat(i.node === "prompt" ? [] : i.children || [])]);
/** "adds 4 texts to the context · 1 hook run · 2 harness records" */
export function harnessGist(nodes: Any[]) {
  const all = flat(nodes), count = (kind: string) => all.filter((i) => i.node === kind).length;
  const added = count("injection"), hooks = count("hook"), records = count("session"), requests = count("request");
  return [added ? `adds ${plural(added, "text")} to the context` : "", hooks ? plural(hooks, "hook run") : "",
    records ? plural(records, "harness record") : "", requests ? "records the request" : ""].filter(Boolean).join(" · ");
}
