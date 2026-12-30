// What the sections of System share: the data they read (polled), a group, a row, a path, the reader of a file of
// the data folder, following the dashboard when it restarts.
/* The shapes below come from the dashboard as JSON; they are read loosely where the server owns them. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Loading } from "@/components/Loading";
import { Absent, Browser, CopyPath, Drawer, FileView, short, type FileRead } from "@/components/Reader";
import { get } from "@/lib/api";
import { cn } from "@/lib/cn";
import { int, size } from "@/lib/format";

export type Any = any;

export type Core = { settings: Any; live: Any; rt: Any; harn: Any };
export type SystemData = {
  core?: Core; data?: Any; db?: Any; labels: Any[]; layers: Any[]; prices: Any[];
  refresh: (what?: ("core" | "data" | "rules" | "prices")[]) => Promise<void>;
};

/** everything System shows: what runs (every 5 s), the data folder, the rules, the prices */
export function useSystemData(): SystemData {
  const queries = useQueryClient();
  const core = useQuery({
    queryKey: ["system", "core"],
    queryFn: async (): Promise<Core> => {
      const [settings, live, rt, harn] = await Promise.all([get("/api/settings/services"), get("/api/connections"),
        get("/api/runtime").catch(() => null), get("/api/map/harnesses").catch(() => ({}))]);
      return { settings, live, rt, harn };
    },
    refetchInterval: 5000,
  });
  const data = useQuery({ queryKey: ["system", "data"], queryFn: () => Promise.all([get<Any>("/api/data").catch(() => null), get<Any>("/api/database").catch(() => null)]) });
  const rules = useQuery({ queryKey: ["system", "rules"], queryFn: () => Promise.all([get<Any[]>("/api/labels").catch(() => []), get<Any[]>("/api/layers").catch(() => [])]) });
  const prices = useQuery({ queryKey: ["system", "prices"], queryFn: () => get<Any>("/api/prices").then((p) => p.providers as Any[]).catch(() => []) });
  return {
    core: core.data, data: data.data?.[0], db: data.data?.[1], labels: rules.data?.[0] ?? [], layers: rules.data?.[1] ?? [], prices: prices.data ?? [],
    refresh: async (what = ["core", "data", "rules", "prices"]) => {
      await Promise.all(what.map((w) => queries.invalidateQueries({ queryKey: ["system", w] })));
      if (what.includes("rules")) await queries.invalidateQueries({ queryKey: ["labels"] });
    },
  };
}

export const serviceOf = (core: Core | undefined, name: string) => core?.settings?.services.find((s: Any) => s.name === name);
export const valuesOf = (core: Core | undefined, name: string): Record<string, Any> =>
  Object.fromEntries((serviceOf(core, name)?.fields ?? []).map((f: Any) => [f.key, f.value]));

// What is on this machine. The pages leave out what is not: a harness whose folder is not there (core/connect.py:
// "not installed"), a program behind a listener with nothing of it here (capture/stack/runtime.py: `installed`: no
// answer, no port, no process, not on the PATH). Read again at each poll: a program installed later appears by itself.
// A program a harness is routed through stays, gone or not: its way must stay visible to be changed back.
export const installedClients = (core: Core | undefined): Any[] => (core?.live?.clients ?? []).filter((c: Any) => c.state !== "not installed");
export function installedPrograms(core: Core | undefined): Set<string> {
  const routed = (core?.live?.clients ?? []).map((c: Any) => String(c.path ?? c.route ?? "").split("+")[0]);
  // before /api/runtime answers, nothing is known: every program is kept
  if (!core?.rt?.programs) return new Set((core?.settings?.local_servers ?? []).map((s: Any) => s.id));
  return new Set(core.rt.programs.filter((p: Any) => p.installed !== false || routed.includes(p.id)).map((p: Any) => p.id));
}
/** the names of what is left out, for a line under the rows: "" when nothing is */
export const leftOut = (names: string[]) => (names.length ? `Not on this machine, not shown: ${names.join(", ")}` : "");

/** a group of rows: its title fixed on top while its rows scroll */
export function Group({ title, end, children }: { title: ReactNode; end?: ReactNode; children: ReactNode }) {
  return (
    <section className="mb-3">
      <div className="sticky top-0 z-[3] flex h-10 items-center gap-3 border-y border-line bg-slate px-4 text-lead font-semibold">
        {title}
        {end && <span className="ml-auto flex items-center gap-2 text-dense font-normal">{end}</span>}
      </div>
      {children}
    </section>
  );
}

export function SubHead({ children }: { children: ReactNode }) {
  return <div className="flex items-baseline gap-2 border-b border-line bg-ink py-1 pr-4 pl-9 text-dense font-semibold text-fog">{children}</div>;
}

/** the titles of a list; "#" before a title: a number, right-aligned */
export function Head({ template, titles }: { template: string; titles: string[] }) {
  return (
    <div className="grid min-h-7 items-center gap-3 border-b border-line px-4 pl-9 text-meta text-fog" style={{ gridTemplateColumns: template }}>
      {titles.map((t, i) => <span key={i} className={t.startsWith("#") ? "text-right" : "truncate"}>{t.replace(/^#/, "")}</span>)}
    </div>
  );
}

/** a row of a list: its key decides its selection (↑ ↓ follow the keys in the order drawn); a click opens it */
export function Row({ k, template, selected, onPick, state, title, children, className }: {
  k: string; template: string; selected: boolean; onPick: (k: string) => void; state?: string | null; title?: string; children: ReactNode; className?: string;
}) {
  return (
    <div role="row" tabIndex={0} data-key={k} aria-selected={selected} title={title ?? "Click: its detail in the panel on the right"}
      onClick={(e) => { if (!(e.target as HTMLElement).closest("button, input, select, a, label")) onPick(k); }}
      onKeyDown={(e) => { if (e.key === "Enter" && e.target === e.currentTarget) onPick(k); }}
      className={cn("grid min-h-9 cursor-pointer items-center gap-3 border-b border-line px-4 py-1 pl-9 hover:bg-slate aria-selected:bg-ridge aria-selected:shadow-[inset_2px_0_var(--color-lucid)]",
        state === "problem" && "bg-check/[0.08] shadow-[inset_2px_0_var(--color-check)]", className)}
      style={{ gridTemplateColumns: template }}>
      {children}
    </div>
  );
}

/** a path as the pages write it (~ for the home folder), copied whole */
export function PathValue({ path }: { path?: string | null }) {
  if (!path) return null;
  return <span className="inline-flex items-center gap-1"><span className="font-mono [overflow-wrap:anywhere]">{short(path)}</span><CopyPath path={path} /></span>;
}

export const sumBytes = (list: Any[]) => list.reduce((n, e) => n + (e.bytes || 0), 0);
export const linesWith = (needle: string) => (text: string): [number, number][] =>
  text.split("\n").flatMap((l, n) => (l.includes(needle) ? [[n + 1, n + 1] as [number, number]] : []));

/** an element of the inventory (/api/data) in the reader: its files in the frame, one read on the right. `lines`: the
 * lines to highlight when the server gives none (a setting's key in services.json) */
export function DataReader({ entries, id, label, meta, title, lines }: {
  entries?: Any[]; id: string; label: string; meta?: string; title?: string; lines?: (text: string) => [number, number][];
}) {
  const e = entries?.find((x) => x.id === id);
  if (!e || !e.actions.includes("read")) return <Absent label={label} why={e ? "not shown: keys or binary" : "no file"} />;
  return (
    <Drawer label={label} meta={meta ?? (e.files != null ? `${int(e.files)} files · ${size(e.bytes)}` : size(e.bytes))}
      title={title || `Read ${e.name}: its files in a tree, each read when chosen, secrets masked`}>
      <DataTree id={id} lines={lines} />
    </Drawer>
  );
}

function DataTree({ id, lines }: { id: string; lines?: (text: string) => [number, number][] }) {
  const q = useQuery({ queryKey: ["data-tree", id], queryFn: () => get<{ files: { rel: string; path: string; bytes: number }[]; cut?: boolean; main?: string }>(`/api/data/tree?${new URLSearchParams({ id })}`) });
  return (
    <Loading q={q}>{(t) => !t.files.length ? <p className="text-fog">empty</p> : (
      <Browser head={`${int(t.files.length)}${t.cut ? "+" : ""} file${t.files.length > 1 ? "s" : ""} · ${size(t.files.reduce((a, f) => a + f.bytes, 0))}`} main={t.main}
        entries={t.files.map((f) => ({ rel: f.rel, key: f.path, meta: size(f.bytes), title: f.path }))}
        show={(x) => <DataFile id={id} path={x.key} lines={lines} />} />
    )}</Loading>
  );
}

function DataFile({ id, path, lines }: { id: string; path: string; lines?: (text: string) => [number, number][] }) {
  const q = useQuery({ queryKey: ["data-file", id, path], queryFn: () => get<FileRead>(`/api/data/file?${new URLSearchParams({ id, path })}`) });
  return (
    <Loading q={q}>{(f) => {
      if (lines && !f.binary && !(f.ranges ?? []).length) {
        const ranges = lines(f.text ?? "");
        return <FileView f={{ ...f, ranges, focus: ranges[0]?.[0] ?? null }} />;
      }
      return <FileView f={f} />;
    }}</Loading>
  );
}

/** the dashboard restarted by a separate process: wait for another one to answer, then reload (on its new port) */
export async function follow(answer: { pid: number; port?: number | null }) {
  const here = location.port || (location.protocol === "https:" ? "443" : "80");
  const moved = answer.port != null && String(answer.port) !== here;
  const base = moved ? `${location.protocol}//${location.hostname}:${answer.port}` : "";
  const end = Date.now() + 30000;
  while (Date.now() < end) {
    await new Promise((r) => setTimeout(r, 500));
    try {
      if (!moved) {
        const res = await fetch("/api/health", { cache: "no-store" });
        if (res.ok && (await res.json()).pid !== answer.pid) { location.reload(); return true; }
      } else {
        await fetch(`${base}/api/health`, { mode: "no-cors", cache: "no-store" });
        location.href = base + location.pathname + location.hash;
        return true;
      }
    } catch { /* between the two */ }
  }
  return false;
}

/** a command line as a shell would read it: the program and its words, then one option (and its value) per line */
export function commandLines(args: string[]) {
  const q = (a: string) => (/[\s"'$`\\|&;<>()]/.test(a) || a === "" ? `'${a.replace(/'/g, "'\\''")}'` : a);
  const lines = [q(args[0])];
  let i = 1;
  while (i < args.length && !args[i].startsWith("-")) lines[0] += ` ${q(args[i++])}`;
  for (; i < args.length; i++) {
    let line = q(args[i]);
    if (args[i].startsWith("-") && !args[i].includes("=") && i + 1 < args.length && !args[i + 1].startsWith("-")) line += ` ${q(args[++i])}`;
    lines.push(line);
  }
  return lines.map((l, n) => (n < lines.length - 1 ? `${l} \\` : l));
}
