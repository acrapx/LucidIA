// Stack (IA/PLAN_REFONTE.md, page 1): what is installed on this machine, and whether LucidIA reads it. Elements are
// sorted by what they are (the categories of the rail), grouped by what they belong to, each group foldable; one
// state filter; a menu per column to filter it, a click on its title to sort; the detail, the declaring file and the
// files of an element in the inspector. A link from another page (?kind=skill&name=X, ?kind=hook&section=PreToolUse,
// ?kind=instructions&path=…) opens the tab of that kind with the element selected.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router";
import { ColumnMenu, optionsOf, passes, type ColumnFilter } from "@/components/ColumnMenu";
import { Loading } from "@/components/Loading";
import { Button } from "@/components/ui/button";
import { Search } from "@/components/ui/input";
import { Bar, Dot, Logo, Segmented } from "@/components/ui/marks";
import { get, send } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ago, int, shortPath } from "@/lib/format";
import { useKept } from "@/lib/kept";
import { Empty, Shell } from "@/shell/Shell";
import {
  CATEGORIES, EXTENSIONS, NAME_COL, PERIODS, STATES, STATE_ORDER, SUB_ORDER, groupNames, harnessOf, itemsOf, keyOf, kindMany,
  kindText, lastText, lastTitle, periodOf, rulesOf, statusText, type Col, type Item, type Stack,
} from "./model";
import { StackDetail } from "./StackDetail";

type Sort = { col: string; dir: 1 | -1 };
type Kept = { by: "harness" | "type"; opened: string[]; closed?: string[]; sorts: Record<string, Sort | undefined>; filters: Record<string, Record<string, ColumnFilter>> };
const HARNESS_COL: Col = { title: "Harness", cell: "harness", value: () => "", filter: "choice", width: "minmax(110px,1.4fr)" };

export function StackPage() {
  const q = useQuery({ queryKey: ["stack"], queryFn: () => get<Stack>("/api/stack") });
  return <Loading q={q} rows={8}>{(data) => <StackView data={data} />}</Loading>;
}

function StackView({ data }: { data: Stack }) {
  const queries = useQueryClient();
  const location = useLocation();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const items = useMemo(() => itemsOf(data), [data]);
  const names = useMemo(() => groupNames(data), [data]);
  const nameOf = useCallback((id: string) => names[id] || id, [names]);
  const [kept, setKept] = useKept<Kept>("ui.stack", { by: "harness", opened: [], sorts: {}, filters: {} });
  const fromHash = decodeURIComponent(location.hash.slice(1));
  const [catId, setCatId] = useState(CATEGORIES.some((c) => c.id === fromHash) ? fromHash : "harnesses");
  const [type, setType] = useState("all");
  const [state, setState] = useState("all");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const cat = CATEGORIES.find((c) => c.id === catId)!;

  const scan = useMutation({
    mutationFn: () => send<Stack>("POST", "/api/stack/scan", undefined, "scan"),
    onSuccess: (d) => queries.setQueryData(["stack"], d),
  });

  const goCategory = (id: string, t = "all") => { setCatId(id); setType(t); setSelected(null); navigate({ hash: id, search: "" }, { replace: true }); };

  // a link from another page: the tab of that kind, only that kind, the element opened and selected
  const followed = useRef(false);
  useEffect(() => {
    if (followed.current) return;
    followed.current = true;
    const kind = params.get("kind");
    if (!kind) return;
    const name = params.get("name"), section = params.get("section"), path = params.get("path");
    const c = CATEGORIES.find((x) => !x.safeguards && items.some((i) => i.kind === kind && x.pick(i, data)));
    if (!c) return;
    setCatId(c.id);
    setType(c.types ? kind : "all");
    const same = (i: Item) => i.kind === kind && c.pick(i, data);
    const item = items.find((i) => same(i) && name && i.name === name && (!section || i.section === section))
      ?? items.find((i) => same(i) && name && i.name === name)
      ?? (path ? items.find((i) => same(i) && (i.paths ?? []).some((p) => path.endsWith(String(p).split("  ")[0].replace(/^~/, "")))) : undefined);
    if (!item && (section || name)) setQuery((name || section)!.toLowerCase());
    if (item) {
      const key = `${c.id}:${nameOf(c.group(item))}`;
      setKept((k) => ({ ...k, opened: [...new Set([...k.opened, key])], closed: (k.closed ?? []).filter((x) => x !== key) }));
      setSelected(keyOf(item));
      requestAnimationFrame(() => document.querySelector(`[data-key="${CSS.escape(keyOf(item))}"]`)?.scrollIntoView({ block: "center" }));
    }
  }, [params, items, data, nameOf, setKept]);

  const cols = cat.types && kept.by === "type" ? [HARNESS_COL, ...cat.cols.slice(1)] : cat.cols;
  const valueOf = useCallback((col: Col, i: Item) => (col === HARNESS_COL ? nameOf(harnessOf(i)) : col.filter === "when" ? periodOf(i) : String(col.value(i))), [nameOf]);
  const filters = kept.filters[cat.id] ?? {};
  const setFilter = (title: string, f: ColumnFilter | undefined) => setKept((k) => {
    const mine = { ...(k.filters[cat.id] ?? {}) };
    if (f) mine[title] = f; else delete mine[title];
    return { ...k, filters: { ...k.filters, [cat.id]: mine } };
  });
  const matches = (i: Item) => !query || [i.name, i.version, i.kind, i.section, i.summary, i.scope, ...(i.paths ?? [])].some((v) => String(v ?? "").toLowerCase().includes(query));
  const inCat = items.filter((i) => cat.pick(i, data)).filter(matches);
  const pool = inCat.filter((i) => type === "all" || i.kind === type);  // the choices of the column menus
  const kept_ = pool.filter((i) => [NAME_COL, ...cols].every((c) => passes(filters[c.title], valueOf(c, i))));
  const shown = kept_.filter((i) => state === "all" || i.state === state);
  const filtered = Object.keys(filters).length > 0;

  // ---------- the list: groups, kinds inside them, rows ----------
  const sort = kept.sorts[cat.id];
  const sortCol = sort && [NAME_COL, ...cols].find((c) => c.title === sort.col);
  const byColumn = (a: Item, b: Item) => {
    const x = sortCol!.value(a), y = sortCol!.value(b);
    const empty = (v: unknown) => v === "" || v == null || v === -1;
    if (empty(x) !== empty(y)) return empty(x) ? 1 : -1;  // what has no value goes last, either way
    return sort!.dir * (typeof x === "number" ? x - (y as number) : String(x).localeCompare(String(y), "fr", { numeric: true, sensitivity: "base" }));
  };
  const groupOf = cat.types && kept.by === "type" ? (i: Item) => kindMany(i.kind) : (i: Item) => nameOf(cat.group(i));
  const groups = new Map<string, Item[]>();
  for (const i of shown) { const g = groupOf(i); if (!groups.has(g)) groups.set(g, []); groups.get(g)!.push(i); }
  const single = groups.size === 1;
  // a lone group starts unfolded but folds like the others: its own list, `closed`, keeps it folded
  const isOpen = (title: string) => !!query || filtered
    || (single ? !(kept.closed ?? []).includes(`${cat.id}:${title}`) : kept.opened.includes(`${cat.id}:${title}`));
  const toggle = (title: string) => setKept((k) => {
    const key = `${cat.id}:${title}`;
    const flip = (list: string[]) => (list.includes(key) ? list.filter((x) => x !== key) : [...list, key]);
    return single ? { ...k, closed: flip(k.closed ?? []) } : { ...k, opened: flip(k.opened) };
  });
  const ordered: Item[] = [];  // the rows in the order drawn: ↑ ↓ follow it
  const sortedOf = (list: Item[]) => {
    const bySub = cat.sub && new Set(list.map((i) => i.kind)).size > 1;
    return [[...list].sort((a, b) => (bySub ? SUB_ORDER.indexOf(a.kind) - SUB_ORDER.indexOf(b.kind) : 0)
      || (sortCol ? byColumn(a, b) : 0) || (STATE_ORDER[a.state ?? ""] ?? 9) - (STATE_ORDER[b.state ?? ""] ?? 9) || a.name.localeCompare(b.name)), bySub] as const;
  };

  const template = `16px ${NAME_COL.width} ${cols.map((c) => c.width).join(" ")}`;
  const selectedItem = selected ? items.find((i) => keyOf(i) === selected) ?? null : null;
  const row = (i: Item, colsHere = cols, tpl = template) => {
    ordered.push(i);
    return <StackRow key={keyOf(i)} i={i} cols={colsHere} template={tpl} selected={selected === keyOf(i)} onOpen={() => setSelected(keyOf(i))}
      nameOf={nameOf} data={data} items={items} />;
  };

  const groupHead = (title: string, list: Item[], logoId: string | null, open: boolean) => {
    const problems = list.filter((i) => i.state === "problem").length;
    return (
      <button type="button" aria-expanded={open} title={open ? "Click: fold this group" : "Click: unfold this group"} onClick={() => toggle(title)}
        className="sticky top-0 z-[3] flex h-10 w-full cursor-pointer items-center gap-3 border-b border-line bg-slate px-4 text-left text-lead font-semibold hover:bg-ridge">
        <span aria-hidden className="w-3 text-dense text-fog">{open ? "▾" : "▸"}</span>
        <Logo id={logoId} className="h-[18px] w-[18px]" />
        <span>{title}</span>
        {!cat.safeguards && <span className="text-dense font-normal text-fog">{int(list.length)}</span>}
        {problems > 0 && <span className="text-dense font-normal text-check">{problems} to check</span>}
      </button>
    );
  };

  let body: ReactNode;
  if (!shown.length) {
    body = <Empty>{query || filtered ? "Nothing matches" : "Nothing here"}</Empty>;
  } else if (cat.safeguards) {
    body = [...groups].map(([title, list]) => {
      const open = isOpen(title);
      return (
        <section key={title} className={open ? "mb-3" : undefined}>
          {groupHead(title, list, harnessOf(list[0]), open)}
          {open && <Safeguards items={list} cols={cat.cols} row={row} home={data.home} onOpen={(i) => setSelected(keyOf(i))} />}
        </section>
      );
    });
  } else {
    body = [...groups].map(([title, list]) => {
      const open = isOpen(title);
      const [sorted, bySub] = open ? sortedOf(list) : [[], false];
      return (
        <section key={title} className={open ? "mb-3" : undefined}>
          {groupHead(title, list, cat.group(list[0]), open)}
          {open && !bySub && <div className="[&>[role=row]]:pl-9">{sorted.map((i) => row(i))}</div>}
          {open && bySub && [...new Set(sorted.map((i) => i.kind))].map((kind) => {
            const mine = sorted.filter((i) => i.kind === kind);
            return (
              <div key={kind} className="[&>[role=row]]:pl-[52px]">
                <div className="sticky top-10 z-[2] flex items-baseline gap-2 border-b border-line bg-ink py-1 pr-4 pl-9 text-dense font-semibold text-fog">
                  {kindMany(kind)}<span className="font-normal">{int(mine.length)}</span>
                </div>
                {mine.map((i) => row(i))}
              </div>
            );
          })}
        </section>
      );
    });
  }

  // ---------- keyboard: ↑ ↓ move and open, Enter opens ----------
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t?.closest?.("input, select, textarea, [role=dialog], [role=menu]") || !ordered.length || !["ArrowDown", "ArrowUp"].includes(e.key)) return;
      e.preventDefault();
      const at = ordered.findIndex((i) => keyOf(i) === selected);
      const next = ordered[Math.max(0, Math.min(ordered.length - 1, at + (e.key === "ArrowDown" ? 1 : -1)))];
      setSelected(keyOf(next));
      document.querySelector(`[data-key="${CSS.escape(keyOf(next))}"]`)?.scrollIntoView({ block: "nearest" });
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  });

  // ---------- rail and toolbar ----------
  const rail = (
    <nav aria-label="Categories" className="py-3">
      {CATEGORIES.map((c) => {
        const mine = items.filter((i) => c.pick(i, data));
        if (!mine.length) return null;
        const open = c.id === cat.id;
        const kinds = open && c.types ? [...new Set(mine.map((i) => i.kind))].sort((a, b) => EXTENSIONS.indexOf(a) - EXTENSIONS.indexOf(b)) : [];
        return (
          <div key={c.id}>
            <RailEntry label={c.name} items={mine} current={open && type === "all"} onClick={() => goCategory(c.id)} />
            {kinds.map((k) => <RailEntry key={k} sub label={kindMany(k)} items={mine.filter((i) => i.kind === k)} current={type === k}
              onClick={() => { setType(k); setSelected(null); }} />)}
          </div>
        );
      })}
    </nav>
  );
  const count = (s: string) => (s === "all" ? kept_.length : kept_.filter((i) => i.state === s).length);
  const toolbar = (
    <>
      <Segmented label="State" value={state} onChange={setState}
        options={STATES.filter(([s]) => s === "all" || s === state || count(s)).map(([s, label]) => ({ id: s, count: count(s), title: `Show: ${label}`,
          label: <>{s !== "all" && <Dot state={s} />}{label}</> }))} />
      {cat.types && type === "all" && (
        <Segmented label="Group by" value={kept.by} onChange={(by) => setKept((k) => ({ ...k, by }))}
          options={[{ id: "harness", label: "By harness" }, { id: "type", label: "By type" }]} />
      )}
      <Search placeholder="Find" aria-label="Find an element" value={query} onChange={(e) => setQuery(e.target.value.trim().toLowerCase())}
        title="Keep the elements whose name, version, kind or path contains this text" />
      <span className="flex-1" />
      <span className="text-fog">{data.scan?.at ? `Scanned ${ago(data.scan.at)}` : "Never scanned"}</span>
      <Button disabled={scan.isPending} onClick={() => scan.mutate()} title="Read this machine again: harnesses, extensions, models, settings (a few seconds)">
        {scan.isPending ? "Scanning" : "Scan"}
      </Button>
      {scan.error && <span className="text-dense text-off">{(scan.error as Error).message}</span>}
    </>
  );

  const head = shown.length > 0 || filtered || pool.length > 0;
  return (
    <Shell page="stack" toolbar={toolbar} rail={rail} onCloseInspector={() => setSelected(null)}
      inspector={selectedItem && { title: selectedItem.name, body: <StackDetail item={selectedItem} data={data} items={items} nameOf={nameOf} /> }}>
      {head && !cat.safeguards && (
        <HeadRow cols={cols} template={template} sort={sort} filters={filters} pool={pool} valueOf={valueOf}
          onSort={(s) => setKept((k) => ({ ...k, sorts: { ...k.sorts, [cat.id]: s } }))} onFilter={setFilter}
          onClear={filtered ? () => setKept((k) => ({ ...k, filters: { ...k.filters, [cat.id]: {} } })) : undefined} />
      )}
      {body}
    </Shell>
  );
}

function RailEntry({ label, items, current, onClick, sub }: { label: string; items: Item[]; current: boolean; onClick: () => void; sub?: boolean }) {
  const problems = items.filter((i) => i.state === "problem").length;
  return (
    <button type="button" title={`Show the ${label.toLowerCase()} (${items.length})`} aria-current={current || undefined} onClick={onClick}
      className={cn("grid w-full cursor-pointer grid-cols-[1fr_auto_auto] items-center gap-2 border-l-2 border-transparent px-4 py-2 text-left text-fog hover:bg-slate hover:text-paper aria-[current]:border-lucid aria-[current]:bg-slate aria-[current]:text-paper",
        sub && "py-1 pl-7 text-dense")}>
      <span>{label}</span>{problems ? <Dot state="problem" title={`${problems} to check`} /> : <span />}<span className="text-meta">{int(items.length)}</span>
    </button>
  );
}

/** the titles of the columns: a click sorts on one (ascending, descending, then back to the usual order); each with
 * its menu where filtering it helps */
function HeadRow({ cols, template, sort, filters, pool, valueOf, onSort, onFilter, onClear }: {
  cols: Col[]; template: string; sort?: Sort; filters: Record<string, ColumnFilter>; pool: Item[];
  valueOf: (c: Col, i: Item) => string; onSort: (s: Sort | undefined) => void; onFilter: (title: string, f: ColumnFilter | undefined) => void; onClear?: () => void;
}) {
  const cell = (c: Col) => {
    const on = sort?.col === c.title;
    const next = !on ? "ascending" : sort!.dir === 1 ? "descending" : "the usual order (problems first, then by name)";
    const label = c.filter === "when" ? (v: string) => PERIODS.find(([id]) => id === v)?.[1] ?? v : undefined;
    return (
      <span key={c.title} className="flex min-w-0 items-center gap-1">
        <button type="button" title={`Click: sort by ${c.title.toLowerCase()}, ${next}`} aria-sort={on ? (sort!.dir === 1 ? "ascending" : "descending") : "none"}
          onClick={() => onSort(!on ? { col: c.title, dir: 1 } : sort!.dir === 1 ? { col: c.title, dir: -1 } : undefined)}
          className={cn("flex cursor-pointer items-center gap-1 truncate hover:text-paper", on && "text-paper")}>
          {c.title}<span aria-hidden className="text-[10px] text-lucid">{on ? (sort!.dir === 1 ? "▲" : "▼") : ""}</span>
        </button>
        {c.filter && <ColumnMenu title={c.title} options={optionsOf(pool, (i) => valueOf(c, i), label)} filter={filters[c.title]}
          contains={c.filter === "text"} onApply={(f) => onFilter(c.title, f)} />}
      </span>
    );
  };
  return (
    <div className="grid min-h-8 items-center gap-3 border-b border-line px-4 text-meta text-fog" style={{ gridTemplateColumns: template }}>
      {onClear ? <button type="button" title="Clear every column filter" onClick={onClear} className="cursor-pointer text-fog hover:text-paper">✕</button> : <span />}
      {cell(NAME_COL)}{cols.map(cell)}
    </div>
  );
}

function StackRow({ i, cols, template, selected, onOpen, nameOf, data, items }: {
  i: Item; cols: Col[]; template: string; selected: boolean; onOpen: () => void; nameOf: (id: string) => string; data: Stack; items: Item[];
}) {
  const cell = (c: Col) => {
    const base = "truncate text-dense";
    switch (c.cell) {
      case "version": return <span key={c.title} className={cn(base, "font-mono text-fog")}>{i.version}</span>;
      case "kind": return <span key={c.title} className={cn(base, "text-fog")}>{kindText(i)}</span>;
      case "last": return <span key={c.title} className={cn(base, "text-fog")} title={lastTitle(i)}>{lastText(i)}</span>;
      case "status": return i.state === "problem"
        ? <span key={c.title} className={cn(base, "text-check")}>{statusText(i)}</span>
        : <span key={c.title} className={cn(base, "text-fog")} title={i.scope ?? ""}>{statusText(i)}</span>;
      case "summary": return <span key={c.title} className={base} title={i.summary ?? ""}>{i.summary}</span>;
      case "source": return <span key={c.title} className={cn(base, "font-mono text-fog")} title={(i.paths ?? [])[0]}>{shortPath((i.paths ?? [])[0], data.home)}</span>;
      case "scope": return <span key={c.title} className={cn(base, "text-fog")}>{i.scope}</span>;
      case "harness": return <span key={c.title} className={cn(base, "text-fog")}>{nameOf(harnessOf(i))}</span>;
      case "tokens": {
        const tokens = i.detail?.tokens;
        const total = Math.max(...items.filter((x) => x.kind === "context_part" && harnessOf(x) === harnessOf(i)).map((x) => x.detail?.tokens || 0), 1);
        return tokens == null ? <span key={c.title} />
          : <span key={c.title} className="grid grid-cols-[1fr_auto] items-center gap-2"><Bar value={tokens / total} /><span className="text-right text-dense">{int(tokens)} tok</span></span>;
      }
    }
  };
  const st = i.state || "active";
  return (
    <div role="row" tabIndex={0} data-key={keyOf(i)} aria-selected={selected} data-state={st} onClick={onOpen}
      onKeyDown={(e) => { if (e.key === "Enter") onOpen(); }}
      title={`${i.name}: click for its detail, where it is declared, its files and where it was used`}
      className={cn("grid min-h-9 cursor-pointer items-center gap-3 border-b border-line px-4 py-1 hover:bg-slate aria-selected:bg-ridge aria-selected:shadow-[inset_2px_0_var(--color-lucid)]",
        st === "problem" && "bg-check/[0.08] shadow-[inset_2px_0_var(--color-check)]")}
      style={{ gridTemplateColumns: template }}>
      <Dot state={st} />
      <span className={cn("truncate font-semibold", st === "disabled" && "line-through decoration-off")} title={i.name}>{i.name}</span>
      {cols.map(cell)}
    </div>
  );
}

// ---------- Safeguards: what can stop a harness, read at a glance ----------
// Per harness: its counts (deny, ask, allow, hooks that can block); its rules by strength, in columns by tool; the hooks
// that run where a tool call can be refused, by event.
const RULE = /^([A-Za-z][\w.-]*)\(([\s\S]*)\)$/;
const TOOL_ORDER = ["Bash", "Command", "Edit", "Write", "Read", "WebFetch", "WebSearch", "Agent", "Skill", "MCP", "Tool"];
const STRENGTHS: [string, string, string][] = [["deny", "Deny", "disabled"], ["ask", "Ask", "problem"], ["allow", "Allow", "active"]];
const strengthOf = (i: Item) => (/deny/i.test(i.name) ? "deny" : /ask/i.test(i.name) ? "ask" : /allow/i.test(i.name) ? "allow" : "other");
const TONE: Record<string, string> = { disabled: "border-l-off [&_b]:text-off", problem: "border-l-check [&_b]:text-check", active: "border-l-live [&_b]:text-live", guard: "border-l-lucid [&_b]:text-lucid" };
const TOP: Record<string, string> = { deny: "border-t-off", ask: "border-t-check", allow: "border-t-live", other: "border-t-line" };

function ruleParts(rule: string, commands: boolean): [string, string] {
  const m = RULE.exec(rule);
  if (m) return [m[1], m[2] || "*"];
  if (/^mcp__/.test(rule)) return ["MCP", rule];
  return commands ? ["Command", rule] : [rule, "*"];
}

function Safeguards({ items, cols, row, home, onOpen }: { items: Item[]; cols: Col[]; row: (i: Item, cols: Col[], tpl: string) => ReactNode; home?: string; onOpen: (i: Item) => void }) {
  const sets = items.filter((i) => i.kind === "permission_rules");
  const hooks = items.filter((i) => i.kind === "hook");
  const count = (s: string) => sets.filter((i) => strengthOf(i) === s).reduce((n, i) => n + rulesOf(i).length, 0);
  const template = `16px ${NAME_COL.width} ${cols.map((c) => (c.title === "Last used" ? "104px" : c.width)).join(" ")}`;
  return (
    <>
      <div className="grid grid-cols-4 gap-3 px-4 pt-4 pb-2 pl-9">
        {STRENGTHS.map(([s, label, st]) => (
          <div key={s} className={cn("flex flex-col gap-0.5 rounded-sm border-l-[3px] bg-slate px-4 py-3", TONE[st])}><b className="text-title font-semibold">{int(count(s))}</b>{label}</div>
        ))}
        <div className={cn("flex flex-col gap-0.5 rounded-sm border-l-[3px] bg-slate px-4 py-3", TONE.guard)}><b className="text-title font-semibold">{int(hooks.length)}</b>Hooks that can block</div>
      </div>
      {[...STRENGTHS, ["other", "Other rules", "inactive"] as [string, string, string]].map(([s, label, st]) => {
        const mine = sets.filter((i) => strengthOf(i) === s);
        const n = mine.reduce((k, i) => k + rulesOf(i).length, 0);
        if (!n) return null;
        const byTool = new Map<string, { arg: string; full: string }[]>();
        for (const i of mine) {
          const rules = rulesOf(i);
          const commands = !rules.some((r) => RULE.test(r));
          for (const r of rules) { const [tool, arg] = ruleParts(r, commands); if (!byTool.has(tool)) byTool.set(tool, []); byTool.get(tool)!.push({ arg, full: r }); }
        }
        const tools = [...byTool.keys()].sort((a, b) => (TOOL_ORDER.indexOf(a) + 1 || 99) - (TOOL_ORDER.indexOf(b) + 1 || 99) || a.localeCompare(b));
        return (
          <details key={s} open={s === "deny"} className="mt-2 mr-4 ml-9 rounded-sm border border-line">
            <summary className="flex cursor-pointer list-none items-center gap-3 px-3 py-2 hover:bg-slate">
              <Dot state={st} /><span className="font-semibold">{label}</span><span className="text-fog">{int(n)} rules</span>
              <span className="ml-auto flex gap-3 text-meta">{mine.map((i) => (
                <button key={keyOf(i)} type="button" title="Open its file" className="cursor-pointer font-mono text-lucid hover:underline"
                  onClick={(e) => { e.preventDefault(); onOpen(i); }}>{shortPath((i.paths ?? [])[0] || i.name, home)}</button>
              ))}</span>
            </summary>
            <div className="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3 border-t border-line p-3">
              {tools.map((tool) => (
                <div key={tool} className={cn("min-w-0 rounded-sm border-t-2 bg-slate", TOP[s])}>
                  <div className="flex justify-between border-b border-line px-3 py-2 font-semibold"><span>{tool}</span><span className="font-normal text-fog">{int(byTool.get(tool)!.length)}</span></div>
                  <ul className="max-h-64 overflow-auto px-3 py-2">{byTool.get(tool)!.map((r, k) => (
                    <li key={k} title={r.full} className="py-0.5 font-mono text-meta [overflow-wrap:anywhere]">{r.arg}</li>
                  ))}</ul>
                </div>
              ))}
            </div>
          </details>
        );
      })}
      {[...new Set(hooks.map((i) => i.section ?? ""))].map((event) => {
        const list = hooks.filter((i) => (i.section ?? "") === event)
          .sort((a, b) => (STATE_ORDER[a.state ?? ""] ?? 9) - (STATE_ORDER[b.state ?? ""] ?? 9) || a.name.localeCompare(b.name));
        return (
          <div key={event} className="[&>[role=row]]:pl-[52px]">
            <div className="sticky top-10 z-[2] flex items-baseline gap-2 border-b border-line bg-ink py-1 pr-4 pl-9 text-dense font-semibold text-fog">
              Hooks on {event}<span className="font-normal">{int(list.length)}</span>
              <span className="ml-2 rounded-full border border-lucid px-2 text-meta font-normal text-lucid">can block</span>
            </div>
            {list.map((i) => row(i, cols, template))}
          </div>
        );
      })}
    </>
  );
}
