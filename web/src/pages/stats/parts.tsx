// What the sections of Stats are made of: the formats of a figure, a section, a block (its why in a tooltip, never a
// sentence on the page), a row of at most six KPIs, a table, the links to a session or a row of Explorer.
import { Info } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import { int, NONE } from "@/lib/format";

export type Any = any;

//#### [formats] ####
type N = number | null | undefined;
/** 1 234, 12.3 k, 4.56 M, 1.20 G */
export const compact = (v: N) => (v == null ? NONE : v >= 1e9 ? `${(v / 1e9).toFixed(2)} G` : v >= 1e6 ? `${(v / 1e6).toFixed(2)} M` : v >= 1e4 ? `${(v / 1e3).toFixed(1)} k` : int(Math.round(v)));
export const price = (v: N) => (v == null ? NONE : v === 0 ? "$0" : v < 0.01 ? `$${v.toFixed(4)}` : v < 100 ? `$${v.toFixed(2)}` : `$${int(Math.round(v))}`);
/** a ratio (0 to 1) as a share */
export const share = (v: N, digits = 0) => (v == null ? NONE : `${(v * 100).toFixed(digits)}%`);
/** seconds as they read: 320 ms, 4.2 s, 3 min 05 s, 2 h 10 min */
export function dur(s: N) {
  if (s == null) return NONE;
  if (s < 1) return `${Math.round(s * 1000)} ms`;
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s`;
  return `${Math.floor(s / 3600)} h ${String(Math.round((s % 3600) / 60)).padStart(2, "0")} min`;
}
export const millis = (v: N) => (v == null ? NONE : v < 1000 ? `${Math.round(v)} ms` : dur(v / 1000));
/** "17/11 14:02", local time */
export const stamp = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : NONE;
export const plural = (n: number, word: string) => `${int(n)} ${word}${n > 1 ? "s" : ""}`;
export const decimals = (v: N, d = 1) => (v == null ? NONE : v.toLocaleString("fr-FR", { maximumFractionDigits: d }));

//#### [links] ####
// Another page: a new tab. Hidden names: the server sends no link.
export const SessionLink = ({ r }: { r: Any }) => (r.link
  ? <a href={`/session?session=${encodeURIComponent(r.link)}${r.seq ? `&seq=${r.seq}` : ""}`} target="_blank" rel="noopener" title="Open this session (new tab)" className="text-lucid hover:underline">{r.label}</a>
  : <>{r.label}</>);
export const RowLink = ({ seq }: { seq?: number | null }) => (seq
  ? <a href={`/explorer?tab=all&f.seq=${seq}`} target="_blank" rel="noopener" title={`Row #${seq} in Explorer (new tab)`} className="font-mono text-lucid hover:underline">#{seq}</a>
  : null);

//#### [layout] ####
export function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={id} data-section={id} className="scroll-mt-2 border-t border-line px-6 pt-5 pb-8 first:border-t-0">
      <h2 className="mt-0 mb-4 text-title font-semibold">{title}</h2>
      <div className="flex flex-col gap-4">{children}</div>
    </section>
  );
}

/** a titled chart, table or list; `why`: how it is counted, in the tooltip of the ⓘ */
export function Block({ title, why, end, children, className }: { title: ReactNode; why?: string; end?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <div className={cn("min-w-0 break-inside-avoid rounded-sm border border-line bg-slate/40 p-4", className)}>
      <h3 className="mt-0 mb-3 flex items-center gap-2 text-lead font-semibold">
        {title}
        {why && <span title={why} aria-label={why} className="cursor-help text-fog"><Info size={14} /></span>}
        {end && <span className="ml-auto text-dense font-normal text-fog">{end}</span>}
      </h3>
      {children}
    </div>
  );
}

export const Grid = ({ children }: { children: ReactNode }) =>
  <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(min(100%,440px),1fr))]">{children}</div>;

export type Kpi = [label: string, value: ReactNode, sub?: ReactNode, why?: string, change?: ReactNode];

/** a row of figures: six at most; `change`: against the period before, top right */
export function Kpis({ items }: { items: Kpi[] }) {
  return (
    <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(170px,1fr))]">
      {items.slice(0, 6).map(([label, value, sub, why, change]) => (
        <div key={label} title={why} className={cn("rounded-sm border border-line bg-slate/40 px-4 py-3", why && "cursor-help")}>
          <div className="flex items-baseline gap-2">
            <span className="text-title font-semibold whitespace-nowrap">{value}</span>
            {change && <span className="ml-auto text-meta whitespace-nowrap">{change}</span>}
          </div>
          <div className="text-dense text-fog">{label}</div>
          {sub && <div className="mt-1 text-meta text-fog">{sub}</div>}
        </div>
      ))}
    </div>
  );
}

/** how a figure moved since the period before: ▲ 12% / ▼ 3%, or the points of a share; neutral (no colour says good or
 * bad), the figure before in the tooltip */
export function Change({ now, before, points, fmt }: { now: N; before: N; points?: boolean; fmt: (v: number) => string }) {
  if (now == null || before == null) return null;
  const diff = points ? (now - before) * 100 : before ? ((now - before) / before) * 100 : null;
  if (diff == null) return <span className="text-fog" title={`before: ${fmt(before)}`}>new</span>;
  const shown = Math.abs(diff) < 0.5 ? "=" : `${diff > 0 ? "▲" : "▼"} ${Math.abs(diff) < 10 ? Math.abs(diff).toFixed(1) : Math.round(Math.abs(diff))}${points ? " pt" : "%"}`;
  return <span className="text-fog" title={`the period before: ${fmt(before)}`}>{shown}</span>;
}

export type Col<T> = { h: string; get: (r: T) => ReactNode; num?: boolean; title?: string; wrap?: boolean };

export function Table<T>({ cols, rows }: { cols: Col<T>[]; rows: T[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-dense">
        <thead>
          <tr>{cols.map((c, i) => <th key={i} title={c.title} className={cn("border-b border-line px-2 py-1 text-left font-normal whitespace-nowrap text-fog", c.num && "text-right", c.title && "cursor-help")}>{c.h}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, k) => (
            <tr key={k} className="hover:bg-ridge/50">
              {cols.map((c, i) => <td key={i} className={cn("border-b border-line/60 px-2 py-1", c.num ? "text-right whitespace-nowrap" : c.wrap ? "[overflow-wrap:anywhere]" : "whitespace-nowrap")}>{c.get(r) ?? NONE}</td>)}
            </tr>
          ))}
          {!rows.length && <tr><td colSpan={cols.length} className="px-2 py-2 text-fog">{NONE}</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
