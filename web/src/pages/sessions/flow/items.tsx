// Level 4: one harness-side event (its line in a round), a fold of events beside the model, one block of a request.
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { get } from "@/lib/api";
import { AboutBoxes, AuthorChip, Drawer, Findable, LogDrawer, OriginBox, RawDrawer, SeqLink, StackLink, StackRef, marksOf } from "./bits";
import { plural, secs, size, type Any, type Target } from "./knowledge";
import { useFlow } from "./state";
import { seqsOf } from "./tree";

export const WITHHELD = "(empty: the API withholds the thinking text and returns only its signature, yet bills it as output)";

/** where the lines of a round went in its request (→ m1·5), when the request is shown beside the round */
export type Dest = Map<number, { short: string; long: string }[]>;
export const RoundWire = createContext<{ dest: Dest | null; show: (seqs: number[]) => void } | null>(null);

function DestChip({ seqs }: { seqs: number[] }) {
  const wire = useContext(RoundWire);
  const hits = wire?.dest ? seqs.flatMap((s) => wire.dest!.get(s) || []) : [];
  if (!hits.length) return null;
  return (
    <button type="button" className="dw-dest" title={`${hits.map((h) => h.long).join("\n")}\nClick: show it in the request`}
      onClick={(e) => { e.preventDefault(); e.stopPropagation(); wire!.show(seqs); }}>
      → {[...new Set(hits.map((h) => h.short))].join(", ")}
    </button>
  );
}

/** what is behind a line: the script of a hook, the files of an injection, or what a tool call acts on; a long path
 * keeps both ends, the tooltip has everything. The skill or agent a Skill or Agent call runs is a link to it. */
function PathHint({ n }: { n: Any }) {
  const { K } = useFlow();
  const all: string[] = n.target ? [n.target] : n.paths || [];
  if (!all.length) return null;
  const runs = n.node === "tool_call" ? K.runsTarget(n.name, n.target) : null;
  if (runs) return <StackRef text={n.target} target={runs} cls="dw-path" />;
  const first = all[0], isPath = !/\s/.test(first);
  return <span className="dw-path" title={all.join("\n")}>{(isPath && first.length > 72 ? `${first.slice(0, 20)}…${first.slice(-50)}` : first) + (all.length > 1 ? `  +${all.length - 1} more` : "")}</span>;
}

/** the label of an event line, the name of its element as a link: "hook X", "asks for X"; for a hook the log names no
 * script of, its event */
function EventLabel({ n, label }: { n: Any; label: string }) {
  const { K } = useFlow();
  const hooked = n.node === "hook" || K.isHookOutput(n.name, n.trigger);
  const target = hooked ? K.hookTarget(n) : n.node === "tool_call" ? K.toolTarget(n.name) : null;
  const name = hooked ? target?.name ?? n.trigger : n.name;
  if (!target || !name || !label.endsWith(name)) return <span className="dw-label">{label}</span>;
  return <span className="dw-label">{label.slice(0, -name.length)}<StackRef text={name} target={target} /></span>;
}

/** `pre`: what a round puts before a line (its number, its time, its kind); `post`: before its meta (its tokens) */
export function EventItem({ n, pre, post }: { n: Any; pre?: ReactNode; post?: ReactNode }) {
  const { K } = useFlow();
  if (n.node === "aside") return <AsideItem n={n} pre={pre} post={post} />;
  const [label, meta] = K.describe(n, size, secs);
  const origin = K.originOf(n);
  const link: Target | null = n.node === "hook" || K.isHookOutput(n.name, n.trigger) ? K.hookTarget(n)
    : n.node === "tool_call" ? K.runsTarget(n.name, n.target) ?? K.toolTarget(n.name) : n.node === "injection" ? origin?.links?.[0]?.target ?? null : null;
  // a tool call keeps its line short: what it runs is in its drawer; a name the stack knows (a skill, an agent) stays
  const quiet = n.node === "tool_call" && !K.runsTarget(n.name, n.target);
  const record = n.node === "request";  // the harness's record of a request is a copy of what the request carries
  const head = (
    <>
      {pre}
      {n.layer && <AuthorChip a={n.layer} />}
      <EventLabel n={n} label={label} />
      <StackLink target={link} />
      {!quiet && (n.target || n.paths?.length ? <PathHint n={n} /> : origin?.short ? <span className="dw-path dw-origin">{origin.short}</span> : null)}
      {record ? <span className="dw-tag" title="The harness's own record of this request: the model reads what it describes in the request itself (SENT), not this line">copy of what is sent</span>
        : !n.in_context && <span className="dw-tag">not seen by the model</span>}
      <DestChip seqs={seqsOf(n)} />
      {post}
      <span className="dw-meta">{meta}</span>
      {n.seq != null && <SeqLink seq={n.seq} />}
    </>
  );
  return (
    <Drawer id={n.seq != null ? `ev:${n.seq}` : undefined} cls={`dw-item${n.in_context || record ? "" : " beside"}`} head={head} ev={n.seq != null ? String(n.seq) : undefined}>
      {() => <EventBody n={n} />}
    </Drawer>
  );
}

function EventBody({ n }: { n: Any }) {
  const { K, sent } = useFlow();
  const q = useQuery({ queryKey: ["flow-event", n.seq], queryFn: () => get<Any>(`/api/flow/event/${n.seq}`), staleTime: Infinity });
  const [range, setRange] = useState<[number, number] | null>(null);
  const text: string = q.data?.text ?? "";
  useEffect(() => {  // a chip of the request asked for this line: what of its text went into it, marked
    if (!q.data || !sent || sent.ev !== n.seq) return;
    let live = true;
    rangeOf(text, sent.target).then((r) => { if (live) setRange(r); });
    return () => { live = false; };
  }, [q.data, sent, n.seq, text]);
  useEffect(() => { if (range) document.querySelector(`[data-id="ev:${n.seq}"] mark.dw-sent`)?.scrollIntoView({ block: "center", behavior: "smooth" }); }, [range, n.seq]);
  if (q.error) return <div className="dw-error">{(q.error as Error).message}</div>;
  if (!q.data) return <div className="text-fog">loading…</div>;
  const { event, inputs, about } = q.data;
  const origin = K.originOf(n);
  const facts = [event.detail?.trigger, event.duration_ms != null ? secs(event.duration_ms) : null, event.ok === false ? "failed" : null].filter(Boolean).join(" · ");
  const files: string[] = n.target ? [] : event.paths || [];
  // a harness record's text is its fields as JSON: nothing to tell apart, nothing marked
  const marks = n.node === "session" || n.node === "request" ? [] : marksOf(text, inputs);
  return (
    <>
      <AboutBoxes list={about} />
      {origin && <OriginBox origin={origin} inputs={inputs} />}
      {facts && <div className="dw-where">{facts}</div>}
      {n.target && <Findable text={n.target} cls="dw-code" />}
      {files.length > 0 && (n.name === K.C.instructions_event
        ? <div className="dw-paths whitespace-pre-wrap">{files.map((p, k) => <span key={k}>{k > 0 && "\n"}<StackRef text={p} target={{ kind: "instructions", path: p }} /></span>)}</div>
        : <pre className="dw-paths">{files.join("\n")}</pre>)}
      <Findable text={text} empty={n.name === "thinking" ? WITHHELD : "(no text)"}
        layers={[...(marks.length ? [{ ranges: marks, cls: "dw-input-mark", title: "Highlighted: values taken from its log fields (“from”). The rest: the writer's own wording." }] : []),
          ...(range ? [{ ranges: [range], cls: "dw-sent" }] : [])]} />
      <RawDrawer title="raw log entry" keyOf={`entry:${event.raw_ref}`} load={async () => (await get<Any>(`/api/raw-entry/${encodeURIComponent(event.raw_ref)}`)).entry} />
      {K.C.log_file !== false && <LogDrawer seq={n.seq} />}
    </>
  );
}

/** consecutive events beside the model (hook runs, harness records), folded by the engine into one line; the event the
 * hook runs share, if one, is a link to every hook declared on it */
export function AsideItem({ n, pre, post }: { n: Any; pre?: ReactNode; post?: ReactNode }) {
  const { K } = useFlow();
  const runs = n.children.filter((c: Any) => c.node === "hook"), records = n.children.length - runs.length;
  const triggers = new Set(runs.map((c: Any) => c.trigger)), trigger = triggers.size === 1 ? ([...triggers][0] as string) : null;
  const target = trigger ? K.hookTarget({ trigger }) : null;
  const seqs = seqsOf(n);
  return (
    <Drawer id={`aside:${seqs.join(",")}`} cls="dw-item beside" ev={seqs.join(" ")} head={
      <>
        {pre}
        <span className="dw-label">
          {runs.length > 0 && <>{plural(runs.length, "hook run")}{target && <> on <StackRef text={trigger!} target={target} /></>}</>}
          {records > 0 && <>{runs.length ? ", " : ""}{plural(records, "harness record")}{!runs.length && n.trigger ? ` on ${n.trigger}` : ""}</>}
        </span>
        <StackLink target={target} />
        <span className="dw-tag">not seen by the model</span>
        <DestChip seqs={seqs} />
        {post}
        <span className="dw-meta">{n.ms ? secs(n.ms) : ""}</span>
      </>
    }>
      {() => n.children.map((c: Any, i: number) => <EventItem key={c.seq ?? i} n={c} />)}
    </Drawer>
  );
}

// ---------- one block of a request ----------
export const blockLabel = (K: ReturnType<typeof useFlow>["K"], b: Any) => (b.type === "tool_use" ? `asks for ${b.label}` : K.labelOf(b.label));
/** size of blocks: estimated tokens, or characters when the API reported no token count for their call */
export const blockSize = (blocks: Any[]) => (blocks.some((b) => b.tokens == null) ? `${size(blocks.reduce((a, b) => a + b.chars, 0))} chars`
  : `≈${size(blocks.reduce((a, b) => a + b.tokens, 0))} tok`);

function BlockLabel({ b }: { b: Any }) {
  const { K } = useFlow();
  if (b.section === "tools" && b.label) return <span className="dw-label"><StackRef text={b.label} target={K.toolTarget(b.label)} /></span>;
  if (b.type === "tool_use" && b.label) return <span className="dw-label">asks for <StackRef text={b.label} target={K.toolTarget(b.label)} /></span>;
  if (K.isHookOutput(b.label, b.trigger)) return <span className="dw-label">hook output on <StackRef text={b.trigger} target={K.hookTarget(b)} /></span>;
  return <span className="dw-label">{blockLabel(K, b)}</span>;
}

/** the full text of one block of a request: what its line is searched for, to highlight it there */
export const blockText = (seq: number, b: Any) => async () => {
  const params = new URLSearchParams({ section: b.section, index: String(b.index) });
  if (b.section === "messages") params.set("message", String(b.message));
  return (await get<Any>(`/api/attribution/${seq}/block?${params}`)).text as string;
};

export function BlockItem({ b, seq, extra }: { b: Any; seq: number; extra?: ReactNode }) {
  const { K } = useFlow();
  // a block the engine matched to a text the harness logged (not yours, not the model's): that text's origin
  const injected = b.section === "messages" && !["human", "model", "tool"].includes(b.author)
    && (K.C.origins?.[b.label] || K.isHookOutput(b.label, b.trigger)) ? K.originOf({ node: "injection", name: b.label, trigger: b.trigger }) : null;
  const link = (b.section === "tools" || b.type === "tool_use") && b.label ? K.toolTarget(b.label) : K.isHookOutput(b.label, b.trigger) ? K.hookTarget(b) : injected?.links?.[0]?.target ?? null;
  return (
    <Drawer cls={`dw-item${b.in_context ? "" : " beside"}`} title={b.preview} head={
      <>
        <AuthorChip a={b.author} /><BlockLabel b={b} /><StackLink target={link} />
        {b.cache === "uncached" && b.kept === false && b.tokens != null && <span className="dw-tag">not stored</span>}
        {extra}
        <span className="dw-meta">{b.in_context ? blockSize([b]) : "not sent"}</span>
      </>
    }>
      {() => <BlockBody b={b} seq={seq} injected={injected} />}
    </Drawer>
  );
}

function BlockBody({ b, seq, injected }: { b: Any; seq: number; injected: Any }) {
  const { K } = useFlow();
  const params = new URLSearchParams({ section: b.section, index: String(b.index) });
  if (b.section === "messages") params.set("message", String(b.message));
  const q = useQuery({ queryKey: ["block", seq, params.toString()], queryFn: () => get<Any>(`/api/attribution/${seq}/block?${params}`), staleTime: Infinity });
  if (q.error) return <div className="dw-error">{(q.error as Error).message}</div>;
  if (!q.data) return <div className="text-fog">loading…</div>;
  const where = [b.type.replace("_", " "), b.section === "messages" ? `message ${b.message} (role ${b.role}), block ${b.index}` : `${b.section}, item ${b.index}`,
    b.cache_marker ? `cache point here, kept ${b.cache_marker}` : null].filter(Boolean).join(" · ");
  return (
    <>
      {injected && <OriginBox origin={injected} />}
      <div className="dw-where">{where}</div>
      {b.parts?.length > 1 && (  // one block the harness assembled from several logged texts
        <div className="dw-where">assembled from: {b.parts.map((p: Any, i: number) => {
          const t = K.originOf({ node: "injection", name: p.name, trigger: p.trigger })?.links?.[0]?.target ?? null;
          return (
            <span key={i}>{i > 0 && ", "}<AuthorChip a={p.layer || "client"} />{" "}
              {K.isHookOutput(p.name, p.trigger) ? <>hook output on <StackRef text={p.trigger} target={K.hookTarget({ trigger: p.trigger })} /> <StackLink target={K.hookTarget({ trigger: p.trigger })} /></>
                : <><StackRef text={K.labelOf(p.name)} target={t} /> <StackLink target={t} /></>}
              {` (${size(p.chars)} chars)`}</span>
          );
        })}</div>
      )}
      <Findable text={q.data.text} empty={b.type === "thinking" ? WITHHELD : "(empty)"} />
      <RawDrawer title="raw JSON, as sent" keyOf={`block:${seq}:${params}`} load={() => q.data.json} />
    </>
  );
}

/** the reply of a round held by the API on the next one: in no request, so no block to open */
export function PseudoItem({ b }: { b: Any }) {
  return (
    <div className="dw-flat" title="Held by the API since that round: in no request, so there is no block to open. Its size: the output tokens of that round.">
      <AuthorChip a={b.author} /><span className="dw-label">{b.label}</span><span className="dw-tag">held by the API</span><span className="dw-meta">≈{size(b.tokens)} tok</span>
    </div>
  );
}

// ---------- where an element of a request sits in the text of its line ----------
/** its own text (a block), its key and value (a field of the harness's record), one line of it ("tools: …"); the whole
 * text when not found, or when the line is the element (a part of an assembled block) */
export async function rangeOf(text: string, target: Any): Promise<[number, number]> {
  const whole: [number, number] = [0, text.length];
  if (!target) return whole;
  if (target.key) {
    const at = text.indexOf(`"${target.key}": `);
    if (at < 0) return whole;
    let i = at + target.key.length + 4;
    if (text[i] !== "{" && text[i] !== "[") {
      const eol = text.indexOf("\n", i), end = eol < 0 ? text.length : eol;
      return [at, end - (text[end - 1] === "," ? 1 : 0)];
    }
    for (let depth = 0, quoted = false; i < text.length; i++) {  // to the matching bracket, strings skipped
      const ch = text[i];
      if (quoted) { if (ch === "\\") i++; else if (ch === '"') quoted = false; continue; }
      if (ch === '"') quoted = true;
      else if (ch === "{" || ch === "[") depth++;
      else if ((ch === "}" || ch === "]") && --depth === 0) return [at, i + 1];
    }
    return whole;
  }
  if (target.line) {
    const at = text.indexOf(target.line), eol = at < 0 ? -1 : text.indexOf("\n", at);
    return at < 0 ? whole : [at, eol < 0 ? text.length : eol];
  }
  let needle: string | undefined;
  try { needle = (typeof target === "function" ? await target() : target)?.trim(); } catch { return whole; }
  if (!needle) return whole;
  const at = text.indexOf(needle);
  if (at >= 0) return [at, at + needle.length];
  if (needle.includes(text.trim())) return whole;  // the line is a part of the element
  const probe = text.indexOf(needle.slice(0, 120));  // the same start, a different end (a text cut or wrapped)
  return probe >= 0 ? [probe, Math.min(text.length, probe + needle.length)] : whole;
}
