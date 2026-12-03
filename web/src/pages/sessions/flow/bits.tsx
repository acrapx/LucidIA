// The pieces every level of a session is made of: a drawer, a text to read and search, the links to Stack and to
// Explorer, the chip of an author, where a line comes from, its place in the log file.
import { useQuery } from "@tanstack/react-query";
import { Copy, Pencil } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { Logo } from "@/components/ui/marks";
import { get, send } from "@/lib/api";
import { cn } from "@/lib/cn";
import { fmt, size, stackHref, stackTitle, type Any, type Origin, type Target } from "./knowledge";
import { useFlow } from "./state";

// ---------- drawers ----------
/** closed until its head is clicked, its content mounted on the first opening. `id`: a drawer the page may open from
 * code (an exchange, a round, a line); `ev`: the log entries it shows, what an element of a request points to. */
export function Drawer({ id, cls = "", head, title, ev, round, children }: {
  id?: string; cls?: string; head: ReactNode; title?: string; ev?: string; round?: number | null; children: () => ReactNode;
}) {
  const F = useFlow();
  const [mine, setMine] = useState(false);
  const open = id ? F.isOpen(id) : mine;
  const [seen, setSeen] = useState(open);
  useEffect(() => { if (open) setSeen(true); }, [open]);
  return (
    <details className={cn("dw", cls)} open={open} data-id={id} data-ev={ev} data-round-seq={round ?? undefined}
      onToggle={(e) => { const o = e.currentTarget.open; if (o === open) return; if (id) F.setOpen(id, o); else setMine(o); }}>
      {/* selecting text in a head (to copy a message) does not toggle the drawer */}
      <summary title={title} onClick={(e) => { if (String(getSelection())) e.preventDefault(); }}>{head}</summary>
      {(seen || open) && <div className="dw-body">{children()}</div>}
    </details>
  );
}

/** a sentence that explains what is shown: no sentences on the page (they clutter it), a short
 * label in their place, the sentence whole on hover */
export const Explain = ({ text, short = "ⓘ" }: { text: string; short?: string }) => <p className="dw-terse" title={text}>{short}</p>;
export const Note = ({ children }: { children: ReactNode }) => <div className="dw-note">{children}</div>;
export const Caption = ({ children }: { children: ReactNode }) => <div className="dw-caption">{children}</div>;
export const Muted = ({ children }: { children: ReactNode }) => <p className="text-dense text-fog">{children}</p>;

export const KIND: Record<string, string> = { HARNESS: "⚙ HARNESS", SENT: "→ SENT", RECEIVED: "← RECEIVED" };
export const KindTag = ({ kind }: { kind: string }) => <b className="dw-kind" data-k={kind}>{KIND[kind] ?? kind}</b>;

// ---------- a text to read: searched, some of it marked ----------
type Layer = { ranges: [number, number][]; cls: string; title?: string };
const FIND_MIN = 400;  // characters: a shorter text is read at a glance

/** `text` with its layers of marks: what comes from the log's fields, what went into the request, the matches of a search */
function painted(text: string, layers: Layer[], current: number) {
  const cuts = new Set([0, text.length]);
  for (const l of layers) for (const [a, b] of l.ranges) { cuts.add(Math.max(0, a)); cuts.add(Math.min(text.length, b)); }
  const points = [...cuts].sort((a, b) => a - b);
  const out: ReactNode[] = [];
  for (let i = 0; i < points.length - 1; i++) {
    const a = points[i], b = points[i + 1];
    const classes: string[] = [];
    let hit = -1, title: string | undefined;
    for (const l of layers) {
      const k = l.ranges.findIndex(([x, y]) => a >= x && b <= y);
      if (k < 0) continue;
      classes.push(l.cls);
      if (l.cls === "dw-hit") { hit = k; if (k === current) classes.push("on"); }
      title ??= l.title;
    }
    const piece = text.slice(a, b);
    out.push(classes.length ? <mark key={a} className={classes.join(" ")} data-hit={hit >= 0 ? hit : undefined} title={title}>{piece}</mark> : piece);
  }
  return out;
}

/** a long text gets a find field above it: every match marked, the current one brighter and scrolled to inside the
 * text. Enter: next, Shift+Enter: previous, Esc: clear. */
export function Findable({ text, cls = "dw-text", layers = [], empty = "(empty)" }: { text: string | null | undefined; cls?: string; layers?: Layer[]; empty?: string }) {
  const [term, setTerm] = useState("");
  const [typed, setTyped] = useState("");
  const [at, setAt] = useState(0);
  const box = useRef<HTMLPreElement>(null);
  useEffect(() => { const t = setTimeout(() => { setTerm(typed); setAt(0); }, 150); return () => clearTimeout(t); }, [typed]);
  const value = text || "";
  const hits = useMemo(() => {
    if (!term) return [] as [number, number][];
    const low = value.toLowerCase(), t = term.toLowerCase(), out: [number, number][] = [];
    for (let p = low.indexOf(t); p >= 0; p = low.indexOf(t, p + t.length)) out.push([p, p + t.length]);
    return out;
  }, [value, term]);
  useEffect(() => {
    const b = box.current, m = b?.querySelector<HTMLElement>(`mark.dw-hit[data-hit="${at}"]`);
    if (b && m) b.scrollTop += m.getBoundingClientRect().top - b.getBoundingClientRect().top - b.clientHeight / 3;
  }, [at, hits]);
  const all = [...layers, ...(hits.length ? [{ ranges: hits, cls: "dw-hit" }] : [])];
  const pre = <pre ref={box} className={cls}>{text ? painted(value, all, at) : empty}</pre>;
  if (value.length < FIND_MIN) return pre;
  const jump = (d: number) => hits.length && setAt((x) => (x + d + hits.length) % hits.length);
  return (
    <div className="dw-findable">
      <div className="dw-find">
        <input type="search" placeholder="find in this text" title="Enter: next match · Shift+Enter: previous · Esc: clear" value={typed}
          onChange={(e) => setTyped(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") { e.preventDefault(); if (term !== typed) { setTerm(typed); setAt(0); } else jump(e.shiftKey ? -1 : 1); }
            if (e.key === "Escape") { e.stopPropagation(); setTyped(""); }
          }} />
        <button type="button" title="Previous match (Shift+Enter)" onClick={() => jump(-1)}>↑</button>
        <button type="button" title="Next match (Enter)" onClick={() => jump(1)}>↓</button>
        <span className="dw-find-count">{term ? (hits.length ? `${at + 1}/${hits.length}` : "no match") : ""}</span>
      </div>
      {pre}
    </div>
  );
}

/** the text of a line, with what comes from its log entry's fields highlighted: the rest is the wording of whoever wrote it */
export function marksOf(text: string, inputs: Any): [number, number][] {
  if (!text || !inputs) return [];
  const values = new Set<string>();
  const collect = (v: Any, key?: string) => {
    if (key === "text") return;  // a field holding the whole rendered text
    if (Array.isArray(v)) v.forEach((x) => collect(x, key));
    else if (v && typeof v === "object") Object.entries(v).forEach(([k, x]) => collect(x, k));
    else if (v != null && !/^\(\d[\d,]* chars of text\)$/.test(String(v)) && String(v).length >= 3) values.add(String(v));
  };
  collect(inputs);
  const marks: [number, number][] = [];
  for (const v of [...values].sort((a, b) => b.length - a.length).slice(0, 300)) {
    for (let at = text.indexOf(v); at >= 0; at = text.indexOf(v, at + v.length)) {
      if (!marks.some(([a, b]) => at < b && at + v.length > a)) marks.push([at, at + v.length]);
    }
  }
  return marks.sort((a, b) => a[0] - b[0]);
}

export function RawDrawer({ title, load, keyOf }: { title: string; load: () => Promise<Any> | Any; keyOf: string }) {
  return (
    <Drawer cls="dw-raw" head={<span>{title}</span>}>
      {() => <RawJson load={load} keyOf={keyOf} />}
    </Drawer>
  );
}
function RawJson({ load, keyOf }: { load: () => Promise<Any> | Any; keyOf: string }) {
  const q = useQuery({ queryKey: ["raw-json", keyOf], queryFn: async () => JSON.stringify(await load(), null, 2), staleTime: Infinity });
  if (q.error) return <div className="dw-error">{(q.error as Error).message}</div>;
  return q.data == null ? <div className="text-fog">loading…</div> : <Findable text={q.data} />;
}

// ---------- links ----------
/** the number of a line, its row in Explorer: a click opens that row there (new tab) */
export function SeqLink({ seq }: { seq: number }) {
  return (
    <Link className="dw-seq" to={`/explorer?tab=all&f.seq=${seq}`} target="_blank" rel="noopener" title={`Row #${seq}: open it in Explorer (new tab)`}
      onClick={(e) => e.stopPropagation()}>#{seq}</Link>
  );
}

/** the name of an element, as a link to its item on the Stack page (new tab); no target: the name as plain text */
export function StackRef({ text, target, cls }: { text: string; target: Target | null; cls?: string }) {
  if (!target?.kind) return <span className={cls}>{text}</span>;
  return (
    <Link className={cn("sk-ref", cls)} to={stackHref(target)} target="_blank" rel="noopener" title={stackTitle(target, false)}
      onClick={(e) => e.stopPropagation()}>{text}</Link>
  );
}

/** the chip after the name: an element's item, or the group of a list; nothing to link to: nothing */
export function StackLink({ target }: { target: Target | null }) {
  if (!target?.kind) return null;
  return (
    <Link className="dw-seq sk-link" to={stackHref(target)} target="_blank" rel="noopener" title={stackTitle(target, true)}
      onClick={(e) => e.stopPropagation()}>stack ↗</Link>
  );
}

export function AuthorChip({ a }: { a?: string | null }) {
  const { K } = useFlow();
  const key = K.authorKey(a);
  return (
    <span className="dw-author" data-a={key} title={key === "layer" ? `${a}: a layer on top of ${K.C.name}, recognised by your layer rules (System › Rules)` : undefined}>
      {key === "layer" && <Logo id={a} className="mr-1 h-3 w-3" />}{K.authorName(a)}
    </span>
  );
}

// ---------- where a line comes from ----------
const ORIGIN_ROWS: Record<string, string> = { by: "Who writes it", why: "What it is for", when: "When it is sent",
  from: "What it is built from (in yellow: the fields of its log entry)", log: "Is it in the harness's log?",
  stack: "What in your stack drives it (stack ↗: see it there)" };

/** the fields of a log entry as lines: "snapshot.workingDirectory  /mnt/...". Lists joined, long ones cut. */
function inputLines(inputs: Any, prefix = ""): [string, string][] {
  return Object.entries(inputs || {}).flatMap(([k, v]): [string, string][] => {
    const key = prefix + k;
    if (v && typeof v === "object" && !Array.isArray(v)) return inputLines(v, `${key}.`);
    if (Array.isArray(v)) {
      if (!v.length) return [[key, "(none)"]];
      if (v.every((x) => x && typeof x === "object" && !Array.isArray(x))) {
        return v.map((x, i) => [`${key}[${i}]`, Object.entries(x).map(([kk, y]) => `${kk}=${typeof y === "object" ? JSON.stringify(y) : y}`).join(" · ")]);
      }
      const items = v.map((x) => (x && typeof x === "object" ? JSON.stringify(x) : String(x)));
      return [[key, `${items.slice(0, 30).join(", ")}${items.length > 30 ? `, +${items.length - 30} more` : ""}`]];
    }
    return [[key, String(v)]];
  });
}

/** "where it comes from": who writes it, why, when, from what (this entry's fields), and what of your stack drives it */
export function OriginBox({ origin, inputs }: { origin: Origin; inputs?: Any }) {
  const { K } = useFlow();
  const lines = inputLines(inputs);
  const links = (origin.links || []).filter((l) => l.target);
  const row = (label: string, value: ReactNode) => <tr key={label}><th title={ORIGIN_ROWS[label]}>{label}</th><td>{value}</td></tr>;
  return (
    <div className="dw-origin-box">
      <div className="dw-origin-title">where it comes from</div>
      <table className="dw-origin-facts"><tbody>
        {origin.by && row("by", origin.by)}
        {origin.why && row("why", origin.why)}
        {origin.when && row("when", origin.when)}
        {lines.length > 0 ? row("from", <>{origin.from && <div>{origin.from}</div>}
          <div className="dw-inputs">{lines.map(([k, v], i) => <div key={i}><span className="dw-input-key">{k}</span><span className="dw-input-value">{v}</span></div>)}</div></>)
          : origin.from && row("from", origin.from)}
        {origin.log && row("log", origin.log)}
        {!origin.noStack && row("stack", links.length ? links.map((l, i) => (
          <span key={i}>{i > 0 && <br />}{l.rel} <StackRef text={K.stackName(l.target!)} target={l.target} /> <StackLink target={l.target} />
            {l.note && <span className="text-fog"> ({l.note})</span>}</span>
        )) : <span className="text-fog">none: nothing in your stack drives it</span>)}
      </tbody></table>
    </div>
  );
}

/** what a line names (the tool it asks for, the skill or agent that tool runs, the hook it ran), in its own words: the
 * first paragraph, the rest on demand, and where the words come from */
export function AboutBoxes({ list }: { list?: { of: string; text?: string; source: string }[] }) {
  return (
    <>
      {(list || []).map((a, i) => {
        const [first, ...rest] = (a.text ?? "").trim().split(/\n\s*\n/);
        return (
          <div key={i} className="dw-about" title={a.text ? `From ${a.source}` : undefined}>
            <div className="dw-about-of">what it is · {a.of}</div>
            {a.text && <p className="dw-about-text">{first}</p>}
            {a.text && rest.length > 0 && <details><summary className="cursor-pointer text-meta text-fog">full description</summary><div className="whitespace-pre-wrap text-dense">{rest.join("\n\n")}</div></details>}
            {!a.text && <div className="text-meta text-fog">{a.source}</div>}
          </div>
        );
      })}
    </>
  );
}

// ---------- the log file ----------
/** a button that says how it went for a moment (✓, or ✗ with the reason on hover), then shows its sign again */
export function PathButton({ sign, help, act }: { sign: ReactNode; help: string; act: () => Promise<string | void> }) {
  const [said, setSaid] = useState<{ ok: boolean; text: string } | null>(null);
  return (
    <button type="button" title={said?.text || help} disabled={!!said} className="cursor-pointer p-0.5 text-fog hover:text-paper disabled:cursor-default"
      onClick={async (e) => {
        e.preventDefault();  // inside the head of a drawer: does not open or close it
        e.stopPropagation();
        try { setSaid({ ok: true, text: (await act()) || help }); } catch (err) { setSaid({ ok: false, text: (err as Error).message }); }
        setTimeout(() => setSaid(null), 1400);
      }}>
      {said ? (said.ok ? "✓" : "✗") : sign}
    </button>
  );
}

export function LogButtons({ path, line }: { path: string; line?: number | null }) {
  const { id } = useFlow();
  return (
    <>
      <PathButton sign={<Copy size={12} />} help={`Copy the path: ${path}`} act={async () => { await navigator.clipboard.writeText(path); return `Copied: ${path}`; }} />
      <PathButton sign={<Pencil size={12} />} help={`Open it in the text editor of this machine${line ? ` (at line ${line} in VS Code: LUCIDIA_EDITOR=code)` : ""}`}
        act={async () => {
          const out = await send<Any>("POST", "/api/flow/open-log", { session: id, path, line }, "open");
          return `Opened with ${out.with}${line && !String(out.with).includes("line") ? `: go to line ${line}` : ""}`;
        }} />
    </>
  );
}

/** the place of an entry in its log file: its line highlighted among the lines around it */
export function LogDrawer({ seq }: { seq: number }) {
  return <Drawer cls="dw-raw" head={<span>where it is in the log file</span>}>{() => <LogPlace seq={seq} />}</Drawer>;
}
function LogPlace({ seq }: { seq: number }) {
  const q = useQuery({ queryKey: ["log-place", seq], queryFn: () => get<Any>(`/api/flow/event/${seq}/log`) });
  if (q.error) return <div className="dw-error">{(q.error as Error).message}</div>;
  const d = q.data;
  if (!d) return <div className="text-fog">loading…</div>;
  const facts = d.line == null ? ["this entry is no longer in the file (rewritten since?)"] : [`line ${fmt(d.line)} of ${fmt(d.lines)}`, `${size(d.bytes)}B`];
  return (
    <>
      <div className="flex items-center gap-1 font-mono text-meta [overflow-wrap:anywhere]"><span>{[d.path, ...facts].join(" · ")}</span><LogButtons path={d.path} line={d.line} /></div>
      {d.line != null && <LineRows rows={d.rows} marked={new Set([d.line])} focus={d.line} />}
    </>
  );
}

/** lines [{n, text, cut}] as numbered rows, `marked` highlighted, `focus` scrolled to once shown */
export function LineRows({ rows, marked, focus }: { rows: { n: number; text: string; cut?: number }[]; marked: Set<number>; focus?: number | null }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const b = box.current, row = b?.querySelector<HTMLElement>(`[data-n="${focus}"]`);
    if (b && row) b.scrollTop = row.offsetTop - b.clientHeight / 3;
  }, [focus, rows]);
  return (
    <div ref={box} className="code relative my-1 max-h-[50vh]">
      {rows.map(({ n, text, cut }) => (
        <div key={n} data-n={n} className={cn("line", marked.has(n) && "marked")}>
          <span className="ln">{n}</span><span className="lt">{text}{cut ? <span className="text-fog"> … +{cut.toLocaleString("fr-FR")} chars</span> : null}</span>
        </div>
      ))}
    </div>
  );
}
