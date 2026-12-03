// Level 3: the request of a round as sent, beside the round. Every element in the order of its body (its fields,
// tools, system prompt, messages and their blocks; a block the harness assembled from several logged texts: each
// part), each with a chip saying where it comes from: the number of the line it was built from (5: line 5 of this
// round; R1·19: line 19 of round 1; E1·R2·5: round 2 of exchange 1), "log" or "wire" for what has no line, "API" for
// what the API holds. Hovering a chip or a line lights both (lightUp); a click on a chip shows the line.
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Headers, JsonRoot, StartLine } from "@/components/JsonTree";
import { get } from "@/lib/api";
import { Drawer, Explain, Findable, Muted, Note, OriginBox, SeqLink, StackLink } from "./bits";
import { BlockItem, blockSize, blockText, type Dest } from "./items";
import { plural, size, type Any } from "./knowledge";
import { recordOf } from "./sent";
import { useFlow, type Flow } from "./state";

type Ctx = { x: Any; k: number };
const SYSTEM_WHY = "The system prompt: a parameter of the request, not a message. The model reads it before the messages, wherever it stands in the body.";
const ROLE_WHY: Record<string, string> = {
  system: "A system message in the conversation: text with the authority of the system prompt, added where it happens so the start of the request, hence its cache, stays the same.",
  user: "Your turn: what you typed, and what the harness adds to it (tool results, reminders…).",
  assistant: "The model's earlier reply, sent back as is.",
};

/** where an element comes from, as a chip: the line it was built from (a button that shows it), or why there is none */
export function SrcBadge({ ev, author, ctx, target = null }: { ev: number | null | undefined; author: string; ctx: Ctx; target?: Any }) {
  const F = useFlow();
  const at = ev != null ? F.lines.get(ev) : null;
  if (!at) return <span className="dw-src none" title={`Its line was not found in ${F.K.C.log}`}>?</span>;
  const sameX = at.x === ctx.x, same = sameX && at.k === ctx.k, xn = F.xNum.get(at.x) || "?";
  return (
    <button type="button" className="dw-src" data-a={F.K.authorKey(author)}
      title={`Built from line ${at.line} of ${same ? "this round" : `round ${at.k}${sameX ? "" : ` of exchange ${xn}`}`}: click to show it`}
      onClick={(e) => { e.preventDefault(); e.stopPropagation(); F.goToLine(ev!, target); }}>
      {same ? String(at.line) : `${sameX ? "" : `E${xn}·`}R${at.k}·${at.line}`}
    </button>
  );
}
export const PlainBadge = ({ text, why }: { text: string; why: string }) => <span className="dw-src none" title={why}>{text}</span>;

/** one element of the request: its chips, then the element. seqs: the lines it comes from; path: its place in the body */
export function WireRow({ badges, children, seqs = [], cls = "", path }: { badges: ReactNode; children: ReactNode; seqs?: (number | null | undefined)[]; cls?: string; path?: string }) {
  const known = seqs.filter((s) => s != null);
  return (
    <div className={`dw-wire-row ${cls}`} data-src={known.length ? known.join(" ") : undefined} data-path={path}>
      <span className="dw-wire-src">{badges}</span>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

function WireKey({ name, count, meta, why, children }: { name: string; count: number; meta: string; why?: string; children: ReactNode }) {
  return (
    <details className="dw-wire-key" open data-path={name}>
      <summary title={why}><span className="dw-wire-keyname">{name}</span><span className="dw-wire-count">[{count}]</span><span className="dw-meta">{meta}</span></summary>
      <div>{children}</div>
    </details>
  );
}

const valueGist = (v: unknown) => { const s = typeof v === "string" ? v : JSON.stringify(v); return s.length > 90 ? `${s.slice(0, 89)}…` : s; };

/** the request in the order of its body, and where each line of the round went in it (dest) */
export function buildWire(F: Flow, a: Any, ctx: Ctx): { panel: ReactNode; dest: Dest } {
  const dest: Dest = new Map();
  if (a.missing) return { panel: <Muted>{a.missing}</Muted>, dest };
  const C = F.K.C, seq = a.call.seq, record = recordOf(C, a), joined = a.record;
  const shown = a.blocks.filter((b: Any) => b.in_context), notSent = a.blocks.filter((b: Any) => !b.in_context);
  const point = (ev: number | null | undefined, short: string, long: string) => { if (ev != null) dest.set(ev, [...(dest.get(ev) || []), { short, long }]); };
  const partBadge = (what: string, lineName?: string) => (lineName
    ? <PlainBadge text="log" why={`${what} In ${C.log}: its ${lineName} line, not found for this call (a log read before LucidIA read these lines: lucidia harness collect --rebuild).`} />
    : <PlainBadge text="wire" why={`${what} In no line of ${C.log}: only in the request.`} />);
  const recordBadge = (ev: number | null | undefined, what: string, lineName: string | undefined, short: string, target: Any) => {
    if (ev == null) return partBadge(what, lineName);
    point(ev, short, `In the request: ${short}`);
    return <SrcBadge ev={ev} author="client" ctx={ctx} target={target} />;
  };
  const out: ReactNode[] = [];
  const shape = joined?.shape_event ?? null;

  const field = (key: string, value: unknown) => {
    const known = C.request_fields?.[key];
    const logged = joined ? joined.fields.includes(key) : known?.logged, line = logged ? record : null;
    const ev = logged && joined ? joined.event : null;
    const badge = ev != null ? recordBadge(ev, "", undefined, key, { key })
      : known ? partBadge(known.from, line?.name) : logged ? partBadge("", line?.name) : <PlainBadge text="?" why={`Not described for ${C.name}`} />;
    return (
      <WireRow key={`f:${key}`} badges={badge} seqs={[ev]} path={key}>
        <Drawer cls="dw-item dw-wire-field" head={<><span className="dw-wire-keyname">{key}</span><span className="dw-path">{valueGist(value)}</span></>}>
          {() => <>
            {known && <OriginBox origin={{ by: C.name, from: known.from, links: known.links || [],
              log: ev != null ? `yes: its ${line?.name ?? "request"} line` : line ? `yes: its ${line.name} line, not found for this call` : "no: only in the request" }} />}
            <Findable text={JSON.stringify(value, null, 2)} />
          </>}
        </Drawer>
      </WireRow>
    );
  };

  const tools = () => {
    const list = shown.filter((b: Any) => b.section === "tools"), hidden = notSent.filter((b: Any) => b.section === "tools");
    if (!list.length && !hidden.length) return;
    out.push(
      <WireKey key="tools" name="tools" count={list.length} meta={blockSize(list)} why="The tool definitions: what the model may ask the harness to run.">
        <WireRow badges={recordBadge(shape, C.request_parts?.tools ?? "", record?.shape, "tools", { line: "tools: " })} seqs={[shape]} path="tools">
          <Drawer cls="dw-item dw-group" head={<><span className="dw-label">tool definitions</span><StackLink target={{ kind: "tool" }} />
            <span className="dw-meta">{plural(list.length, "definition")} · {blockSize(list)}</span></>}>
            {() => <>
              {list.map((b: Any) => <div key={b.index} data-path={`tools.${b.index}`}><BlockItem b={b} seq={seq} /></div>)}
              {hidden.length > 0 && <Drawer cls="dw-item beside" head={<><span className="dw-label">{hidden.length} more declared, not sent</span><span className="dw-meta">loaded on demand</span></>}>
                {() => hidden.map((b: Any) => <div key={b.index} data-path={`tools.${b.index}`}><BlockItem b={b} seq={seq} /></div>)}
              </Drawer>}
            </>}
          </Drawer>
        </WireRow>
      </WireKey>,
    );
  };

  const system = () => {
    const list = shown.filter((b: Any) => b.section === "system"), wo = C.wire_only_system;
    if (!list.length) return;
    out.push(
      <WireKey key="system" name="system" count={list.length} meta={blockSize(list)} why={SYSTEM_WHY}>
        {list.map((b: Any) => {
          const wire = wo && (b.preview || "").startsWith(wo.starts);
          return (
            <WireRow key={b.index} badges={wire ? <PlainBadge text="wire" why={wo.why} /> : recordBadge(shape, C.request_parts?.system ?? "", record?.shape, "system", blockText(seq, b))}
              seqs={wire ? [] : [shape]} path={`system.${b.index}`}>
              <BlockItem b={b} seq={seq} />
            </WireRow>
          );
        })}
      </WireKey>,
    );
  };

  const messages = () => {
    // the messages, block by block; messages already in the cache (sent before, sent again) fold into one drawer
    const list: { i: number; role: string; blocks: Any[] }[] = [];
    for (const b of shown.filter((x: Any) => x.section === "messages")) {
      if (list.at(-1)?.i !== b.message) list.push({ i: b.message, role: b.role, blocks: [] });
      list.at(-1)!.blocks.push(b);
    }
    const items: ReactNode[] = [];
    if (a.delta) {
      items.push(
        <WireRow key="held" badges={<PlainBadge text="API" why="Kept by the provider from the previous call: the harness does not send it again" />}>
          <Note>Before these: what the provider holds (a thread){a.previous ? `, everything call #${a.previous} read` : ""}{a.held_reply_tokens != null
            ? `, and its reply (≈${size(a.held_reply_tokens)} tok)` : ""}. The model reads it all the same.</Note>
        </WireRow>,
      );
    }
    const rows = (m: { i: number; role: string; blocks: Any[] }) => [
      <div key={`t${m.i}`} className="dw-wire-title" data-path={`messages.${m.i}`} title={ROLE_WHY[m.role]}>[{m.i}] · role {m.role}</div>,
      ...m.blocks.flatMap((b: Any) => {
        const where = `messages[${b.message}] (role ${b.role}), block ${b.index}`, path = `messages.${b.message}.content.${b.index}`;
        if (!(b.parts?.length > 1)) {
          point(b.event, `m${b.message}`, `In the request: ${where}`);
          return [<WireRow key={path} badges={<SrcBadge ev={b.event} author={b.author} ctx={ctx} target={blockText(seq, b)} />} seqs={[b.event]} path={path}><BlockItem b={b} seq={seq} /></WireRow>];
        }
        // one block assembled from several logged texts: the block, then each of its parts with its own chip
        const parts = b.parts.map((p: Any, i: number) => {
          point(p.event, `m${b.message}·${i + 1}`, `In the request: ${where}, part ${i + 1} of ${b.parts.length}`);
          return (
            <WireRow key={`${path}:${i}`} badges={<SrcBadge ev={p.event} author={p.layer || "client"} ctx={ctx} />} seqs={[p.event]} cls="dw-wire-sub" path={path}>
              <div className="dw-wire-part"><span className="dw-label">{F.K.isHookOutput(p.name, p.trigger) ? `hook output on ${p.trigger}` : F.K.labelOf(p.name)}</span>
                <span className="dw-meta">{size(p.chars)} chars</span></div>
            </WireRow>
          );
        });
        return [<WireRow key={path} badges={<PlainBadge text={`${b.parts.length} ↓`} why={`Assembled by ${C.name} from the ${b.parts.length} logged texts below, in this order`} />}
          seqs={b.parts.map((p: Any) => p.event)} path={path}><BlockItem b={b} seq={seq} /></WireRow>, ...parts];
      }),
    ];
    let run: typeof list = [];
    const flush = () => {
      if (!run.length) return;
      const group = run, blocks = group.flatMap((m) => m.blocks);
      run = [];
      items.push(
        <WireRow key={`c${group[0].i}`} badges={<PlainBadge text="cache" why="Sent before, sent again: read from the prompt cache" />} path={group.map((m) => `messages.${m.i}`).join(" ")}>
          <Drawer cls="dw-item dw-group" head={<><span className="dw-label">[{group[0].i}{group.length > 1 ? `–${group.at(-1)!.i}` : ""}]</span>
            <span className="dw-path">earlier rounds, already in cache</span><span className="dw-meta">{plural(blocks.length, "block")} · {blockSize(blocks)}</span></>}>
            {() => group.flatMap(rows)}
          </Drawer>
        </WireRow>,
      );
    };
    for (const m of list) {
      if (m.blocks.every((b: Any) => b.cache === "read")) run.push(m);
      else { flush(); items.push(...rows(m)); }
    }
    flush();
    const blocks = shown.filter((b: Any) => b.section === "messages");
    out.push(<WireKey key="messages" name="messages" count={a.messages ?? list.length} meta={blockSize(blocks)} why="The conversation: your turns, the model's replies, and what the harness adds.">{items}</WireKey>);
  };

  const sections: Record<string, () => void> = { tools, system, messages };
  const order: string[] = a.body_order?.length ? a.body_order : ["tools", "system", "messages", ...Object.keys(a.params || {})];
  for (const key of order) {
    if (sections[key]) sections[key]();
    else if (a.params && key in a.params) out.push(field(key, a.params[key]));
  }
  return {
    dest,
    panel: (
      <>
        <div className="dw-wire-head"><b>REQUEST AS SENT</b><span>the keys of its JSON body, in their order · {plural(shown.length, "block")}</span><SeqLink seq={seq} /></div>
        <Explain text={`Each element says where it comes from: its line in this round (5) or an earlier one (R1·19: line 19 of round 1; E1·R1·19: of exchange 1). “log”: in ${C.log}, in a line not found for this call. “wire”: only in the request. Hover a chip or a line: both light up. Click a chip: its line.`} />
        {out}
      </>
    ),
  };
}

/** the request as captured: its start line, its headers, its JSON body as a tree, each node with its path */
export function RawView({ seq }: { seq: number }) {
  const F = useFlow();
  const q = useQuery({
    queryKey: ["raw-of-call", seq],
    queryFn: async () => {
      const ref = (await F.attribution(seq)).call?.raw_ref;
      return ref ? get<Any>(`/api/raw/${encodeURIComponent(ref)}`) : null;
    },
    staleTime: Infinity,
  });
  if (q.error) return <div className="dw-error">{(q.error as Error).message}</div>;
  if (q.isPending) return <div className="text-fog">loading…</div>;
  if (!q.data) return <Muted>No raw request stored for this call.</Muted>;
  return (
    <>
      <div className="dw-wire-head"><b>RAW</b><span>the request as captured: start line, headers, JSON body</span></div>
      <div className="dw-rawtree">
        <StartLine text={q.data.request_line ?? "(start line not stored)"} />
        <Headers list={q.data.request_headers} />
        <JsonRoot k="body" value={q.data.request_body} />
      </div>
    </>
  );
}

// ---------- the lines and the request, lit together ----------
const pathsOf = (n: Element | null) => ((n as HTMLElement | null)?.dataset.path || "").split(" ").filter(Boolean);
/** the element of the request as sent at a path of the body, or at the closest path above it; the deepest one shown */
function wireAt(split: Element, path: string) {
  for (let p = path; p; p = p.includes(".") ? p.slice(0, p.lastIndexOf(".")) : "") {
    const hits = [...split.querySelectorAll<HTMLElement>(`.dw-wire [data-path~="${CSS.escape(p)}"]`)];
    const shown = hits.filter((h) => h.getClientRects().length);
    if (hits.length) return shown.at(-1) ?? hits[0];
  }
  return null;
}
/** the node of the raw body at a path, the tree opened down to it (a node draws its children once opened) */
async function rawAt(split: Element, path: string, opened: Set<HTMLDetailsElement>) {
  const tree = split.querySelector(".dw-rawtree"), parts = (path || "").split(".");
  let found: HTMLElement | null = null;
  for (let i = 1; tree && path && i <= parts.length; i++) {
    const sel = `[data-path="${CSS.escape(parts.slice(0, i).join("."))}"]`;
    let hit = tree.querySelector<HTMLElement>(sel);
    if (!hit) {  // drawn on the next frame, once its parent is open
      await new Promise((r) => requestAnimationFrame(r));
      hit = tree.querySelector<HTMLElement>(sel);
    }
    if (!hit) break;
    found = hit;
    if (i < parts.length && hit instanceof HTMLDetailsElement && !hit.open) { hit.open = true; opened.add(hit); }
  }
  return found;
}
/** scroll a pane, not the page, so that a node in it is in view */
function revealIn(pane: Element | null, node: Element) {
  if (!pane) return;
  const p = pane.getBoundingClientRect(), r = (node.querySelector(":scope > summary") ?? node).getBoundingClientRect();
  if (r.top >= p.top && r.top <= p.bottom - 20) return;
  pane.scrollTop += r.top - p.top - p.height / 4;
}

/** under the mouse, a line and the elements of the request built from it light up together; with the raw pane, the
 * values of the JSON body the element is, and the element a value of the body is */
export function lightUp(split: HTMLElement) {
  let lit: Element[] = [], from: Element | null = null, auto = new Set<HTMLDetailsElement>(), turn = 0;
  const clear = () => { lit.forEach((e) => e.classList.remove("dw-lit")); lit = []; from = null; };
  const click = (e: Event) => { if ((e.target as Element).closest(".dw-rawtree")) auto.clear(); };  // opened by hand: kept
  const over = async (e: Event) => {
    const target = (e.target as Element).closest("[data-src], [data-ev], [data-path]");
    if (target === from) return;
    clear();
    const mine = ++turn;
    if (!target || !split.contains(target) || !split.classList.contains("on")) return;
    from = target;
    const inRaw = !!target.closest(".dw-rawtree"), inWire = !inRaw && !!target.closest(".dw-wire");
    const anchor = inRaw ? wireAt(split, (target as HTMLElement).dataset.path ?? "") : target;
    const found: Element[] = inRaw ? [target] : [];
    if (anchor) {
      const seqs = ((anchor as HTMLElement).dataset.src ?? (anchor as HTMLElement).dataset.ev ?? "").split(" ").filter(Boolean);
      const related = seqs.length ? [...split.querySelectorAll(seqs.flatMap((s) => [`[data-ev~="${s}"]`, `[data-src~="${s}"]`]).join(","))] : [];
      // from a value of the body: its element and its line, not the other elements built from that line
      found.push(anchor, ...(inRaw ? related.filter((n) => !n.closest(".dw-wire")) : related));
    }
    if (split.classList.contains("raw")) {
      const sources = inRaw ? [] : inWire ? [anchor!] : found.filter((n) => n.closest(".dw-wire"));
      const paths = new Set(sources.flatMap(pathsOf));
      const opened = new Set<HTMLDetailsElement>();
      const values = (await Promise.all([...paths].map((p) => rawAt(split, p, opened)))).filter(Boolean) as HTMLElement[];
      if (mine !== turn) return;  // the mouse moved on meanwhile
      if (!inRaw && values.length) {
        // the nodes a hover opened before close again, unless the values shown now are inside them
        const keep = new Set(values.flatMap((v) => { const up: Element[] = []; for (let d = v.parentElement?.closest("details"); d; d = d.parentElement?.closest("details")) up.push(d); return up; }));
        auto.forEach((d) => { if (!keep.has(d)) d.open = false; });
        auto = new Set([...[...auto].filter((d) => keep.has(d)), ...opened]);
        revealIn(split.querySelector(".dw-rawpane"), values[0]);
      }
      if (inRaw && anchor) revealIn(split.querySelector(".dw-wire"), anchor);
      found.push(...values);
    }
    lit = [...new Set(found)];
    lit.forEach((l) => l.classList.add("dw-lit"));
  };
  split.addEventListener("click", click);
  split.addEventListener("mouseover", over);
  split.addEventListener("mouseleave", clear);
  return () => { split.removeEventListener("click", click); split.removeEventListener("mouseover", over); split.removeEventListener("mouseleave", clear); clear(); };
}
