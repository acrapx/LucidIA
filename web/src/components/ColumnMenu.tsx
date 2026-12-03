// The menu of a column whose rows the page already holds (Stack, System): the values of the column with their
// counts, to keep or to leave out, and a typed text kept as "contains". The same look as Explorer's menus, whose
// values come from the server.
import { ListFilter } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Segmented } from "@/components/ui/marks";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/cn";
import { int } from "@/lib/format";

export type ColumnFilter = { in: string[] } | { out: string[] } | { has: string } | { lacks: string };
export type Option = { value: string; label?: string; count: number };

/** whether a value passes a column filter */
export function passes(f: ColumnFilter | undefined, value: string) {
  if (!f) return true;
  if ("in" in f) return f.in.includes(value);
  if ("out" in f) return !f.out.includes(value);
  const v = value.toLowerCase();
  return "has" in f ? v.includes(f.has.toLowerCase()) : !v.includes(f.lacks.toLowerCase());
}

export function filterWords(f: ColumnFilter, labelOf: (v: string) => string = (v) => v) {
  if ("in" in f) return f.in.length === 1 ? labelOf(f.in[0]) : `${f.in.length} values`;
  if ("out" in f) return `not ${f.out.length === 1 ? labelOf(f.out[0]) : `${f.out.length} values`}`;
  return "has" in f ? `containing ${f.has}` : `not containing ${f.lacks}`;
}

export function ColumnMenu({ title, options, filter, onApply, contains = true }: {
  title: string; options: Option[]; filter?: ColumnFilter; onApply: (f: ColumnFilter | undefined) => void; contains?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger aria-label={`Filter ${title}`} title={filter ? `${title}: ${filterWords(filter)}` : `Filter ${title}`} onClick={(e) => e.stopPropagation()}
        className={cn("flex-none cursor-pointer rounded-sm p-0.5 text-idle hover:text-paper", filter && "text-lucid")}>
        <ListFilter size={13} />
      </PopoverTrigger>
      <PopoverContent className="w-72" onOpenAutoFocus={(e) => e.preventDefault()}>
        {open && <Values title={title} options={options} filter={filter} contains={contains} done={(f) => { onApply(f); setOpen(false); }} />}
      </PopoverContent>
    </Popover>
  );
}

function Values({ title, options, filter, contains, done }: { title: string; options: Option[]; filter?: ColumnFilter; contains: boolean; done: (f: ColumnFilter | undefined) => void }) {
  const [way, setWay] = useState<"in" | "out">(filter && ("out" in filter || "lacks" in filter) ? "out" : "in");
  const [picked, setPicked] = useState<Set<string>>(new Set(filter && "in" in filter ? filter.in : filter && "out" in filter ? filter.out : []));
  const [search, setSearch] = useState(filter && "has" in filter ? filter.has : filter && "lacks" in filter ? filter.lacks : "");
  const toggle = (v: string) => setPicked((s) => { const next = new Set(s); if (next.has(v)) next.delete(v); else next.add(v); return next; });
  const shown = options.filter((o) => !search || (o.label ?? o.value).toLowerCase().includes(search.toLowerCase()));
  return (
    <Command shouldFilter={false} loop>
      <CommandInput value={search} onValueChange={setSearch} placeholder={`Find a ${title.toLowerCase()}`} autoFocus />
      <Segmented label="Keep or leave out" value={way} onChange={setWay} className="mb-1 w-fit"
        options={[{ id: "in", label: "keep" }, { id: "out", label: "leave out" }]} />
      <CommandList>
        {contains && search.trim() && (
          <CommandItem value={"\u0000contains"} className="text-lucid"
            onSelect={() => done(way === "in" ? { has: search.trim() } : { lacks: search.trim() })}>
            {way === "out" ? "not containing" : "containing"} « {search.trim()} »
          </CommandItem>
        )}
        <CommandEmpty>No value</CommandEmpty>
        {shown.map((o) => (
          <CommandItem key={o.value} value={o.value} onSelect={() => toggle(o.value)}>
            <input type="checkbox" readOnly tabIndex={-1} checked={picked.has(o.value)} className="h-3.5 w-3.5" />
            <span className="min-w-0 flex-1 truncate" title={o.value}>{o.label ?? o.value}</span>
            <span className="text-meta text-fog">{int(o.count)}</span>
          </CommandItem>
        ))}
      </CommandList>
      <div className="mt-2 flex items-center gap-2 border-t border-line pt-2">
        <Button size="small" variant="ghost" onClick={() => done(undefined)}>Clear</Button>
        <span className="flex-1" />
        <Button size="small" variant="primary" disabled={!picked.size} onClick={() => done(way === "in" ? { in: [...picked] } : { out: [...picked] })}>
          {way === "in" ? "Keep" : "Leave out"} {picked.size || ""}
        </Button>
      </div>
    </Command>
  );
}

/** the options of a column: each value the rows hold, with how many rows hold it */
export function optionsOf<T>(rows: T[], value: (r: T) => string, label?: (v: string) => string): Option[] {
  const counts = new Map<string, number>();
  for (const r of rows) { const v = value(r); if (v !== "") counts.set(v, (counts.get(v) ?? 0) + 1); }
  return [...counts].sort(([a], [b]) => a.localeCompare(b, "fr", { numeric: true })).map(([v, count]) => ({ value: v, label: label?.(v), count }));
}
