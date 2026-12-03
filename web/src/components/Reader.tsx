// The reader: the files of an element, read in the inspector, the same on every page. Drawers closed until opened
// ("Declared in", "Content of its files", "Where it was used"), each on the same layout: a tree in a dark frame on
// the left (folders folded under the first level), the chosen entry on the right; a file with numbered lines, some
// highlighted. While a drawer is open the inspector widens, and gives the width back when the last one closes.
import { Copy, ExternalLink } from "lucide-react";
import { createContext, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { cn } from "@/lib/cn";
import { int, shortPath, size } from "@/lib/format";

/** the inspector widens while a drawer is open (Shell counts them) */
export const Reading = createContext<(open: boolean) => void>(() => {});

const homeOf = (p: string) => /^(\/home\/[^/]+|\/Users\/[^/]+|\/root)/.exec(p || "")?.[0] ?? null;
export const short = (p: string) => (String(p).startsWith("~") ? p : shortPath(p, homeOf(p)));

export function CopyPath({ path }: { path: string }) {
  return (
    <button type="button" title={`Copy the path: ${path}`} aria-label={`Copy ${path}`} onClick={() => navigator.clipboard?.writeText(path)}
      className="flex-none cursor-pointer p-1 text-fog hover:text-paper"><Copy size={12} /></button>
  );
}

/** a drawer: its label, a few words after it, its content mounted the first time it opens */
export function Drawer({ label, meta, title, open: initially = false, children }: { label: string; meta?: ReactNode; title?: string; open?: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(initially);
  const [seen, setSeen] = useState(initially);
  const reading = useContext(Reading);
  useEffect(() => { if (!open) return; reading(true); return () => reading(false); }, [open, reading]);
  return (
    <details open={open} onToggle={(e) => { const o = e.currentTarget.open; setOpen(o); if (o) setSeen(true); }}
      className="my-2 rounded-sm border border-line">
      <summary title={title} className="flex cursor-pointer list-none items-baseline gap-3 px-3 py-2 hover:bg-ridge before:w-2.5 before:text-meta before:text-fog before:content-['▸'] [details[open]>&]:border-b [details[open]>&]:border-line [details[open]>&]:before:content-['▾']">
        <span className="font-semibold">{label}</span><span className="text-fog">{meta}</span>
      </summary>
      {seen && <div className="p-3">{children}</div>}
    </details>
  );
}

/** a drawer with nothing behind it: said, not opened */
export function Absent({ label, why }: { label: string; why: string }) {
  return (
    <div title={why} className="my-2 flex items-baseline gap-3 rounded-sm border border-line py-2 pr-3 pl-[34px] text-fog">
      <span>{label}</span><span>{why}</span>
    </div>
  );
}

export type Entry = { rel: string; key: string; meta?: ReactNode; title?: string; [more: string]: unknown };

/** the layout of every drawer: entries in a tree on the left, the chosen one shown on the right by `show` */
export function Browser<E extends Entry>({ head, entries, main, show, folders = {} }: {
  head?: ReactNode; entries: E[]; main?: string | null; show: (e: E) => ReactNode; folders?: Record<string, { meta?: ReactNode; title?: string }>;
}) {
  const first = entries.find((e) => e.key === main) ?? entries[0];
  const [chosen, setChosen] = useState<string | undefined>(first?.key);
  const entry = entries.find((e) => e.key === chosen);
  return (
    <div className="grid grid-cols-[minmax(180px,32%)_minmax(0,1fr)] items-start gap-3 @max-[620px]:grid-cols-1">
      <div role="tree" className="max-h-[62vh] overflow-auto rounded-sm border border-line bg-pit py-1 font-mono text-meta/[1.6]">
        {head && <div className="mb-1 border-b border-line px-2 pb-1 font-sans text-fog">{head}</div>}
        <TreeLevel entries={entries} chosen={chosen} choose={setChosen} depth={0} folders={folders} />
      </div>
      <div className="min-w-0">{entry ? show(entry) : null}</div>
    </div>
  );
}

function TreeLevel<E extends Entry>({ entries, chosen, choose, depth, folders }: {
  entries: E[]; chosen?: string; choose: (k: string) => void; depth: number; folders: Record<string, { meta?: ReactNode; title?: string }>;
}) {
  const here = entries.filter((f) => !f.rel.includes("/"));
  const below = new Map<string, E[]>();
  for (const f of entries.filter((x) => x.rel.includes("/"))) {
    const [folder, ...rest] = f.rel.split("/");
    if (!below.has(folder)) below.set(folder, []);
    below.get(folder)!.push({ ...f, rel: rest.join("/") });
  }
  return (
    <>
      {[...below].map(([folder, inside]) => (
        <details key={folder} open={depth < 1}>
          <summary title={folders[folder]?.title ?? `${folder}/: ${inside.length} entries`}
            className="flex cursor-pointer list-none gap-2 px-2 py-px text-fog before:w-2.5 before:content-['▸'] [details[open]>&]:before:content-['▾']">
            <span className="flex-1">{folder}/</span><span>{folders[folder]?.meta ?? int(inside.length)}</span>
          </summary>
          <div className="ml-3 w-[calc(100%-12px)]">
            <TreeLevel entries={inside} chosen={chosen} choose={choose} depth={depth + 1} folders={folders} />
          </div>
        </details>
      ))}
      {here.map((f) => (
        <button key={f.key} type="button" role="treeitem" aria-selected={f.key === chosen} title={f.title ?? `Read ${f.rel}`} onClick={() => choose(f.key)}
          className={cn("flex w-full cursor-pointer gap-2 px-2 py-px text-left text-paper hover:bg-ridge", f.key === chosen && "bg-lucid/20")}>
          <span className="min-w-0 flex-1 truncate">{f.rel}</span><span className="text-fog">{f.meta}</span>
        </button>
      ))}
    </>
  );
}

export type FileRead = {
  path: string; bytes?: number | null; text?: string | null; binary?: boolean; first_line?: number | null;
  ranges?: [number, number][]; focus?: number | null; tail?: boolean; truncated?: boolean;
};

/** a file as an editor shows it: its path (copy it), numbered lines, some highlighted, scrolled to the focus (or to
 * the end for a log read from its end) */
export function FileView({ f, lines, actions }: { f: FileRead; lines?: [number, number][]; actions?: ReactNode }) {
  const ranges = f.ranges ?? lines ?? [];
  const meta = [size(f.bytes), f.tail ? "its end" : f.truncated ? "its start" : null, ranges.length ? `${int(ranges.length)} highlighted` : null].filter(Boolean).join(" · ");
  return (
    <>
      <div className="mb-1 flex items-baseline gap-2 text-meta">
        <span className="font-mono [overflow-wrap:anywhere]" title={f.path}>{short(f.path)}</span>
        <span className="text-fog">{meta}</span><CopyPath path={f.path} />{actions}
      </div>
      {f.binary ? <p className="text-fog">binary</p> : <Code text={f.text ?? ""} first={f.first_line ?? 1} ranges={ranges} focus={f.focus} end={f.tail} />}
    </>
  );
}

export function Code({ text, first = 1, ranges = [], focus, end, className }: {
  text: string; first?: number | null; ranges?: [number, number][]; focus?: number | null; end?: boolean; className?: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const rows = useMemo(() => String(text).split("\n"), [text]);
  useLayoutEffect(() => {
    const b = box.current;
    if (!b) return;
    if (focus) {
      const at = b.querySelector<HTMLElement>(`[data-n="${focus}"]`);
      if (at) b.scrollTop = at.offsetTop - b.clientHeight / 3;
    } else if (end) b.scrollTop = b.scrollHeight;
  }, [focus, end, text]);
  const marked = (n: number) => ranges.some(([a, b]) => n >= a && n <= b);
  return (
    <div ref={box} className={cn("code relative max-h-[62vh]", className)}>
      {rows.map((line, k) => {
        const n = first == null ? null : first + k;
        return (
          <div key={k} data-n={n ?? ""} className={cn("line", n != null && marked(n) && "marked")}>
            <span className="ln">{n ?? ""}</span><span className="lt">{line || " "}</span>
          </div>
        );
      })}
    </div>
  );
}

// ---------- where an element was used ----------
// In the frame, the sessions by their number (the latest first), under each the days it was used with how many
// uses; on the right, the session's name, then one line per use of that day (its line, its time, what the log
// adds), each opening the session at that line in a new tab.
export type Uses = { total: number; uses: { session_id: string; seq: number; at: string; what?: string | null; ok?: boolean | null }[]; sessions?: Record<string, string> };

const DAY = new Intl.DateTimeFormat("fr-FR", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
const HM = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit" });
const HMS = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const plural = (n: number, word: string) => `${int(n)} ${word}${n > 1 ? "s" : ""}`;

export function UsesView({ d, name = "" }: { d: Uses; name?: string }) {
  if (!d.total) return <p className="text-fog">never</p>;
  const sessions = new Map<string, Uses["uses"]>();
  for (const u of d.uses) { if (!sessions.has(u.session_id)) sessions.set(u.session_id, []); sessions.get(u.session_id)!.push(u); }
  const latest = (list: Uses["uses"]) => list.reduce((a, u) => (u.at > a ? u.at : a), list[0].at);
  const num = (sid: string) => String(sid).slice(0, 8);
  const nameOf = (sid: string) => d.sessions?.[sid] ?? null;
  type UseEntry = Entry & { sid: string; day: string; list: Uses["uses"] };
  const entries: UseEntry[] = [];
  const folders: Record<string, { meta: ReactNode; title: string }> = {};
  for (const [sid, list] of [...sessions].sort(([, a], [, b]) => latest(b).localeCompare(latest(a)))) {
    folders[num(sid)] = { meta: int(list.length), title: `Session ${sid}${nameOf(sid) ? `\n${nameOf(sid)}` : ""}\n${plural(list.length, "use")}` };
    const days = new Map<string, Uses["uses"]>();
    for (const u of list) { const day = DAY.format(new Date(u.at)); if (!days.has(day)) days.set(day, []); days.get(day)!.push(u); }
    for (const [day, mine] of days) {
      entries.push({ rel: `${num(sid)}/${day.replace(/\//g, "-")}`, key: `${sid}|${day}`, sid, day, list: mine, meta: int(mine.length),
        title: `${plural(mine.length, "use")} on ${day}, the last at ${HM.format(new Date(latest(mine)))}. Click: see them` });
    }
  }
  // the log's words for a use, without the element's own name
  const said = (u: Uses["uses"][number]) => {
    const text = String(u.what ?? "").trim();
    const rest = name ? text.replace(name, "").replace(/^\s*[A-Za-z_]+\s*$/, "").trim() : text;
    return rest ? text : "";
  };
  const head = d.total > d.uses.length ? `${int(d.uses.length)} latest of ${int(d.total)} uses` : `${plural(d.total, "use")} · ${plural(sessions.size, "session")}`;
  return (
    <Browser head={head} entries={entries} folders={folders} show={(e) => (
      <>
        <div className="mb-1 flex items-baseline gap-2 text-meta">
          <span className="min-w-0 truncate font-semibold" title={nameOf(e.sid) ?? e.sid}>{nameOf(e.sid) ?? num(e.sid)}</span>
          <span className="text-fog">{e.day} · {plural(e.list.length, "use")}</span>
          <Link to={`/session?${new URLSearchParams({ session: e.sid })}`} target="_blank" rel="noopener" title={`Open this session in a new tab (${e.sid})`} className="text-lucid"><ExternalLink size={12} /></Link>
        </div>
        <ul>
          {[...e.list].sort((a, b) => b.at.localeCompare(a.at)).map((u) => (
            <li key={u.seq}>
              <Link to={`/session?${new URLSearchParams({ session: e.sid, event: String(u.seq) })}`} target="_blank" rel="noopener"
                title={`Line #${u.seq}: click to open the session at this line, in a new tab`}
                className="grid grid-cols-[64px_72px_minmax(0,1fr)_auto] items-baseline gap-3 border-b border-line px-2 py-1 text-dense no-underline hover:bg-ridge">
                <span className="font-mono text-lucid">#{u.seq}</span>
                <span className="font-mono text-fog">{HMS.format(new Date(u.at))}</span>
                <span className="truncate font-mono text-meta" title={said(u)}>{said(u)}</span>
                {u.ok === false ? <span className="text-check">failed</span> : <span />}
              </Link>
            </li>
          ))}
        </ul>
      </>
    )} />
  );
}
