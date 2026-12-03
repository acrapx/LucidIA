// Explorer (IA/PLAN_REFONTE.md, page 4): every row LucidIA stored, as a table. The server filters, sorts, pages and
// counts (/api/explorer, analysis/explorer.py); the page asks for a view and shows what comes back, a page at a time
// as the table scrolls. Tabs: All · Calls (inference; "+ other requests" adds those that carried no messages) ·
// Gateway · Events · Server, each narrowed to one source. Find: in the fields, or with "bodies" in the raw content
// too. A click on a column's header opens its menu: its sort, and its filter shaped by what it holds (values to keep or
// leave out, a text, a number and an operator, a period); nothing of it shows until a filter is set. An edge widens it. A row opens in the inspector. Keyboard: ↑ ↓ move and open, Enter opens, Esc closes.
import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { columnResizingFeature, columnSizingFeature, columnVisibilityFeature, tableFeatures, useTable } from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Columns3, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useSearchParams } from "react-router";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Search, Select } from "@/components/ui/input";
import { Segmented } from "@/components/ui/marks";
import { ApiError, get, qs } from "@/lib/api";
import { cn } from "@/lib/cn";
import { NONE, int, ms, pct, tokens, usd } from "@/lib/format";
import { useKept } from "@/lib/kept";
import { Shell } from "@/shell/Shell";
import { COLUMNS, DEFAULTS, KIND_WORD, what } from "./columns";
import { ColumnHeader, filterText } from "./FilterMenu";
import { RowDetail } from "./RowDetail";
import type { Counters, ExplorerPage as Page, Filter, LabelRule, Tab, View } from "./types";

const TABS: { id: Tab; label: string; title: string }[] = [
  { id: "all", label: "All", title: "Every row: calls and other requests, harness events, server requests" },
  { id: "calls", label: "Calls", title: "The calls to a model (inference): requests that carried messages" },
  { id: "gateway", label: "Gateway", title: "The requests that went through a gateway" },
  { id: "events", label: "Events", title: "The lines of the harnesses' logs" },
  { id: "server", label: "Server", title: "A local server's other routes: slots, tokenize, embeddings, models" },
];
const PAGE_SIZE = 100;
const ROW_HEIGHT = 28;
const features = tableFeatures({ columnVisibilityFeature, columnSizingFeature, columnResizingFeature });
const columnDefs = Object.entries(COLUMNS).map(([id, c]) => ({ id, header: c.title, size: c.size, minSize: 40, maxSize: 900 }));
const isTab = (t: string | null): t is Tab => TABS.some((x) => x.id === t);

type Sort = { field: string; desc: boolean };
type Kept = { tab: Tab; other: boolean; live: boolean; cols: Partial<Record<Tab, string[]>>; widths: Partial<Record<Tab, Record<string, number>>> };

/** the view of the link: ?tab= ?source= ?q= ?bodies=1 ?session= ?f.<field>=<expression or {"in": [...]}> */
function viewOfLink(params: URLSearchParams, kept: Kept): View {
  const filters: Record<string, Filter> = {};
  for (const [k, v] of params) {
    if (!k.startsWith("f.")) continue;
    try { filters[k.slice(2)] = v.startsWith("{") ? JSON.parse(v) : v; } catch { filters[k.slice(2)] = v; }
  }
  const session = params.get("session");
  if (session) filters.session_id = { in: [session] };
  const tab = params.get("tab");
  return { tab: isTab(tab) ? tab : kept.tab, source: params.get("source"), other: kept.other, q: params.get("q") ?? "", bodies: params.get("bodies") === "1", filters };
}

function linkOfView(v: View) {
  const p: Record<string, string> = { tab: v.tab };
  if (v.source) p.source = v.source;
  if (v.q) p.q = v.q;
  if (v.q && v.bodies) p.bodies = "1";
  for (const [k, f] of Object.entries(v.filters)) p[`f.${k}`] = typeof f === "string" ? f : JSON.stringify(f);
  return p;
}

const pageUrl = (v: View, sort: Sort, page: number, after = 0) => `/api/explorer${qs({
  tab: v.tab, source: v.source, other: v.tab === "calls" && v.other ? true : null, q: v.q, bodies: v.q && v.bodies ? true : null,
  filters: Object.keys(v.filters).length ? JSON.stringify(v.filters) : null, sort: sort.field, dir: sort.desc ? "desc" : "asc",
  page, size: PAGE_SIZE, after: after || null,
})}`;

export function ExplorerPage() {
  const [params, setParams] = useSearchParams();
  const [kept, setKept] = useKept<Kept>("ui.explorer", { tab: "calls", other: false, live: true, cols: {}, widths: {} });
  const [view, setView] = useState<View>(() => viewOfLink(params, kept));
  const [sort, setSort] = useState<Sort>({ field: "seq", desc: true });
  const [bad, setBad] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<number | null>(null);
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  const queries = useQueryClient();

  useEffect(() => { setParams(linkOfView(view), { replace: true }); }, [view, setParams]);

  const labels = useQuery({ queryKey: ["labels"], queryFn: () => get<LabelRule[]>("/api/labels"), staleTime: 60_000 });
  const labelOf = useMemo(() => new Map((labels.data ?? []).map((l) => [l.id, l.label])), [labels.data]);

  const key = useMemo(() => ["explorer", view, sort] as const, [view, sort]);
  const result = useInfiniteQuery({
    queryKey: key,
    queryFn: ({ pageParam }) => get<Page>(pageUrl(view, sort, pageParam)),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page < last.last_page ? last.page + 1 : undefined),
    placeholderData: keepPreviousData,
  });
  const { data, error, isFetching, hasNextPage, isFetchingNextPage, fetchNextPage } = result;

  // A filter the server refused: set aside and marked on its column; the view goes on without it.
  useEffect(() => {
    if (!(error instanceof ApiError) || !error.field || !(error.field in view.filters)) return;
    const field = error.field;
    setBad((b) => ({ ...b, [field]: error.message }));
    setView((v) => { const filters = { ...v.filters }; delete filters[field]; return { ...v, filters }; });
  }, [error, view.filters]);

  const rows = useMemo(() => {
    const seen = new Set<number>();
    return (data?.pages ?? []).flatMap((p) => p.rows).filter((r) => (seen.has(r.seq) ? false : (seen.add(r.seq), true)));
  }, [data]);
  const head = data?.pages[0];

  // The live feed: newest first, the rows stored since the newest one shown come in on top every 3 s.
  useEffect(() => {
    if (!kept.live || sort.field !== "seq" || !sort.desc) return;
    const timer = setInterval(async () => {
      const current = queries.getQueryData<InfiniteData<Page>>(key);
      if (document.hidden || !current || queries.isFetching({ queryKey: key })) return;
      const newest = current.pages[0]?.rows.reduce((m, r) => Math.max(m, r.seq), 0) ?? 0;
      try {
        const d = await get<Page>(pageUrl(view, sort, 1, newest));
        queries.setQueryData<InfiniteData<Page>>(key, (old) => old && {
          ...old,
          pages: old.pages.map((p, i) => (i ? p : { ...p, rows: [...d.rows, ...p.rows], counters: d.counters, tabs: d.tabs, sources: d.sources })),
        });
        if (d.rows.length) {
          const seqs = new Set(d.rows.map((r) => r.seq));
          setFresh(seqs);
          setTimeout(() => setFresh((f) => (f === seqs ? new Set() : f)), 1600);
        }
      } catch { /* next time */ }
    }, 3000);
    return () => clearInterval(timer);
  }, [kept.live, sort, view, key, queries]);

  // ---------- the columns: shown per tab, their widths kept per tab ----------
  const shown = kept.cols[view.tab] ?? DEFAULTS[view.tab];
  const columnVisibility = useMemo(() => Object.fromEntries(Object.keys(COLUMNS).map((id) => [id, shown.includes(id)])), [shown]);
  const columnSizing = kept.widths[view.tab] ?? {};
  const table = useTable({
    features, columns: columnDefs, data: rows,
    state: { columnVisibility, columnSizing },
    onColumnSizingChange: (u) => setKept((k) => {
      const prev = k.widths[view.tab] ?? {};
      return { ...k, widths: { ...k.widths, [view.tab]: typeof u === "function" ? u(prev) : u } };
    }),
    columnResizeMode: "onChange",
  });
  const headers = table.getHeaderGroups()[0]?.headers ?? [];
  const widths = Object.fromEntries(headers.map((h) => [`--col-${h.id}`, `${h.getSize()}px`]));
  const setShown = (ids: string[]) => setKept((k) => ({ ...k, cols: { ...k.cols, [view.tab]: ids } }));

  // ---------- the rows: virtual, more asked near the end ----------
  const scroller = useRef<HTMLDivElement>(null);
  const virtual = useVirtualizer({ count: rows.length, getScrollElement: () => scroller.current, estimateSize: () => ROW_HEIGHT, overscan: 16 });
  const items = virtual.getVirtualItems();
  const lastShown = items[items.length - 1]?.index ?? 0;
  useEffect(() => {
    if (hasNextPage && !isFetchingNextPage && lastShown >= rows.length - 30) fetchNextPage();
  }, [lastShown, rows.length, hasNextPage, isFetchingNextPage, fetchNextPage]);

  const change = (next: Partial<View>) => { setSelected(null); setView((v) => ({ ...v, ...next })); };
  const pickTab = (tab: Tab) => { setKept((k) => ({ ...k, tab })); setBad({}); setSort({ field: "seq", desc: true }); change({ tab, source: null, filters: {} }); };
  const setFilter = (field: string, f: Filter | undefined) => {
    setBad((b) => { const { [field]: _, ...rest } = b; return rest; });
    setView((v) => { const filters = { ...v.filters }; if (f === undefined) delete filters[field]; else filters[field] = f; return { ...v, filters }; });
    setSelected(null);
  };

  const selectedRow = selected == null ? null : rows.find((r) => r.seq === selected) ?? null;
  const open = useCallback((index: number) => {
    const r = rows[index];
    if (!r) return;
    setSelected(r.seq);
    virtual.scrollToIndex(index, { align: "auto" });
  }, [rows, virtual]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (!["ArrowDown", "ArrowUp", "Enter"].includes(e.key) || t?.closest?.("input, select, textarea, [role=dialog], [role=menu], [role=listbox]")) return;
      const at = rows.findIndex((r) => r.seq === selected);
      if (e.key === "Enter") { if (at >= 0 && !t?.closest?.("a, button")) open(at); return; }
      e.preventDefault();
      open(Math.max(0, Math.min(rows.length - 1, at + (e.key === "ArrowDown" ? 1 : -1))));
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [rows, selected, open]);

  // ---------- toolbar ----------
  const [typed, setTyped] = useState(view.q);
  useEffect(() => {
    const t = setTimeout(() => { if (typed.trim() !== view.q) change({ q: typed.trim() }); }, view.bodies ? 600 : 350);
    return () => clearTimeout(t);
  }, [typed]);
  const sources = head?.sources ?? [];
  const toolbar = (
    <>
      <Segmented label="Rows" value={view.tab} onChange={pickTab}
        options={TABS.map((t) => ({ ...t, count: head?.tabs[t.id] ?? null }))} />
      {(sources.length > 1 || view.source) && (
        <Select aria-label="Source" title="Keep the rows of one source" value={view.source ?? ""} onChange={(e) => change({ source: e.target.value || null })}>
          <option value="">every source</option>
          {sources.map((s) => <option key={s.id} value={s.id}>{s.name} · {int(s.rows)}</option>)}
        </Select>
      )}
      <Search placeholder="Find" value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Find in the rows"
        title={view.bodies ? "Keep the rows whose fields or raw content contain this text" : "Keep the rows whose fields contain this text"} />
      <button type="button" aria-pressed={view.bodies} onClick={() => change({ bodies: !view.bodies })}
        title="Find also in the raw content: start lines, headers, bodies, log entries"
        className="cursor-pointer rounded-full border border-line px-2 font-mono text-meta leading-5 text-fog aria-pressed:border-lucid aria-pressed:text-paper">
        bodies
      </button>
      <span className="flex-1" />
      <Button aria-pressed={kept.live} title="Live: the new rows come in on top (newest first only)" onClick={() => setKept((k) => ({ ...k, live: !k.live }))}>
        {kept.live ? "◉ live" : "○ live"}
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild><Button title="The columns of this tab"><Columns3 size={14} />Columns</Button></DropdownMenuTrigger>
        <DropdownMenuContent>
          {Object.entries(COLUMNS).map(([id, c]) => (
            <DropdownMenuCheckboxItem key={id} checked={shown.includes(id)} title={c.tip} onSelect={(e) => e.preventDefault()}
              onCheckedChange={(on) => setShown(Object.keys(COLUMNS).filter((x) => (x === id ? on : shown.includes(x))))}>
              {c.title}
            </DropdownMenuCheckboxItem>
          ))}
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => { setShown([...DEFAULTS[view.tab]]); setKept((k) => ({ ...k, widths: { ...k.widths, [view.tab]: {} } })); }}>
            Default columns and widths
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </>
  );

  const counters = head?.counters;
  return (
    <Shell page="explorer" toolbar={toolbar}
      inspector={selectedRow && {
        title: <span><span className="text-fog">#{int(selectedRow.seq)} </span>{what(selectedRow, labelOf) || KIND_WORD[selectedRow.kind]}</span>,
        body: <RowDetail row={selectedRow} labels={labelOf} mark={view.bodies && view.q ? view.q : undefined} />,
      }}
      onCloseInspector={() => setSelected(null)}>
      <div className="flex h-full flex-col">
        <Figures counters={counters} error={error && !(error instanceof ApiError && error.field) ? (error as Error).message : null}
          tab={view.tab} other={view.other} others={head?.tabs.other}
          onOther={() => { setKept((k) => ({ ...k, other: !view.other })); change({ other: !view.other }); }}>
          {Object.entries(view.filters).map(([field, f]) => {
            const col = Object.values(COLUMNS).find((c) => c.field === field);
            return <FilterChip key={field} name={col?.title ?? field} text={filterText(col, f)} onClear={() => setFilter(field, undefined)} />;
          })}
          {Object.entries(bad).map(([field, message]) => (
            <FilterChip key={`bad:${field}`} bad name={Object.values(COLUMNS).find((c) => c.field === field)?.title ?? field} text={message} onClear={() => setFilter(field, undefined)} />
          ))}
        </Figures>
        <div ref={scroller} role="grid" aria-busy={isFetching || undefined} className="min-h-0 flex-1 overflow-auto font-mono text-dense" style={widths as CSSProperties}>
          <div style={{ width: Math.max(table.getTotalSize() + 32, 0), minWidth: "100%" }}>
            <div role="row" className="sticky top-0 z-10 flex h-8 items-center gap-0 border-b border-line bg-ink px-4 font-sans text-meta text-fog">
              {headers.map((h) => {
                const c = COLUMNS[h.id];
                const sorted = c.field && c.field === sort.field;
                return (
                  <div key={h.id} role="columnheader" aria-sort={sorted ? (sort.desc ? "descending" : "ascending") : undefined}
                    className={cn("relative flex h-full min-w-0 flex-none items-center gap-1 pr-2", c.number && "justify-end")}
                    style={{ width: `var(--col-${h.id})`, flexGrow: c.grow ? 1 : 0 }}>
                    {c.field
                      ? <ColumnHeader col={c} view={view} filter={view.filters[c.field]} error={bad[c.field]} sorted={!!sorted} desc={sort.desc}
                        onSort={(desc) => setSort({ field: c.field!, desc })} onApply={(f) => setFilter(c.field!, f)} />
                      : <span className="truncate" title={c.tip}>{c.title}</span>}
                    <span role="separator" aria-orientation="vertical" title="Drag: the width of the column (double-click: its default)"
                      onMouseDown={h.getResizeHandler()} onTouchStart={h.getResizeHandler()} onDoubleClick={() => h.column.resetSize()}
                      className={cn("absolute top-1 right-0 bottom-1 w-1.5 cursor-col-resize rounded-sm hover:bg-lucid/60", h.column.getIsResizing() && "bg-lucid")} />
                  </div>
                );
              })}
            </div>
            <div style={{ height: virtual.getTotalSize(), position: "relative" }}>
              {items.map((it) => {
                const r = rows[it.index];
                return (
                  <div key={r.seq} role="row" aria-selected={r.seq === selected} data-seq={r.seq} onClick={(e) => { if (!(e.target as HTMLElement).closest("a, button")) open(it.index); }}
                    className={cn("absolute left-0 flex w-full cursor-pointer items-center border-b border-line px-4 hover:bg-slate aria-selected:bg-ridge aria-selected:shadow-[inset_2px_0_var(--color-lucid)]", fresh.has(r.seq) && "fresh")}
                    style={{ height: ROW_HEIGHT, transform: `translateY(${it.start}px)` }}>
                    {headers.map((h) => {
                      const c = COLUMNS[h.id];
                      const text = c.text?.(r, labelOf);
                      return (
                        <span key={h.id} role="gridcell" className={cn("min-w-0 flex-none truncate pr-2", c.number && "text-right")}
                          style={{ width: `var(--col-${h.id})`, flexGrow: c.grow ? 1 : 0 }}
                          title={c.full ? c.full(r) : text || undefined}>
                          {c.node ? c.node(r) : text}
                        </span>
                      );
                    })}
                  </div>
                );
              })}
            </div>
            <div className="px-4 py-3 font-sans text-dense text-fog">
              {!rows.length ? (isFetching ? "…" : error ? "" : "Nothing matches") : hasNextPage ? "…" : `${int(rows.length)} rows`}
            </div>
          </div>
        </div>
      </div>
    </Shell>
  );
}

function FilterChip({ name, text, bad, onClear }: { name: string; text: string; bad?: boolean; onClear: () => void }) {
  return (
    <span className={cn("inline-flex items-center gap-1 rounded-full border px-2 font-mono text-meta leading-5", bad ? "border-off text-off" : "border-lucid/60 text-paper")}>
      <b className="font-sans font-semibold text-fog">{name}</b>{text}
      <button type="button" aria-label={`Clear the filter on ${name}`} title="Clear this filter" onClick={onClear} className="cursor-pointer text-fog hover:text-paper"><X size={12} /></button>
    </span>
  );
}

/** the glossary's figures for the rows the filters keep, those of the tab (analysis/explorer.counters) */
function Figures({ counters: f, error, tab, other, others, onOther, children }: {
  counters?: Counters; error: string | null; tab: Tab; other: boolean; others?: number; onOther: () => void; children: ReactNode;
}) {
  const fig = (value: string, label: string, tip: string, off = false) => (
    <span title={tip} className={off ? "[&>b]:text-off" : undefined}><b className="mr-1 font-mono text-body font-semibold text-paper">{value}</b>{label}</span>
  );
  return (
    <div className="flex flex-none flex-wrap items-baseline gap-x-4 gap-y-1 border-b border-line px-4 py-2 text-dense text-fog">
      {error && <span className="text-off">{error}</span>}
      {f && fig(int(f.rows), "rows", "Rows the view keeps")}
      {f?.calls != null && (
        <>
          {fig(int(f.calls), "calls", "Calls to a model (inference)")}
          {fig(f.cache_share == null ? NONE : pct(f.cache_share, 1), "cache", `Share of the context read from the cache: ${int(f.context)} tokens of context`)}
          {fig(f.latency_p50 == null ? NONE : ms(f.latency_p50), "p50", `Latency of the calls, median; p95 ${f.latency_p95 == null ? NONE : ms(f.latency_p95)}`)}
          {fig(usd(f.cost), "API price", f.unpriced ? `${int(f.unpriced)} calls without a price` : "Every call priced")}
          {fig(tokens(f.tokens_out), "out", "Output tokens")}
          {fig(int(f.errors), "errors", "Calls answered with a status of 400 or more", !!f.errors)}
        </>
      )}
      {f?.events != null && <>{fig(int(f.events), "events", "Lines of the harnesses' logs")}{fig(int(f.chars), "chars", "Characters the events add to the context")}</>}
      {f?.server_requests != null && tab !== "calls" && fig(int(f.server_requests), "server", "A local server's other routes")}
      {f && fig(int(f.sessions), "sessions", "Sessions with a call or an event of the conversation among these rows")}
      {tab === "calls" && (
        <button type="button" aria-pressed={other} onClick={onOther}
          title="The requests that carried no messages (telemetry, heartbeats, sign-in): left out of the calls"
          className="cursor-pointer rounded-full border border-line px-2 font-mono text-meta leading-5 aria-pressed:border-lucid aria-pressed:text-paper">
          {other ? "− other requests" : `+ ${int(others)} other requests`}
        </button>
      )}
      {children}
    </div>
  );
}
