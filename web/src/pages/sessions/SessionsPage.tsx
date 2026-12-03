// Sessions (IA/PLAN_REFONTE.md, page 3): a session as you lived it. The sessions and their filters in the rail; the
// session's actions in the toolbar; then the session itself: its identity, its figures, the context round by round,
// and its exchanges, each with its rounds (flow/*). A link with ?session=…&event=N opens that line in place; ?seq=N
// opens the round of that call.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { Loading } from "@/components/Loading";
import { Button } from "@/components/ui/button";
import { Search, Select } from "@/components/ui/input";
import { Logo, useLogos } from "@/components/ui/marks";
import { get, send } from "@/lib/api";
import { cn } from "@/lib/cn";
import { int, pct, tokens, usd, when } from "@/lib/format";
import { useKept } from "@/lib/kept";
import { Empty, Shell } from "@/shell/Shell";
import { SessionCounts } from "./flow/costs";
import { ExchangeCard, OpeningCard } from "./flow/exchanges";
import type { Any } from "./flow/knowledge";
import { FlowProvider, useFlow, waitFor } from "./flow/state";
import { ContextChart, Logs, ModelFilter, Recap, Sources } from "./Head";
import "./sessions.css";

// ---------- the sessions, in the rail: search, sort, filters ----------
const DAY_KEYS = ["today", "yesterday", "this week", "this month", "older"];
const periodOf = (s: Any) => {
  const d = new Date(s.last_at), now = new Date();
  const days = Math.round((+new Date(now.getFullYear(), now.getMonth(), now.getDate()) - +new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 86400000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : days < 7 ? "this week" : days < 31 ? "this month" : "older";
};
type Facet = { id: string; label: string; tip: string; values: (s: Any) => string[]; order?: (a: string, b: string) => number; group?: string };
const FACETS: Facet[] = [
  { id: "harness", label: "Harness", tip: "The program that built the context and ran the loop", values: (s) => s.clients.map((c: Any) => c.name) },
  { id: "inference", label: "Inference", tip: "What ran the model: a provider's API or a local server", values: (s) => s.vendors.map((v: Any) => v.name) },
  { id: "via", label: "Via", tip: "The gateway the calls went through (none: straight to the provider)", values: (s) => ((s.gateways ?? []).length ? s.gateways.map((g: Any) => g.name) : ["none"]) },
  { id: "interface", label: "Interface", tip: "Where the harness was reached from", values: (s) => (s.interface ? [s.interface.name] : []) },
  { id: "model", label: "Model", tip: "The models that answered", values: (s) => s.models },
  { id: "layer", label: "Layer", tip: "What sits on top of the harness (hooks, skills, instructions)", values: (s) => (s.layers.length ? s.layers.map((l: Any) => l.name) : ["none"]) },
  { id: "period", label: "Period", tip: "When it was last active", values: (s) => [periodOf(s)], order: (a, b) => DAY_KEYS.indexOf(a) - DAY_KEYS.indexOf(b) },
  { id: "version", label: "Release", tip: "The harness's release", values: (s) => (s.version ? [s.version] : []), order: (a, b) => b.localeCompare(a, undefined, { numeric: true }) },
  { id: "errors", label: "Tool errors", tip: "Sessions where a tool said it failed", values: (s) => [s.tool_errors ? "with errors" : "none"] },
  // the extensions it used: one filter per kind, under one heading
  ...([["tool", "Tools", "The tools of the harness the model called"], ["mcp_server", "MCP servers", "The MCP servers whose tools the model called"],
    ["skill", "Skills", "The skills the model loaded"], ["agent", "Agents", "The agents the model started"], ["hook", "Hooks", "The hooks that ran"]] as [string, string, string][])
    .map(([kind, label, tip]) => ({ id: `ext-${kind}`, label, tip, group: "Extensions", values: (s: Any) => s.extensions?.[kind] ?? [] })),
];
const FACET_SHOWN = 10;
const lengthOf = (s: Any) => +new Date(s.last_at) - +new Date(s.first_at);
type Sort = { id: string; label: string; time?: string; by: (s: Any) => number | null; shown?: (s: Any) => string };
const SORTS: Sort[] = [
  { id: "recent", label: "Last activity, newest first", time: "last_at", by: (s) => +new Date(s.last_at) },
  { id: "started", label: "Started, newest first", time: "first_at", by: (s) => +new Date(s.first_at) },
  { id: "first", label: "Started, oldest first", time: "first_at", by: (s) => -new Date(s.first_at) },
  { id: "cost", label: "Highest API price", by: (s) => s.cost, shown: (s) => usd(s.cost) },
  { id: "calls", label: "Most calls", by: (s) => s.main, shown: (s) => `${int(s.main)} calls` },
  { id: "messages", label: "Most messages", by: (s) => s.prompts, shown: (s) => `${int(s.prompts)} messages` },
  { id: "tools", label: "Most tool calls", by: (s) => s.tool_calls, shown: (s) => `${int(s.tool_calls)} tool calls` },
  { id: "errors", label: "Most tool errors", by: (s) => s.tool_errors || null, shown: (s) => `${int(s.tool_errors)} errors` },
  { id: "context", label: "Largest context", by: (s) => s.max_context || null, shown: (s) => `${tokens(s.max_context)} max` },
  { id: "tokens", label: "Most tokens", by: (s) => (s.tokens_in + s.tokens_out) || null, shown: (s) => tokens(s.tokens_in + s.tokens_out) },
  { id: "cache", label: "Best cache share", by: (s) => (s.tokens_in ? s.cache_read / s.tokens_in : null), shown: (s) => `${pct(s.cache_read, s.tokens_in)} cache` },
  { id: "length", label: "Longest", by: lengthOf, shown: (s) => `${Math.round(lengthOf(s) / 60000)} min` },
];
const nameOf = (s: Any) => s.title || (s.prompt ? s.prompt.replace(/\s+/g, " ").slice(0, 90) : null) || s.session_id.slice(0, 8);
type Kept = { sort: string; programs: boolean; opened: string[]; filters: boolean; chosen: Record<string, string[]> };

function Rail({ sessions, current, pick, query, setQuery }: { sessions: Any[]; current: string | null; pick: (id: string) => void; query: string; setQuery: (q: string) => void }) {
  const [kept, setKept] = useKept<Kept>("ui.sessions", { sort: "recent", programs: false, opened: [], filters: false, chosen: {} });
  const [whole, setWhole] = useState<Set<string>>(new Set());
  const logos = useLogos();  // which gateways have a mark: the others are named
  const sort = SORTS.find((x) => x.id === kept.sort) ?? SORTS[0];
  const chosen = (id: string) => new Set(kept.chosen[id] ?? []);
  const toggle = (id: string, v: string, on: boolean) => setKept((k) => {
    const set = new Set(k.chosen[id] ?? []);
    if (on) set.add(v); else set.delete(v);
    return { ...k, chosen: { ...k.chosen, [id]: [...set] } };
  });
  const matches = (s: Any) => !query || [s.title, s.prompt, s.workdir, s.session_id, ...s.models].some((v) => String(v ?? "").toLowerCase().includes(query));
  const passes = (s: Any, f: Facet) => { const c = chosen(f.id); return !c.size || f.values(s).some((v) => c.has(v)); };
  // the sessions a facet's counts are taken over: every other filter applied, not its own
  const pool = (except: Facet | null) => sessions.filter((s) => (kept.programs || s.started_by !== "program") && matches(s) && FACETS.every((f) => f === except || passes(s, f)));
  const shown = pool(null).sort((a, b) => (sort.by(b) ?? -Infinity) - (sort.by(a) ?? -Infinity));
  const active = FACETS.filter((f) => chosen(f.id).size).length;
  const programs = sessions.filter((s) => s.started_by === "program").length;
  const facets = FACETS.map((f) => {
    const base = pool(f), counts = new Map<string, number>();
    for (const s of base) for (const v of new Set(f.values(s))) counts.set(v, (counts.get(v) || 0) + 1);
    for (const v of chosen(f.id)) if (!counts.has(v)) counts.set(v, 0);
    // nothing to choose: no value, or one that every session has
    if (!chosen(f.id).size && (!counts.size || (counts.size === 1 && [...counts.values()][0] === base.length))) return null;
    const values = [...counts].sort(f.order ? ([a], [b]) => f.order!(a, b) : ([, a], [, b]) => b - a);
    const all = whole.has(f.id) || values.length <= FACET_SHOWN + 2;
    const list = all ? values : values.filter(([v], i) => i < FACET_SHOWN || chosen(f.id).has(v));
    const open = kept.opened.includes(f.id) || chosen(f.id).size > 0;
    return { f, node: (
      <details key={f.id} open={open} className="rounded-sm border border-line"
        onToggle={(e) => { const o = e.currentTarget.open; setKept((k) => ({ ...k, opened: o ? [...new Set([...k.opened, f.id])] : k.opened.filter((x) => x !== f.id) })); }}>
        <summary title={f.tip} className="flex cursor-pointer list-none justify-between px-2 py-0.5 text-dense hover:bg-slate">
          <span>{f.label}</span>{chosen(f.id).size ? <span className="text-meta text-lucid">{chosen(f.id).size} ✓</span> : <span className="text-fog">{int(values.length)}</span>}
        </summary>
        {list.map(([v, n]) => (
          <label key={v} title={`${f.label}: ${v} (${n} session${n > 1 ? "s" : ""} with the other filters)`}
            className="grid cursor-pointer grid-cols-[16px_minmax(0,1fr)_auto] items-center gap-2 px-2 py-px text-dense hover:bg-slate">
            <input type="checkbox" checked={chosen(f.id).has(v)} onChange={(e) => toggle(f.id, v, e.target.checked)} />
            <span className="truncate">{v}</span><span className="text-fog">{int(n)}</span>
          </label>
        ))}
        {list.length < values.length && <button type="button" className="cursor-pointer px-2 text-meta text-lucid" onClick={() => setWhole((w) => new Set([...w, f.id]))}
          title={`Show the ${values.length - list.length} other values of this filter`}>{values.length - list.length} more</button>}
      </details>
    ) };
  }).filter(Boolean) as { f: Facet; node: React.ReactNode }[];
  const groups = [...new Set(facets.filter(({ f }) => f.group).map(({ f }) => f.group!))];

  const item = (s: Any) => (
    <button key={s.session_id} type="button" aria-current={s.session_id === current || undefined} onClick={() => pick(s.session_id)}
      title={`${nameOf(s)}\n${s.session_id}\n${when(s.first_at)} → ${when(s.last_at)}\nClick: open this session`}
      className="flex w-full cursor-pointer flex-col gap-0.5 border-b border-l-2 border-line border-l-transparent px-3 py-2 text-left hover:bg-slate aria-[current]:border-l-lucid aria-[current]:bg-slate">
      <span className="flex min-w-0 items-center gap-2">
        <Logo id={s.clients[0]?.id} className="h-3.5 w-3.5" /><span className="truncate">{nameOf(s)}</span>
        {(s.vendors.length > 0 || (s.gateways ?? []).length > 0) && (
          <span className="ml-auto flex flex-none items-center gap-1"
            title={[s.clients.map((c: Any) => c.name).join(", ") || "harness", ...(s.gateways ?? []).map((g: Any) => g.name), s.vendors.map((v: Any) => v.name).join(", ")].filter(Boolean).join(" → ")}>
            <span className="text-meta text-fog">→</span>
            {/* harness → gateway → provider: the gateway's mark, its name when it has none */}
            {(s.gateways ?? []).length > 0 && <>
              {s.gateways.map((g: Any) => logos[g.id]
                ? <Logo key={g.id} id={g.id} className="h-3.5 w-3.5" />
                : <span key={g.id} className="text-meta text-fog">{g.name}</span>)}
              {s.vendors.length > 0 && <span className="text-meta text-fog">→</span>}
            </>}
            {s.vendors.map((v: Any) => <Logo key={v.id} id={v.id} className="h-3.5 w-3.5" />)}
          </span>
        )}
      </span>
      <span className="flex flex-wrap gap-x-3 text-meta text-fog">
        <span>{sort.shown ? sort.shown(s) : new Date(s[sort.time!]).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}</span>
        {s.interface && <span>{s.interface.name}</span>}
        {s.cost != null && <span>{usd(s.cost)}</span>}
        {s.tool_errors > 0 && <span className="text-check" title={`${s.tool_errors} tool result${s.tool_errors > 1 ? "s" : ""} said they failed in this session`}>{s.tool_errors} tool error{s.tool_errors > 1 ? "s" : ""}</span>}
        {s.started_by === "program" && <span title="Launched by a program (a hook or a script), not typed">⚙ program</span>}
        <span className="font-mono" title={s.session_id}>{s.session_id.slice(0, 8)}</span>
      </span>
    </button>
  );
  // grouped by day when sorted by time, flat with the measure the list is sorted on otherwise
  const blocks: { day: string; list: Any[] }[] = [];
  if (sort.time) for (const s of shown) {
    const d = new Date(s[sort.time]).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
    if (blocks.at(-1)?.day !== d) blocks.push({ day: d, list: [] });
    blocks.at(-1)!.list.push(s);
  }
  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-none flex-col gap-2 border-b border-line p-3">
        <div className="flex gap-2">
          <Search className="w-full" placeholder="Find a session" aria-label="Find a session" value={query} onChange={(e) => setQuery(e.target.value.trim().toLowerCase())}
            title="Keep the sessions whose title, first message, folder, model or id contains this text" />
          {(active > 0 || query) && <Button size="small" variant="ghost" aria-label="Reset the filters" onClick={() => { setKept((k) => ({ ...k, chosen: {} })); setQuery(""); }}
            title={`Show every session again: ${[active ? `clear ${active} filter${active > 1 ? "s" : ""}` : "", query ? `empty the search “${query}”` : ""].filter(Boolean).join(", ")}`}>
            <RotateCcw size={12} />Reset</Button>}
        </div>
        <div className="flex gap-2">
          <Select className="min-w-0 flex-1" value={sort.id} aria-label="Sort" title="The order of the list" onChange={(e) => setKept((k) => ({ ...k, sort: e.target.value }))}>
            {SORTS.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
          </Select>
          <Button size="small" aria-expanded={kept.filters} onClick={() => setKept((k) => ({ ...k, filters: !k.filters }))}
            title={kept.filters ? "Fold the filters away" : `Show the filters: harness, inference, via, interface, model, layer, period, release, tool errors; the extensions used${!kept.programs && programs ? `\n${programs} sessions launched by a program are hidden` : ""}`}>
            {kept.filters ? "▾" : "▸"} Filters{active > 0 && <span className="text-lucid"> · {active} set</span>}
          </Button>
        </div>
        {kept.filters && (
          <div className="flex max-h-[45vh] flex-col gap-1 overflow-auto">
            {facets.filter(({ f }) => !f.group).map(({ node }) => node)}
            <label className="inline-flex items-center gap-2 py-1 text-dense" title="Sessions a hook or a script launched (every message sent by a program): hidden unless ticked">
              <input type="checkbox" checked={kept.programs} onChange={(e) => setKept((k) => ({ ...k, programs: e.target.checked }))} />Launched by a program ({int(programs)})
            </label>
            {groups.map((g) => [
              <div key={g} className="mt-1 text-meta tracking-wider text-fog uppercase" title="The sessions that used them: several ticked in one filter, any of them; in several filters, all of them">{g}</div>,
              ...facets.filter(({ f }) => f.group === g).map(({ node }) => node)])}
          </div>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        <div className="px-3 py-1 text-meta text-fog">{int(shown.length)} of {int(sessions.length)} sessions</div>
        {sort.time ? blocks.map((b) => (
          <div key={b.day}><div className="sticky top-0 z-[1] border-b border-line bg-ink px-3 py-1 text-meta font-semibold text-fog">{b.day}</div>{b.list.map(item)}</div>
        )) : shown.map(item)}
        {!shown.length && <Empty>Nothing matches</Empty>}
      </div>
    </div>
  );
}

// ---------- the page ----------
export function SessionsPage() {
  const [params, setParams] = useSearchParams();
  const sessions = useQuery({ queryKey: ["flow-sessions"], queryFn: () => get<Any[]>("/api/flow/sessions"), refetchInterval: 60_000 });
  const list = sessions.data ?? [];
  const wanted = params.get("session");
  // opens on the latest session that is not a program's: a link with ?session= still wins
  const current = wanted && list.some((s) => s.session_id === wanted) ? wanted : (list.find((s) => s.started_by !== "program") ?? list[0])?.session_id ?? null;
  const pick = (id: string) => setParams({ session: id });
  const [query, setQuery] = useState("");  // here, not in the rail: it stays while another session opens
  const rail = <Rail sessions={list} current={current} pick={pick} query={query} setQuery={setQuery} />;
  if (sessions.isPending || sessions.error || !current) {
    return (
      <Shell page="sessions" rail={rail}>
        <div className="p-4">{sessions.isPending ? <div className="skeleton" /> : sessions.error ? <p className="text-off">{(sessions.error as Error).message}</p>
          : <Empty>No harness events yet: run `lucidia proxy start` (it also starts the log collector).</Empty>}</div>
      </Shell>
    );
  }
  return <SessionView key={current} id={current} rail={rail} event={Number(params.get("event")) || null} seq={Number(params.get("seq")) || null} />;
}

function SessionView({ id, rail, event, seq }: { id: string; rail: React.ReactNode; event: number | null; seq: number | null }) {
  const queries = useQueryClient();
  const flow = useQuery({ queryKey: ["flow", id], queryFn: () => get<Any>(`/api/flow?session=${encodeURIComponent(id)}`) });
  const counts = useQuery({ queryKey: ["count-session", id], queryFn: () => get<Any>(`/api/count/session?session=${encodeURIComponent(id)}`).catch(() => null) });
  const [said, setSaid] = useState<string | null>(null);
  const count = useMutation({
    mutationFn: () => send<Any>("POST", `/api/count/session?session=${encodeURIComponent(id)}`, undefined, "count"),
    onSuccess: (d) => { queries.setQueryData(["count-session", id], d); setSaid(`${d.counted_now} counted`); setTimeout(() => setSaid(null), 4000); },
    onError: (e) => { setSaid("failed"); setTimeout(() => setSaid(null), 4000); return e; },
  });
  return (
    <Loading q={flow} rows={6}>{(f) => (
      <FlowProvider id={id} flow={f}>
        <Body rail={rail} counts={counts.data} event={event} seq={seq}
          tools={(close) => (
            <>
              <span className="flex-1" />
              <Button title="Close every open drawer" onClick={close}>Close all</Button>
              <Button disabled={count.isPending} onClick={() => count.mutate()}
                title="Ask the provider to count the whole context of every round of this session exactly (rounds already counted are kept), and compare with what the usage reported. Sends the contexts to its counting endpoint with the credentials of this machine.">
                {count.isPending ? "counting…" : said ?? "Count tokens"}</Button>
              {count.error && <span className="text-dense text-off">{(count.error as Error).message}</span>}
              <Button title="Read the session again" onClick={() => { queries.invalidateQueries({ queryKey: ["flow", id] }); queries.invalidateQueries({ queryKey: ["recap", id] }); }}>Reload</Button>
            </>
          )} />
      </FlowProvider>
    )}</Loading>
  );
}

function Body({ rail, counts, event, seq, tools }: { rail: React.ReactNode; counts: Any; event: number | null; seq: number | null; tools: (close: () => void) => React.ReactNode }) {
  const F = useFlow();
  const followed = useRef(false);
  useEffect(() => {  // a link: ?event=N, the line of that harness-side event; ?seq=N, the round of that call
    if (followed.current) return;
    followed.current = true;
    if (event) { F.showEvent(event); return; }
    if (!seq) return;
    const index = F.flow.exchanges.findIndex((x: Any) => x.children.some((c: Any) => (c.node === "call" && c.seq === seq) || (c.node === "side_calls" && c.children.some((s: Any) => s.seq === seq))));
    if (index < 0) return;
    const side = !F.flow.exchanges[index].children.some((c: Any) => c.node === "call" && c.seq === seq);
    F.setOpen(`x:${index}`, true);
    if (side) F.setOpen(`side:${index}`, true);
    F.setOpen(`r:${seq}`, true);
    waitFor(() => document.querySelector(`[data-round-seq="${seq}"]`)).then((n) => n?.scrollIntoView({ block: "start" }));
  }, [F, event, seq]);
  const cards = useMemo(() => F.flow.exchanges.map((x: Any, i: number) => (x.node === "opening" ? <OpeningCard key={i} x={x} index={i} /> : <ExchangeCard key={i} x={x} index={i} />)), [F.flow.exchanges]);
  return (
    <Shell page="sessions" rail={rail} toolbar={tools(F.closeAll)}>
      <div className={cn("flow p-4")}>
        <Sources />
        <Recap />
        <ContextChart />
        <Logs />
        <ModelFilter />
        {counts && <SessionCounts data={counts} />}
        {cards}
      </div>
    </Shell>
  );
}
