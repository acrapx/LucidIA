// The head of a session: who ran it and what answered it (harness → via → inference → models, the extensions it
// used, folded), its figures (the context of the last call, the cache over the whole session, its cost, its calls),
// the context round by round, the log files it was read from, the model filter.
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { Fragment, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { Logo } from "@/components/ui/marks";
import { get } from "@/lib/api";
import { cn } from "@/lib/cn";
import { int, tokens } from "@/lib/format";
import { LogButtons, SeqLink } from "./flow/bits";
import { newName } from "./flow/costs";
import { money, pct, plural, size, span, time, type Any } from "./flow/knowledge";
import { useFlow } from "./flow/state";

const Label = ({ children }: { children: ReactNode }) => <span className="text-meta tracking-wider text-fog uppercase">{children}</span>;
function Chip({ children, title, className, onClick, id }: { children: ReactNode; title?: string; className?: string; onClick?: () => void; id?: string }) {
  const Tag = onClick ? "button" : "span";
  return (
    <Tag type={onClick ? "button" : undefined} title={title} onClick={onClick}
      className={cn("dw-src-chip inline-flex items-baseline gap-1.5 rounded-full border border-line px-2 py-0.5 text-dense", onClick && "dw-src-pick cursor-pointer", className)}>
      {id && <Logo id={id} className="self-center" />}{children}
    </Tag>
  );
}

/** the identity of the session: its id, its harness(es), the gateway(s), every provider that answered, the models */
export function Sources() {
  const F = useFlow();
  const s = F.flow.sources;
  if (!s) return null;
  const group = (label: string, items: ReactNode[]) => <span className="inline-flex flex-wrap items-center gap-1.5"><Label>{label}</Label>{items.length ? items : <span className="text-fog">none seen</span>}</span>;
  const arrow = (t: string) => <span className="text-fog">{t}</span>;
  return (
    <section className="mb-3 rounded-sm border border-line bg-slate px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="inline-flex items-center gap-1.5"><Label>session</Label><Chip title={`session: ${F.id}`}>{F.id.slice(0, 8)}</Chip></span>
        {arrow("·")}
        {group(s.clients.length > 1 ? "harnesses" : "harness", s.clients.map((c: Any, i: number) => (
          <Chip key={c.id} id={c.id} title={`harness id: ${c.id}${i === 0 && s.interface ? `\ninterface: ${s.interface.name} (${s.interface.id} in its log)` : ""}`}>
            {c.name}{i === 0 && s.interface && <span className="text-meta text-fog">via {s.interface.name}</span>}</Chip>
        )))}
        {(s.gateways ?? []).length > 0 && <>{arrow("→")}{group("via", s.gateways.map((g: Any) => <Chip key={g.id} id={g.id} className="border-[#39c5bb]/60 text-[#39c5bb]" title={`gateway id: ${g.id}\nthe calls went through it, then to the provider`}>{g.name}</Chip>))}</>}
        {arrow("→")}
        {group("inference", s.vendors.map((v: Any) => {
          const mine = s.models.filter((m: Any) => m.vendor === v.id);
          const calls = mine.reduce((n: number, m: Any) => n + (m.main || 0) + (m.auxiliary || 0), 0);
          return <Chip key={v.id} id={v.id} className="border-lucid/60 text-lucid" title={`provider id: ${v.id}\nits models: ${mine.map((m: Any) => m.model).join(", ") || "none named"}`}>
            {v.name}{s.vendors.length > 1 && calls > 0 && <span className="text-meta text-fog">{plural(calls, "call")}</span>}</Chip>;
        }))}
        {group(s.models.length > 1 ? "models" : "model", s.models.map((m: Any) => (
          <Chip key={m.model} id={m.maker} onClick={() => F.pickModel(m.model)} className={cn("model border-live/50", F.model != null && (F.model === m.model ? "on" : "off"))}
            title={`${m.model}\nanswered by: ${m.vendor_name}\n${m.main} main calls, ${m.auxiliary} side calls\nclick: show only the rounds of this model (again: all)`}>
            {m.model}<span className="text-meta text-fog">{[m.main ? plural(m.main, "call") : "", m.auxiliary ? `${m.auxiliary} side` : ""].filter(Boolean).join(" + ")}</span>
          </Chip>
        )))}
      </div>
      <Extensions />
    </section>
  );
}

// ---------- the extensions the session used ----------
// Folded at first into one line that counts them by kind (unfolded since: one line overloaded). Unfolded: one row
// per kind, the most used first, each with its uses; past the first ones, "+N". A click lists its lines in this
// session, by message: each opens in place, in its message and its round. Stack stays one link away.
const EXT_ROWS: [string, string, string][] = [["tool", "Tools", "tool"], ["mcp_server", "MCP servers", "MCP server"], ["skill", "Skills", "skill"], ["agent", "Agents", "agent"], ["hook", "Hooks", "hook"]];
const EXT_SHOWN = 10;
const keyOf = (e: Any) => `${e.kind}:${e.name}`;
// a long absolute path in a line cut to its last folders, the whole on hover
const LONG_PATH = /"(\/[^"]{40,})"|(?<![\w.~:/-])(\/[^\s"'`;|&<>()]{40,})/g;
const tail = (path: string, n: number) => `…/${path.split("/").filter(Boolean).slice(-n).join("/")}`;
const shortPaths = (text: string) => (/^[~/][^\n]{50,}$/.test(text) && !/\s(&&|\|\|?|;)\s/.test(text) ? tail(text, 3)
  : text.replace(LONG_PATH, (_m, quoted, bare) => (quoted != null ? `"${tail(quoted, 2)}"` : tail(bare, 2))));
const PARTS: Record<string, string> = { prompt: "your message", end: "end of turn", side_calls: "beside" };

/** each line of the session by its seq: the line, its message (its number; 0 when no message of yours opened it, null
 * for an opening), and where in it: its round, or the part of the message it ran with */
function lineIndex(flow: Any) {
  const at = new Map<number, { line: Any; x: Any; num: number | null; where: string }>();
  let num = 0;
  for (const x of flow?.exchanges ?? []) {
    const n = x.node === "opening" ? null : x.prompt ? ++num : 0;
    const calls = (x.children ?? []).filter((c: Any) => c.node === "call");
    const walk = (node: Any, where: string) => {
      for (const c of node.children ?? []) {
        const here = c.node === "call" ? (calls.includes(c) ? `R${calls.indexOf(c) + 1}/${calls.length}` : where) : PARTS[c.node] ?? where;
        if (c.seq != null && c.node !== "call" && !at.has(c.seq)) at.set(c.seq, { line: c, x, num: n, where: here });
        walk(c, here);
      }
    };
    walk(x, "");
  }
  return at;
}

function Extensions() {
  const F = useFlow();
  const used: Any[] = F.flow.extensions ?? [];
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const [whole, setWhole] = useState<Set<string>>(new Set());
  useEffect(() => { setOpen(false); setPicked(null); setWhole(new Set()); }, [F.id]);  // another session: folded, nothing picked
  if (!used.length) return null;
  const counts = EXT_ROWS.map(([kind, , one]) => [used.filter((e) => e.kind === kind).length, one] as [number, string]).filter(([n]) => n)
    .map(([n, one]) => `${int(n)} ${one}${n > 1 ? "s" : ""}`).join(" · ");
  return (
    <details open={open || !!picked} onToggle={(e) => setOpen(e.currentTarget.open)} className="mt-2 border-t border-line pt-2">
      <summary className="flex cursor-pointer list-none items-center gap-3" title="The extensions this session used: click to see them, then one of them to list its lines">
        <Label>Extensions</Label><span className="text-dense text-fog">{counts}</span>
      </summary>
      <div role="group" aria-label="Extensions used in this session" className="mt-2 flex flex-col gap-1.5">
        {EXT_ROWS.map(([kind, label, one]) => {
          const mine = used.filter((e) => e.kind === kind).sort((a, b) => b.uses - a.uses || a.name.localeCompare(b.name));
          if (!mine.length) return null;
          const shown = whole.has(kind) || mine.length <= EXT_SHOWN + 2 ? mine : mine.filter((e, i) => i < EXT_SHOWN || keyOf(e) === picked);
          const rest = mine.filter((e) => !shown.includes(e));
          return (
            <div key={kind} className="grid grid-cols-[110px_minmax(0,1fr)] items-baseline gap-2">
              <span title={`${plural(mine.length, one)} used in this session`}><Label>{label}</Label></span>
              <span className="flex flex-wrap gap-1">
                {shown.map((e) => (
                  <button key={keyOf(e)} type="button" aria-pressed={keyOf(e) === picked} onClick={() => setPicked(keyOf(e) === picked ? null : keyOf(e))}
                    title={`${e.name}: ${plural(e.uses, "use")}${e.rounds.length ? ` in ${plural(e.rounds.length, "round")}` : ""}\nClick: its lines in this session${keyOf(e) === picked ? " (again: close them)" : ""}`}
                    className="cursor-pointer rounded-full border border-line px-2 font-mono text-meta hover:border-lucid aria-pressed:border-lucid aria-pressed:bg-lucid/15">
                    {e.name} <span className="text-fog">{int(e.uses)}</span>
                  </button>
                ))}
                {rest.length > 0 && <button type="button" className="cursor-pointer px-1 text-meta text-lucid" title={`Show the other ${rest.length}: ${rest.map((e) => e.name).join(", ")}`}
                  onClick={() => setWhole((w) => new Set([...w, kind]))}>+{rest.length}</button>}
              </span>
            </div>
          );
        })}
        {picked && <UsesPanel e={used.find((u) => keyOf(u) === picked)} close={() => setPicked(null)} />}
      </div>
    </details>
  );
}

/** the lines of the extension picked, by message, in the order of the session: each its #, its time, its round, what
 * the log says of it, and "failed" when it says so; a click opens it in place */
function UsesPanel({ e, close }: { e: Any; close: () => void }) {
  const F = useFlow();
  if (!e) return null;
  const lines = lineIndex(F.flow);
  const one = EXT_ROWS.find(([k]) => k === e.kind)?.[2] ?? e.kind;
  const mcp = F.K.C.mcp;
  const said = (n: Any) => {
    if (n.node === "hook") return [n.trigger, n.ms != null ? `${int(n.ms)} ms` : ""].filter(Boolean).join(" · ");
    const tool = e.kind === "mcp_server" && mcp && n.name?.startsWith(mcp.prefix) ? n.name.slice(mcp.prefix.length).split(mcp.separator).slice(1).join(mcp.separator) : "";
    return [tool, e.kind === "skill" || e.kind === "agent" ? "" : n.target ?? ""].filter(Boolean).join("  ");
  };
  const failed = (n: Any) => (n.node === "hook" ? n.ok === false : (n.children ?? []).some((c: Any) => c.node === "tool_result" && c.ok === false));
  const groups: { x: Any; num: number | null; list: Any[] }[] = [];
  for (const l of (e.events ?? []).map((seq: number) => lines.get(seq)).filter(Boolean)) {
    if (groups.at(-1)?.x !== l.x) groups.push({ x: l.x, num: l.num, list: [] });
    groups.at(-1)!.list.push(l);
  }
  const messages = groups.filter((g) => g.num != null).length;
  const where = (g: { x: Any; num: number | null }): [string, string] => (g.num == null ? ["Session opens", g.x.source ?? ""] : g.num ? [`Message ${g.num}`, (g.x.text ?? "").replace(/\s+/g, " ")] : ["No message", ""]);
  return (
    <div className="mt-2 rounded-sm border border-line bg-ink">
      <div className="flex items-baseline gap-3 border-b border-line px-3 py-2">
        <b>{e.name}</b><span className="text-dense text-fog">{one} · {plural(e.uses, "use")}{messages ? ` in ${plural(messages, "message")}` : ""}</span>
        <Link to={`/stack?${new URLSearchParams({ kind: e.kind, name: e.name })}`} target="_blank" rel="noopener" className="ml-auto text-dense text-lucid hover:underline"
          title={`${e.name} on the Stack page: where it is declared, its files, its uses in every session (new tab)`}>Stack ↗</Link>
        <button type="button" title="Close this list" aria-label="Close" onClick={close} className="cursor-pointer text-fog hover:text-paper"><X size={14} /></button>
      </div>
      {groups.length ? (
        <div className="max-h-80 overflow-auto py-1">
          {groups.map((g, gi) => {
            const [title, text] = where(g);
            return (
              <Fragment key={gi}>
                <div className="flex items-baseline gap-2 px-3 pt-2 text-dense"><b>{title}</b><span className="min-w-0 flex-1 truncate text-fog" title={text}>{text}</span><span className="text-fog">{int(g.list.length)}</span></div>
                {g.list.map((l) => (
                  <button key={l.line.seq} type="button" onClick={() => F.showEvent(l.line.seq)}
                    title={`Line #${l.line.seq}${said(l.line) ? `\n${said(l.line)}` : ""}\nClick: open it in place, in its message and its round`}
                    className="grid w-full cursor-pointer grid-cols-[64px_72px_56px_minmax(0,1fr)_auto] items-baseline gap-2 px-3 py-0.5 text-left text-meta hover:bg-ridge">
                    <span className="font-mono text-lucid">#{l.line.seq}</span><span className="font-mono text-fog">{l.line.at ? new Date(l.line.at).toLocaleTimeString("fr-FR") : ""}</span>
                    <span className="text-fog">{l.where}</span><span className="truncate font-mono">{shortPaths(said(l.line))}</span>
                    <span className="text-check">{failed(l.line) ? "failed" : ""}</span>
                  </button>
                ))}
              </Fragment>
            );
          })}
        </div>
      ) : <p className="px-3 py-2 text-fog">Its lines are not in this session's tree</p>}
    </div>
  );
}

// ---------- the figures: the cache and the cost of the session, kept up to date ----------
function RecapBar({ parts }: { parts: [string, number, string][] }) {
  const total = parts.reduce((a, [, v]) => a + v, 0) || 1;
  return (
    <>
      <div className="mt-2 flex h-2 overflow-hidden rounded-sm bg-ink">
        {parts.map(([zone, value, label]) => (value ? <span key={zone} className={`dw-fill ${zone} p-0`} style={{ width: `${Math.max((value / total) * 100, 0.8)}%` }} title={`${label} (${pct(value, total)})`} /> : null))}
      </div>
      <div className="dw-bar-legend mt-1">{parts.map(([zone, value, label]) => (value ? <span key={zone}><i className={`dw-fill ${zone}`} />{label}</span> : null))}</div>
    </>
  );
}

function Tile({ title, big, sub, tip, subTip, children }: { title: string; big: string; sub?: ReactNode; tip?: string; subTip?: string; children?: ReactNode }) {
  return (
    <div className="rounded-sm border border-t-[3px] border-line border-t-lucid bg-slate px-4 py-3">
      <div className="text-meta font-semibold tracking-wider text-fog" title={tip}>{title}</div>
      <div className="text-[28px] leading-tight font-semibold">{big}</div>
      {sub && <div className="text-dense text-fog" title={subTip}>{sub}</div>}
      {children}
    </div>
  );
}

const windowSource = (now: Any) => (now.window_from === "server" ? `The context window its server reported for this call: ${int(now.window)} tokens (the server's setting, it can change)`
  : now.window_from === "table" ? `The context window of ${now.model}: ${int(now.window)} tokens, from LucidIA's table of the provider's models (one value per model)`
    : `No context window known for ${now.model ?? "this model"}: its server reports none, and LucidIA's tables do not list it`);

/** when the session ran: its start → its last call, and the time between; then its messages, then when the figures were read */
function SpanLine({ start, last, says }: { start: string | null; last: string | null; says: string[] }) {
  const at = (iso: string, timeOnly = false) => {
    const d = new Date(iso), hm = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    return timeOnly ? hm : `${d.toLocaleDateString("fr-FR", { day: "numeric", month: "short" })} ${hm}`;
  };
  const sameDay = start && last && new Date(start).toDateString() === new Date(last).toDateString();
  const lasted = (ms: number) => (ms < 60e3 ? "< 1 min" : ms < 3600e3 ? `${Math.round(ms / 60e3)} min` : span(ms));
  const when = [start ? at(start) : "", last ? `→ ${at(last, !!sameDay)}` : "", start && last ? `· ${lasted(Math.max(0, +new Date(last) - +new Date(start)))}` : ""].filter(Boolean).join(" ");
  const tip = [start ? `Started ${new Date(start).toLocaleString("fr-FR")} (its first line)` : "", last ? `Last call ${new Date(last).toLocaleString("fr-FR")}` : ""].filter(Boolean).join("\n");
  const parts = [when ? <span key="w" title={tip}>{when}</span> : null, ...says.map((t) => <span key={t}>{t}</span>),
    <span key="u" className="text-fog">up to date {new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}</span>].filter(Boolean);
  return <div className="mb-2 flex flex-wrap items-baseline gap-2"><b>session</b><span>{parts.map((p, i) => <Fragment key={i}>{i > 0 && <span className="text-fog"> · </span>}{p}</Fragment>)}</span></div>;
}

export function Recap() {
  const F = useFlow();
  const q = useQuery({ queryKey: ["recap", F.id], queryFn: () => get<Any>(`/api/session/recap?session=${encodeURIComponent(F.id)}`), refetchInterval: 20_000 });
  const start = F.flow.exchanges.map((x: Any) => x.at).filter(Boolean).sort()[0] ?? null;
  const typed = F.flow.exchanges.filter((x: Any) => x.prompt).length, openings = F.flow.exchanges.filter((x: Any) => x.node === "opening").length;
  const says = [plural(typed, "message"), openings > 1 ? `opened ${openings} times` : ""].filter(Boolean);
  const r = q.data;
  if (!r) return null;
  const head = <SpanLine start={start} last={r.last_at} says={says} />;
  if (!r.calls) return <section className="mb-4">{head}</section>;
  const t = r.tokens, c = r.cost, now = r.now;
  const input = t.read + t.write + t.uncached;
  const saved = c.no_cache - (c.read + c.write + c.uncached);
  return (
    <section className="mb-4">
      {head}
      <div className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3">
        {now && (() => {
          const share = now.window ? now.context / now.window : null;
          const cached = now.context ? now.read / now.context : 0;
          return (
            <Tile title="context · last call" big={`${size(now.context)} tok`} sub={now.window ? `${pct(now.context, now.window)} of the ${size(now.window)} window` : "window unknown"} subTip={windowSource(now)}
              tip="What the model read at the last call of the conversation: its size against the window of its model, then how that call split it (read from the cache, written to it, new)">
              <div className="mt-2 h-1.5 overflow-hidden rounded-sm border border-line bg-ink" title={windowSource(now)}>
                {share != null && <span className={cn("block h-full", share > 0.8 ? "bg-check" : "bg-lucid")} style={{ width: `${Math.min(share * 100, 100)}%` }} />}
              </div>
              <RecapBar parts={[["read", now.read, `${size(now.read)} read`], ["write", now.write, `${size(now.write)} written`], ["uncached", now.uncached, `${size(now.uncached)} ${newName(r.keeps)}`]]} />
              <div className="mt-1 text-meta text-fog"><SeqLink seq={now.seq} /> {time(now.at)} · {pct(now.read, now.context)} from the cache{now.cost != null ? ` · ${money(now.cost)}` : ""}
                {now.context > 50e3 && cached < 0.5 && <span className="text-check"> · cache missed</span>}</div>
            </Tile>
          );
        })()}
        <Tile title="cache · whole session" big={pct(t.read, input)} sub={`of the input of ${plural(r.calls, "call")} came from the cache`}
          tip={`Every call of the session together: the share of their input read from the cache, then how all of it split (${size(input)} tokens)`}>
          <RecapBar parts={[["read", t.read, `${size(t.read)} read`], ["write", t.write, `${size(t.write)} written`], ["uncached", t.uncached, `${size(t.uncached)} ${newName(r.keeps)}`]]} />
        </Tile>
        <Tile title="cost" big={money(c.total)} sub={saved > 0 ? `without the cache: ${money(c.no_cache + c.output)} · saved ${money(saved)}` : ""}>
          <RecapBar parts={[["read", c.read, `${money(c.read)} cache read`], ["write", c.write, `${money(c.write)} cache write`], ["uncached", c.uncached, `${money(c.uncached)} new`], ["output", c.output, `${money(c.output)} output`]]} />
          {r.unpriced > 0 && <div className="mt-1 text-meta text-fog">{plural(r.unpriced, "call")} with no known price, left out</div>}
        </Tile>
        <Tile title="calls" big={String(r.calls)} sub={`${r.by_class.main.calls} in the conversation (${money(r.by_class.main.cost)}) · ${r.by_class.other.calls} beside it (${money(r.by_class.other.cost)})`}>
          <div className="mt-1 text-meta text-fog">{size(t.output)} tok out, {size(t.thinking)} of thinking{r.errors ? ` · ${plural(r.errors, "error")}` : ""}</div>
        </Tile>
      </div>
    </section>
  );
}

// ---------- the context of the session, round by round, with its axes ----------
export function ContextChart() {
  const F = useFlow();
  const box = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(0);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const watch = new ResizeObserver(() => setW(el.clientWidth));
    watch.observe(el);
    setW(el.clientWidth);
    return () => watch.disconnect();
  }, []);
  const calls = F.flow.exchanges.flatMap((x: Any) => (x.children ?? []).filter((c: Any) => c.node === "call" && (c.request_class === "main" || !c.request_class)));
  if (calls.length < 2) return <div ref={box} />;
  const H = 150, L = 56, B = 22, T = 10, Rm = 12, width = Math.max(320, W);
  const max = Math.max(...calls.map((c: Any) => c.context || 0), 1);
  const x = (i: number) => L + ((width - L - Rm) * i) / (calls.length - 1), y = (v: number) => T + (H - T - B) * (1 - v / max);
  const step = Math.max(1, Math.ceil(calls.length / 8));
  const ticksX = calls.map((_: Any, i: number) => i).filter((i: number) => i % step === 0 || i === calls.length - 1);
  const broke = calls.map((c: Any, i: number) => ({ c, i })).filter(({ c, i }: Any) => i && (c.cache_write || 0) > (c.cache_read || 0));
  const hm = (iso: string) => (iso ? new Date(iso).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }) : "");
  return (
    <section className="mb-4 rounded-sm border border-line bg-slate px-4 py-3">
      <div className="mb-2 flex items-baseline gap-2 text-dense"><b>Context per round</b>
        <span className="text-fog">tokens sent to the model at each main call, R1 → R{calls.length} · peak {tokens(max)}</span>
        {broke.length > 0 && <span className="ml-auto text-meta text-fog" title="A round that wrote more to the cache than it read from it: the cache was rebuilt">
          <i className="inline-block h-[7px] w-[7px] rounded-full bg-check" /> cache rebuilt ×{broke.length}</span>}
      </div>
      <div ref={box}>
        <svg width={width} height={H} role="img" aria-label="Tokens in context at each round of the session" className="block w-full">
          {[0, max / 2, max].map((v) => <g key={v}><line x1={L} x2={width - Rm} y1={y(v)} y2={y(v)} className="stroke-line" />
            <text x={L - 6} y={y(v) + 4} textAnchor="end" className="fill-fog font-mono text-meta">{tokens(Math.round(v)).replace(" tok", "")}</text></g>)}
          {ticksX.map((i: number) => <text key={i} x={x(i)} y={H - 6} textAnchor={i === calls.length - 1 ? "end" : i === 0 ? "start" : "middle"} className="fill-fog font-mono text-meta">R{i + 1}</text>)}
          <polyline points={calls.map((c: Any, i: number) => `${x(i)},${y(c.context || 0)}`).join(" ")} className="fill-none stroke-lucid" strokeWidth={1.8} />
          {calls.map((c: Any, i: number) => <circle key={i} cx={x(i)} cy={y(c.context || 0)} r={6} className="fill-transparent hover:fill-lucid/40">
            <title>{`R${i + 1} · ${hm(c.at)}: ${int(c.context)} tokens in context, ${int(c.cache_read)} read from the cache, ${int(c.cache_write)} written`}</title></circle>)}
          {broke.map(({ c, i }: Any) => <circle key={`b${i}`} cx={x(i)} cy={y(c.context || 0)} r={3.5} className="pointer-events-none fill-check">
            <title>{`R${i + 1}: the cache was rebuilt (${int(c.cache_write)} tokens written, ${int(c.cache_read)} read)`}</title></circle>)}
        </svg>
      </div>
    </section>
  );
}

/** the log files the session was read from: the file name, its full path on hover, copy it or open it */
export function Logs() {
  const F = useFlow();
  const paths: string[] = F.flow.logs || [];
  if (!paths.length) return null;
  return (
    <div className="mb-3 flex flex-wrap gap-4" title="The log files this session was read from: copy the path, or open it in the text editor">
      {paths.map((p) => (
        <span key={p} className="inline-flex items-center gap-1 text-dense">
          <Label><span title={`${F.K.C.log}: the file this session was read from`}>log</span></Label>
          <span className="font-mono" title={p}>{p.split("/").pop()}</span><LogButtons path={p} />
        </span>
      ))}
    </div>
  );
}

/** a model picked: only its rounds, and the messages that have one; how many, and the way back */
export function ModelFilter() {
  const F = useFlow();
  if (F.model == null) return null;
  const all = F.flow.exchanges.filter((x: Any) => x.node !== "opening");
  const shown = all.filter((x: Any) => [...(x.children || []).filter((c: Any) => c.node === "call"), ...((x.children || []).find((c: Any) => c.node === "side_calls")?.children || [])]
    .some((c: Any) => c.model === F.model)).length;
  return (
    <div className="mb-3 flex items-center gap-3 rounded-sm border border-lucid/60 px-3 py-1.5 text-dense">
      <span>only the rounds of {F.model}: {plural(shown, "message")} of {plural(all.length, "message")}</span>
      <button type="button" className="cursor-pointer text-lucid hover:underline" onClick={() => F.pickModel(F.model)}>show all models</button>
    </div>
  );
}
