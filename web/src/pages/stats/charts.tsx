// The marks of Stats. One chart on axes (columns, stacked or not; lines; dots), drawn in SVG at the width the page
// gives it and never scaled on screen, so an axis label is always 12 px; then the marks without axes: the bars of a
// list, a split bar, the week's heatmap, a legend. Hover: a native tooltip (<title>), which the exported page keeps.
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import { int } from "@/lib/format";

/** the series of a chart, in order; amber and red stay for what needs a look */
export const SERIES = ["var(--color-lucid)", "var(--color-map-cloud)", "var(--color-map-harness)", "var(--color-map-program)",
  "var(--color-map-gw)", "var(--color-map-iface)", "var(--color-map-local)", "var(--color-idle)"];
export const serie = (i: number) => SERIES[i % SERIES.length];
/** the four kinds of token, the same colour in every chart */
export const ZONE = { read: "var(--color-map-local)", write: "var(--color-map-program)", uncached: "var(--color-map-cloud)", output: "var(--color-map-harness)" };

type Fmt = (v: number) => string;
const plain: Fmt = (v) => int(Math.round(v));

/** a round top for an axis: 1, 2 or 5 times a power of ten */
export function niceMax(v: number) {
  if (!(v > 0)) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const m = v / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p;
}

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const seen = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)));
    seen.observe(el);
    return () => seen.disconnect();
  }, []);
  return [ref, width] as const;
}

export type Part = { value: number; color: string; name?: string };
export type Column = { label: string; parts: Part[] };
export type Line = { label: string; color: string; points: [number, number, string?][] };
export type Dot = { x: number; y: number; color: string; title: string };

type Spec =
  | { kind: "columns"; columns: Column[]; y?: Fmt }
  | { kind: "lines"; lines: Line[]; y?: Fmt; x?: Fmt; yMax?: number; hline?: { y: number; label: string }; gap?: number }
  | { kind: "dots"; dots: Dot[]; y?: Fmt; x?: Fmt };

const LEFT = 64, RIGHT = 12, TOP = 10, BOTTOM = 26;
const Axis = ({ x, y, anchor = "end", children }: { x: number; y: number; anchor?: "start" | "middle" | "end"; children: ReactNode }) =>
  <text x={x} y={y} textAnchor={anchor} className="fill-fog text-meta">{children}</text>;

/** one chart on axes: `columns` (a column per label, stacked when it has several parts), `lines` (a red ring on a
 * point marked "compaction"; a gap over `gap` cuts the line), `dots` */
export function Chart({ height = 180, ...spec }: Spec & { height?: number }) {
  const [ref, W] = useWidth<HTMLDivElement>();
  const H = height, inner = H - TOP - BOTTOM, right = W - RIGHT;
  const yFmt = spec.y ?? plain;
  let body: ReactNode = null, max = 1;

  if (W > 0 && spec.kind === "columns") {
    const n = spec.columns.length;
    const totals = spec.columns.map((c) => c.parts.reduce((s, p) => s + (p.value || 0), 0));
    max = niceMax(Math.max(...totals, 0));
    const bw = Math.min(40, (right - LEFT) / Math.max(n, 1));
    const every = Math.max(1, Math.ceil(44 / bw));  // a label is about 40 px wide: one every so many columns
    const y = (v: number) => TOP + inner * (1 - v / max);
    body = spec.columns.map((c, i) => {
      const x = LEFT + i * bw + 2;
      let base = 0;
      return (
        <g key={i}>
          {c.parts.map((p, k) => {
            const top = base + (p.value || 0);
            const rect = p.value > 0 ? (
              <rect key={k} x={x} y={y(top)} width={Math.max(1, bw - 4)} height={Math.max(1, y(base) - y(top))} fill={p.color} rx={2}>
                <title>{`${c.label}: ${p.name ? `${p.name} ` : ""}${yFmt(p.value)}`}</title>
              </rect>
            ) : null;
            base = top;
            return rect;
          })}
          {i % every === 0 && <Axis x={x + (bw - 4) / 2} y={H - 8} anchor="middle">{c.label}</Axis>}
        </g>
      );
    });
  } else if (W > 0 && spec.kind === "lines") {
    const pts = spec.lines.flatMap((l) => l.points);
    const xs = pts.map((p) => p[0]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    max = spec.yMax ?? niceMax(Math.max(...pts.map((p) => p[1]), spec.hline?.y ?? 0, 0));
    const x = (v: number) => LEFT + (right - LEFT) * (x1 === x0 ? 0.5 : (v - x0) / (x1 - x0));
    const y = (v: number) => TOP + inner * (1 - v / max);
    const xFmt = spec.x ?? plain;
    body = (
      <>
        {spec.hline && <>
          <line x1={LEFT} x2={right} y1={y(spec.hline.y)} y2={y(spec.hline.y)} className="stroke-off" strokeDasharray="4 4" />
          <Axis x={right} y={y(spec.hline.y) + 16}>{spec.hline.label}</Axis>
        </>}
        {[0, 1 / 3, 2 / 3, 1].map((f) => (
          <Axis key={f} x={LEFT + (right - LEFT) * f} y={H - 8} anchor={f === 0 ? "start" : f === 1 ? "end" : "middle"}>{xFmt(x0 + (x1 - x0) * f)}</Axis>
        ))}
        {spec.lines.map((l, i) => {
          const runs: [number, number, string?][][] = [[]];
          l.points.forEach((p, k) => {
            if (k && spec.gap && p[0] - l.points[k - 1][0] > spec.gap) runs.push([]);
            runs[runs.length - 1].push(p);
          });
          return (
            <g key={i}>
              <title>{l.label}</title>
              {runs.map((run, k) => run.length > 1
                ? <polyline key={k} points={run.map((p) => `${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(" ")} fill="none" stroke={l.color} strokeWidth={1.6} strokeLinejoin="round" />
                : <circle key={k} cx={x(run[0][0])} cy={y(run[0][1])} r={2} fill={l.color} />)}
              {l.points.filter((p) => p[2] === "compaction").map((p, k) => (
                <circle key={`c${k}`} cx={x(p[0])} cy={y(p[1])} r={4.5} fill="none" className="stroke-off" strokeWidth={1.6}><title>{`compaction · ${yFmt(p[1])}`}</title></circle>
              ))}
            </g>
          );
        })}
      </>
    );
  } else if (W > 0 && spec.kind === "dots") {
    const maxX = niceMax(Math.max(...spec.dots.map((d) => d.x), 0));
    max = niceMax(Math.max(...spec.dots.map((d) => d.y), 0));
    const x = (v: number) => LEFT + (right - LEFT) * (v / maxX);
    const y = (v: number) => TOP + inner * (1 - v / max);
    const xFmt = spec.x ?? plain;
    body = (
      <>
        {[0, 0.5, 1].map((f) => <Axis key={f} x={x(maxX * f)} y={H - 8} anchor={f === 0 ? "start" : f === 1 ? "end" : "middle"}>{xFmt(maxX * f)}</Axis>)}
        {spec.dots.map((d, i) => <circle key={i} cx={x(d.x)} cy={y(d.y)} r={3} fill={d.color} fillOpacity={0.6}><title>{d.title}</title></circle>)}
      </>
    );
  }

  const y = (v: number) => TOP + inner * (1 - v / max);
  return (
    <div ref={ref} className="w-full">
      {W > 0 && (
        <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" className="block h-auto max-w-full">
          {[0, 0.5, 1].map((f) => (
            <g key={f}>
              <line x1={LEFT} x2={right} y1={y(max * f)} y2={y(max * f)} className="stroke-line" />
              <Axis x={LEFT - 8} y={y(max * f) + 4}>{yFmt(max * f)}</Axis>
            </g>
          ))}
          {body}
        </svg>
      )}
    </div>
  );
}

export function Legend({ items }: { items: [string, string][] }) {
  return (
    <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-meta text-fog">
      {items.map(([label, color]) => (
        <span key={label} className="inline-flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: color }} />{label}</span>
      ))}
    </div>
  );
}

export type BarRow = { label: string; value: number; text?: string; color?: string; title?: string; path?: boolean };

/** a list as horizontal bars, in the order given; a path keeps its file name whole and cuts its folder */
export function Bars({ rows, fmt = plain, color = SERIES[0] }: { rows: BarRow[]; fmt?: Fmt; color?: string }) {
  if (!rows.length) return <None />;
  const top = Math.max(...rows.map((r) => r.value), 0) || 1;
  return (
    <div className="grid grid-cols-[minmax(0,2fr)_minmax(60px,3fr)_auto] items-center gap-x-3 gap-y-1 text-dense">
      {rows.map((r, i) => {
        const cut = r.path ? r.label.lastIndexOf("/") + 1 : 0;
        return (
          <div key={i} className="contents">
            <span title={r.title ?? r.label} className="flex min-w-0">
              {r.path ? <><span className="truncate text-fog">{r.label.slice(0, cut)}</span><span className="flex-none">{r.label.slice(cut)}</span></>
                : <span className="truncate">{r.label}</span>}
            </span>
            <span className="h-2 rounded-sm bg-ridge"><i className="block h-full rounded-sm" style={{ width: `${Math.max(1, (r.value / top) * 100)}%`, background: r.color ?? color }} /></span>
            <span className="text-right whitespace-nowrap text-fog">{r.text ?? fmt(r.value)}</span>
          </div>
        );
      })}
    </div>
  );
}

/** a whole split in its parts: one bar, its legend with each part's value and share */
export function Split({ parts }: { parts: { label: string; value: number; color: string; text?: string }[] }) {
  const total = parts.reduce((s, p) => s + (p.value || 0), 0);
  const share = (v: number) => (total ? `${Math.round((v / total) * 100)}%` : "");
  return (
    <div>
      <div className="flex h-3.5 overflow-hidden rounded-sm bg-ridge">
        {parts.map((p) => <i key={p.label} title={`${p.label}: ${p.text ?? int(p.value)}`} style={{ width: `${total ? (p.value / total) * 100 : 0}%`, background: p.color }} />)}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-dense">
        {parts.map((p) => (
          <span key={p.label} className="inline-flex items-center gap-1">
            <i className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: p.color }} />{p.label}<b className="font-semibold">{p.text ?? int(p.value)}</b>
            <span className="text-fog">{share(p.value)}</span>
          </span>
        ))}
      </div>
    </div>
  );
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** 7 rows (Monday first) × 24 hours; a cell's ink is its count over the busiest one */
export function Heatmap({ matrix, unit }: { matrix: number[][]; unit: string }) {
  const max = Math.max(...matrix.flat(), 1);
  return (
    <div className="grid grid-cols-[32px_repeat(24,minmax(0,1fr))] gap-0.5 text-meta text-fog">
      <span />
      {Array.from({ length: 24 }, (_, h) => <span key={h} className="text-center">{h % 3 === 0 ? String(h).padStart(2, "0") : ""}</span>)}
      {matrix.map((row, w) => (
        <div key={w} className="contents">
          <span>{WEEKDAYS[w]}</span>
          {row.map((n, h) => (
            <span key={h} title={`${WEEKDAYS[w]} ${String(h).padStart(2, "0")}:00 · ${int(n)} ${unit}${n > 1 ? "s" : ""}`}
              className="aspect-square min-h-3 rounded-[2px]" style={{ background: `color-mix(in srgb, var(--color-lucid) ${Math.round((n / max) * 100)}%, var(--color-ridge))` }} />
          ))}
        </div>
      ))}
    </div>
  );
}

export const None = ({ className }: { className?: string }) => <span className={cn("text-fog", className)}>∅</span>;
