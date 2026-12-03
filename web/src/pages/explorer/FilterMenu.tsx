// The menu of a column, opened by a click on its header: its sort, then its filter, shaped by what the column holds.
// A few values (a kind, a source, a model, the status) are listed, most rows first, to keep or to leave out. Values too
// scattered to list (a session, a path, an id; or any list longer than a page) ask for a text first: the rows
// containing it, or one of the values matching it. A number takes an operator and its bounds, the range of the view
// beside them. A date takes a period (the last hour...) or a from and a before. The values come from the server
// (/api/explorer/values), counted with every other filter of the view but this column's own. Nothing of the filters
// shows on a header until one is set: then a mark, and its chip above the table.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ChevronDown, ListFilter } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Input, Select } from "@/components/ui/input";
import { Segmented } from "@/components/ui/marks";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { get, qs } from "@/lib/api";
import { cn } from "@/lib/cn";
import { int, whenExact } from "@/lib/format";
import { valueText, type Column } from "./columns";
import type { Filter, Value, Values, View } from "./types";

const OPS = [["=", "="], ["!=", "≠"], [">", ">"], [">=", "≥"], ["<", "<"], ["<=", "≤"], ["..", "between"], ["null", "no value"], ["!null", "a value"]] as const;
type Op = (typeof OPS)[number][0];

/** the periods a date menu offers, counted back from the moment the rows are asked for */
const PERIODS = [["-15m", "15 min"], ["-1h", "1 h"], ["-24h", "24 h"], ["-7d", "7 days"], ["-30d", "30 days"]] as const;
const SINCE = /^-(\d+)([mhdw])$/;
const UNIT: Record<string, string> = { m: "min", h: "h", d: "days", w: "weeks" };

const short = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
};

/** "12 picked", ">1000", "contains x", "last 1 h": what a filter reads as on its chip */
export function filterText(col: Column | undefined, f: Filter): string {
  if (typeof f !== "string") {
    const [way, list] = "in" in f ? ["", f.in] : ["not ", f.out];
    const shown = list.length === 1 ? valueText(col?.field ?? "", list[0], null) : `${list.length} values`;
    return `${way}${shown}`;
  }
  if (f === "null") return "no value";
  if (f === "!null") return "a value";
  if (col?.date) {
    const m = f.match(SINCE);
    if (m) return `last ${m[1]} ${UNIT[m[2]]}`;
    const [a, b] = f.split("..");
    return a && b ? `${short(a)} → ${short(b)}` : a ? `from ${short(a)}` : `before ${short(b ?? "")}`;
  }
  if (col?.number) return f.replace("..", " … ");
  return f.startsWith("!") ? `not containing ${f.slice(1)}` : `containing ${f}`;
}

function parseNumber(f: Filter | undefined): { op: Op; a: string; b: string } {
  if (typeof f !== "string") return { op: ">", a: "", b: "" };
  if (f === "null" || f === "!null") return { op: f, a: "", b: "" };
  const range = f.match(/^(-?[\d.]+)\s*\.\.\s*(-?[\d.]+)$/);
  if (range) return { op: "..", a: range[1], b: range[2] };
  const m = f.match(/^(>=|<=|!=|>|<|=)?\s*(-?[\d.]+)$/);
  return m ? { op: (m[1] ?? "=") as Op, a: m[2], b: "" } : { op: ">", a: "", b: "" };
}

function useDebounced<T>(value: T, ms: number) {
  const [v, setV] = useState(value);
  useEffect(() => { const t = setTimeout(() => setV(value), ms); return () => clearTimeout(t); }, [value, ms]);
  return v;
}

/** the header of a column with a field: its title (its sort, the mark of its filter when one is set), a click opens its menu */
export function ColumnHeader({ col, view, filter, error, sorted, desc, onSort, onApply }: {
  col: Column;
  view: View;
  filter?: Filter;
  error?: string;
  sorted: boolean;
  desc: boolean;
  onSort: (desc: boolean) => void;
  onApply: (f: Filter | undefined) => void;
}) {
  const [open, setOpen] = useState(false);
  const field = col.field!;
  const set = filter !== undefined || !!error;
  const done = (f: Filter | undefined) => { onApply(f); setOpen(false); };
  const words = col.date ? ["oldest first", "newest first"] : col.number ? ["smallest first", "largest first"] : ["A → Z", "Z → A"];
  const state = error ? `${col.title}: ${error}` : filter !== undefined ? `${col.title}: ${filterText(col, filter)}` : null;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        title={`${col.tip ? `${col.tip}\n` : ""}${state ? `${state}\n` : ""}Click: sort, filter`}
        className={cn("group flex min-w-0 cursor-pointer items-center gap-0.5 hover:text-paper", (sorted || open) && "text-paper", sorted && "font-semibold")}
      >
        <span className="truncate">{col.title}</span>
        {sorted && (desc ? <ArrowDown size={11} className="flex-none" /> : <ArrowUp size={11} className="flex-none" />)}
        {set && <ListFilter size={12} aria-label="filtered" className={cn("flex-none", error ? "text-off" : "text-lucid")} />}
        <ChevronDown size={11} aria-hidden className={cn("flex-none opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100", open && "opacity-100")} />
      </PopoverTrigger>
      <PopoverContent className="w-72 font-sans" onOpenAutoFocus={(e) => e.preventDefault()}>
        <div role="group" aria-label="Sort" className="mb-2 flex items-center gap-1">
          {[false, true].map((d) => (
            <button key={String(d)} type="button" aria-pressed={sorted && desc === d} onClick={() => { onSort(d); setOpen(false); }}
              className="flex cursor-pointer items-center gap-1 rounded-sm border border-line px-2 py-0.5 text-fog hover:text-paper aria-pressed:border-lucid aria-pressed:text-paper">
              {d ? <ArrowDown size={11} /> : <ArrowUp size={11} />}{words[d ? 1 : 0]}
            </button>
          ))}
        </div>
        <div className="border-t border-line pt-2">
          {error && <p role="alert" className="mb-2 text-off">{error}</p>}
          {open && (col.date
            ? <DateFilter view={view} field={field} filter={filter} done={done} />
            : col.number && !col.listed
              ? <NumberFilter view={view} field={field} filter={filter} done={done} />
              : <ValuesFilter col={col} view={view} field={field} filter={filter} done={done} />)}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function useValues(view: View, field: string, search: string, enabled = true) {
  const others = useMemo(() => Object.fromEntries(Object.entries(view.filters).filter(([k]) => k !== field)), [view.filters, field]);
  return useQuery({
    queryKey: ["explorer-values", field, view.tab, view.source, view.other, view.q, view.bodies, others, search],
    queryFn: () => get<Values>(`/api/explorer/values${qs({
      field, tab: view.tab, source: view.source, other: view.other || null, q: view.q, bodies: view.bodies || null,
      filters: Object.keys(others).length ? JSON.stringify(others) : null, search,
    })}`),
    placeholderData: keepPreviousData,
    enabled,
  });
}

const key = (v: Value) => (v === null ? "\u0000null" : `${typeof v}:${v}`);

function ValuesFilter({ col, view, field, filter, done }: { col: Column; view: View; field: string; filter?: Filter; done: (f: Filter | undefined) => void }) {
  const start = filter && typeof filter !== "string" ? filter : null;
  const [way, setWay] = useState<"in" | "out">(start && "out" in start ? "out" : typeof filter === "string" && filter.startsWith("!") ? "out" : "in");
  const [picked, setPicked] = useState<Map<string, Value>>(() => new Map((start ? ("in" in start ? start.in : start.out) : []).map((v) => [key(v), v])));
  const [search, setSearch] = useState(typeof filter === "string" && !col.number ? filter.replace(/^!/, "") : "");
  const asked = useDebounced(search.trim(), 250);
  // scattered: an id, a path (the column says so), or a list longer than one page of values (the server says so)
  const [many, setMany] = useState(false);
  const { data, isFetching, isPlaceholderData, error } = useValues(view, field, asked, !col.typed || !!asked);
  useEffect(() => { if (data?.more && !asked && !isPlaceholderData) setMany(true); }, [data, asked, isPlaceholderData]);
  const typed = !!col.typed || many;
  const listing = !typed || !!search.trim() || picked.size > 0;
  const toggle = (v: Value) => setPicked((m) => { const next = new Map(m); if (next.has(key(v))) next.delete(key(v)); else next.set(key(v), v); return next; });
  const contains = !col.number && field !== "kind" && search.trim();
  return (
    <Command shouldFilter={false} loop>
      <CommandInput value={search} onValueChange={setSearch} autoFocus
        placeholder={typed ? `A text in the ${col.title}` : `Find a ${col.title}`} />
      <Segmented label="Keep or leave out" value={way} onChange={setWay} className="mb-1 self-start"
        options={[{ id: "in", label: "keep" }, { id: "out", label: "leave out" }]} />
      <CommandList>
        {contains && (
          <CommandItem value="\u0000contains" onSelect={() => done(`${way === "out" ? "!" : ""}${search.trim()}`)} className="text-lucid">
            {way === "out" ? "not containing" : "containing"} « {search.trim()} »
          </CommandItem>
        )}
        {error && <p className="px-2 py-1 text-off">{(error as Error).message}</p>}
        {!listing && <p className="px-2 py-1 text-meta text-fog">Too many values to list: type a text, Enter keeps the rows containing it, or pick a value that matches it.</p>}
        {listing && <CommandEmpty>{isFetching ? "…" : "No value"}</CommandEmpty>}
        {listing && data?.values.map((v) => (
          <CommandItem key={key(v.value)} value={key(v.value)} onSelect={() => toggle(v.value)}>
            <input type="checkbox" readOnly tabIndex={-1} checked={picked.has(key(v.value))} className="h-3.5 w-3.5" />
            <span className={cn("min-w-0 flex-1 truncate", field !== "kind" && "font-mono", v.value === null && "text-fog")}
              title={String(v.value ?? "no value")}>{valueText(field, v.value, v.label)}</span>
            <span className="text-meta text-fog">{int(v.rows)}</span>
          </CommandItem>
        ))}
        {listing && data?.more && <p className="px-2 py-1 text-meta text-fog">…</p>}
      </CommandList>
      <div className="mt-2 flex items-center gap-2 border-t border-line pt-2">
        <Button size="small" variant="ghost" onClick={() => done(undefined)}>Clear</Button>
        <span className="flex-1" />
        <Button size="small" variant="primary" disabled={!picked.size} onClick={() => done({ [way]: [...picked.values()] } as Filter)}>
          {way === "in" ? "Keep" : "Leave out"} {picked.size || ""}
        </Button>
      </div>
    </Command>
  );
}

function NumberFilter({ view, field, filter, done }: { view: View; field: string; filter?: Filter; done: (f: Filter | undefined) => void }) {
  const start = parseNumber(filter);
  const [op, setOp] = useState<Op>(start.op);
  const [a, setA] = useState(start.a);
  const [b, setB] = useState(start.b);
  const { data } = useValues(view, field, "");
  const needs = op === "null" || op === "!null" ? 0 : op === ".." ? 2 : 1;
  const ok = (needs < 1 || a.trim() !== "") && (needs < 2 || b.trim() !== "");
  const expr = op === "null" || op === "!null" ? op : op === ".." ? `${a.trim()}..${b.trim()}` : `${op === "=" ? "" : op}${a.trim()}`;
  return (
    <form className="flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); if (ok) done(expr); }}>
      <div className="flex items-center gap-2">
        <Select value={op} onChange={(e) => setOp(e.target.value as Op)} aria-label="Operator">
          {OPS.map(([id, text]) => <option key={id} value={id}>{text}</option>)}
        </Select>
        {needs >= 1 && <Input autoFocus inputMode="decimal" value={a} onChange={(e) => setA(e.target.value)} placeholder={data?.min != null ? String(data.min) : ""} aria-label="Value" />}
        {needs >= 2 && <Input inputMode="decimal" value={b} onChange={(e) => setB(e.target.value)} placeholder={data?.max != null ? String(data.max) : ""} aria-label="Up to" />}
      </div>
      {data?.min != null && <p className="text-meta text-fog">{data.min} … {data.max}</p>}
      <div className="flex items-center gap-2 border-t border-line pt-2">
        <Button size="small" variant="ghost" onClick={() => done(undefined)}>Clear</Button>
        <span className="flex-1" />
        <Button size="small" variant="primary" type="submit" disabled={!ok}>Apply</Button>
      </div>
    </form>
  );
}

/** an ISO instant as a datetime-local input holds it: this machine's time, to the minute */
function toLocal(iso: string | undefined) {
  const d = new Date(iso ?? "");
  if (!iso || Number.isNaN(d.getTime())) return "";
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}
/** what a datetime-local input holds (this machine's time) as an ISO instant */
const fromLocal = (local: string) => (local ? new Date(local).toISOString() : "");

function DateFilter({ view, field, filter, done }: { view: View; field: string; filter?: Filter; done: (f: Filter | undefined) => void }) {
  const text = typeof filter === "string" ? filter : "";
  const period = SINCE.test(text) ? text : null;
  const [a0, b0] = !period && text.includes("..") ? text.split("..") : ["", ""];
  const [from, setFrom] = useState(toLocal(a0));
  const [before, setBefore] = useState(toLocal(b0));
  const { data } = useValues(view, field, "");
  const ok = !!(from || before) && !(from && before && from >= before);
  const today = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d.toISOString(); };
  return (
    <form className="flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); if (ok) done(`${fromLocal(from)}..${fromLocal(before)}`); }}>
      <div role="group" aria-label="The last" className="flex flex-wrap items-center gap-1">
        <span className="mr-1 text-meta text-fog">last</span>
        {PERIODS.map(([id, label]) => (
          <button key={id} type="button" aria-pressed={period === id} onClick={() => done(id)}
            className="cursor-pointer rounded-sm border border-line px-1.5 py-0.5 text-fog hover:text-paper aria-pressed:border-lucid aria-pressed:text-paper">
            {label}
          </button>
        ))}
        <button type="button" onClick={() => done(`${today()}..`)} title="Since midnight, this machine's time"
          className="cursor-pointer rounded-sm border border-line px-1.5 py-0.5 text-fog hover:text-paper">
          today
        </button>
      </div>
      <label className="flex items-center gap-2">
        <span className="w-12 text-meta text-fog">from</span>
        <Input type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} aria-label="From" />
      </label>
      <label className="flex items-center gap-2" title="The rows started before this minute">
        <span className="w-12 text-meta text-fog">before</span>
        <Input type="datetime-local" value={before} onChange={(e) => setBefore(e.target.value)} aria-label="Before" invalid={!!(from && before && from >= before)} />
      </label>
      {data?.min != null && <p className="text-meta text-fog">{whenExact(String(data.min))} … {whenExact(String(data.max))}</p>}
      <div className="flex items-center gap-2 border-t border-line pt-2">
        <Button size="small" variant="ghost" onClick={() => done(undefined)}>Clear</Button>
        <span className="flex-1" />
        <Button size="small" variant="primary" type="submit" disabled={!ok}>Apply</Button>
      </div>
    </form>
  );
}
