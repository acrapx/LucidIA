// Stats (IA/PLAN_REFONTE.md, page 5): everything the proxy and the harness logs hold, counted by the server
// (/api/stats, analysis/stats.py; the words of the glossary, analysis/metrics.py). The toolbar: the period, hide names
// (done on the server: an export made with it on can be shared as it is), refresh, exports. The page: the inference
// calls out of the stored ones, six KPIs, then the sections, listed in the rail. Export HTML: one file, the styles
// inline, the charts as drawn, no script and no link. Export PDF: the print dialog, laid out for A4 (app.css).
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Segmented, Switch } from "@/components/ui/marks";
import { get, qs } from "@/lib/api";
import { cn } from "@/lib/cn";
import { int } from "@/lib/format";
import { integrationsQuery } from "@/pages/system/Integrations";
import { Shell } from "@/shell/Shell";
import { Change, dur, Kpis, plural, price, share, stamp, type Any } from "./parts";
import { Activity, Context, Records, Savings, Sessions, Spending, Speed, Tools, Traffic } from "./sections";

type Period = "all" | "today" | "7" | "30" | "custom";
const PERIODS: { id: Period; label: string }[] = [
  { id: "all", label: "Everything" }, { id: "today", label: "Today" }, { id: "7", label: "7 days" }, { id: "30", label: "30 days" }, { id: "custom", label: "Dates" },
];
const SECTIONS: [string, string][] = [
  ["activity", "Activity"], ["spending", "Spending"], ["sessions", "Sessions"], ["speed", "Speed"], ["tools", "Tools"],
  ["context", "Context and quota"], ["savings", "Savings"], ["records", "Records"], ["traffic", "Proxy traffic"],
];

const iso = (date: Date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
const daysAgo = (n: number) => iso(new Date(Date.now() - n * 864e5));

function range(period: Period, params: URLSearchParams): { since?: string; until?: string } {
  if (period === "today") return { since: iso(new Date()) };
  if (period === "7" || period === "30") return { since: daysAgo(Number(period) - 1) };
  if (period === "custom") return { since: params.get("since") || undefined, until: params.get("until") || undefined };
  return {};
}

const periodText = (d: Any) => (d.period.since || d.period.until ? `${d.period.since || "start"} → ${d.period.until || "now"}` : "everything stored");

/** the page as one HTML file: the stylesheets of this page inline, the content as drawn, links turned to their text */
function exportHtml(node: HTMLElement, d: Any) {
  const css = [...document.styleSheets].map((s) => { try { return [...s.cssRules].map((r) => r.cssText).join("\n"); } catch { return ""; } }).join("\n");
  const copy = node.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("a").forEach((a) => a.replaceWith(document.createTextNode(a.textContent ?? "")));
  const title = `LucidIA stats · ${periodText(d)}`.replace(/[<&]/g, "");
  const page = `<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">`
    + `<title>${title}</title><style>${css}</style></head><body><main style="max-width:1280px;margin:0 auto">${copy.outerHTML}</main></body></html>`;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([page], { type: "text/html" }));
  a.download = `lucidia-stats-${iso(new Date())}${d.redact ? "-redacted" : ""}.html`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);  // not at once: some browsers read it after the click returns
}

const dayOf = (iso: string) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;

/** the period, what it is compared with, and what the figures are counted from: one line */
function Scope({ d }: { d: Any }) {
  const o = d.overview, p = d.previous;
  const top = o.other_top.slice(0, 3).map((t: Any) => `${t.what} ×${t.calls}`).join(", ");
  const why = `The figures count the model calls (the stored calls that carry messages). The other ${int(o.other)} requests (${top || "none"}: telemetry, bootstrap, heartbeats) enter no figure`;
  return (
    <span className="flex flex-wrap items-baseline gap-x-2 text-dense text-fog">
      <span title={`Days and hours in ${d.timezone}`}>{periodText(d)}</span>
      {p && <span>· ▲▼ against {dayOf(p.since)} → {dayOf(p.until)}</span>}
      <span title={why} className="cursor-help">· {plural(o.inference, "model call")}, {int(o.other)} other requests left out</span>
      <span>· counted {stamp(d.generated_at)}{d.redact ? " · names hidden" : ""}</span>
    </span>
  );
}

/** the six figures that say the period, each with how it moved since the period before */
function Overview({ d }: { d: Any }) {
  const o = d.overview, p = d.previous;
  const ch = (key: string, fmt: (v: number) => string, points = false) => (p ? <Change now={o[key]} before={p[key]} fmt={fmt} points={points} /> : null);
  return (
    <Kpis items={[
      ["API price", price(o.cost), o.cost_per_day != null ? `${price(o.cost_per_day)} per active day` : null,
        `The provider's API list price for the tokens counted, not what a plan or a subscription bills${o.unpriced ? `. ${plural(o.unpriced, "call")} on a model with no price` : ""}`, ch("cost", price)],
      ["messages typed", int(o.prompts), `${int(o.tool_calls)} tool calls`, undefined, ch("prompts", (v) => int(v))],
      ["time at work", dur(o.active_s), plural(o.days, "active day"),
        "For each session, every gap under 5 minutes between two events (a call sent and answered, a message, a tool call and its result). A longer gap is a pause", ch("active_s", dur)],
      ["sessions", int(o.sessions_typed), o.sessions > o.sessions_typed ? `+ ${int(o.sessions - o.sessions_typed)} automatic` : null,
        "Sessions where you typed at least one message. Automatic: started by a hook, a script or a scheduled job", ch("sessions_typed", (v) => int(v))],
      ["price per message", price(o.cost_per_prompt), null, "Average API price of everything the agent did between two messages you typed", ch("cost_per_prompt", price)],
      ["cache hit", share(o.hit, 1), o.saving != null ? `${price(o.saving)} saved` : null, "Share of the input read from the cache, and what it saved against the base input price", ch("hit", (v) => share(v, 1), true)],
    ]} />
  );
}

export function StatsPage() {
  const [params, setParams] = useSearchParams();
  const period = (PERIODS.some((p) => p.id === params.get("period")) ? params.get("period") : params.get("since") || params.get("until") ? "custom" : "all") as Period;
  const redact = params.get("redact") === "true";
  const { since, until } = range(period, params);
  const set = (next: Record<string, string | null>) => setParams((p) => {
    const q = new URLSearchParams(p);
    for (const [k, v] of Object.entries(next)) if (v) q.set(k, v); else q.delete(k);
    return q;
  }, { replace: true });

  const q = useQuery({
    queryKey: ["stats", since, until, redact],
    queryFn: () => get<Any>(`/api/stats${qs({ since, until, redact })}`),
    placeholderData: keepPreviousData, staleTime: 60_000, refetchOnWindowFocus: false,
  });
  const traffic = useQuery({ ...integrationsQuery, select: (d: Any) => d.traffic, enabled: !redact });
  const content = useRef<HTMLDivElement>(null);
  const [current, setCurrent] = useState<string>(SECTIONS[0][0]);
  const d = q.data;
  const empty = d && !d.overview.inference && !d.overview.tool_calls;

  useEffect(() => {  // the section in view, lit in the rail: the last one whose title has reached the top
    const root = content.current?.closest("main");
    if (!root || !d) return;
    const onScroll = () => {
      const top = root.getBoundingClientRect().top + 48;
      const sections = [...root.querySelectorAll<HTMLElement>("[data-section]")];
      const at = sections.filter((s) => s.getBoundingClientRect().top <= top).at(-1) ?? sections[0];
      if (at) setCurrent(at.dataset.section!);
    };
    onScroll();
    root.addEventListener("scroll", onScroll, { passive: true });
    return () => root.removeEventListener("scroll", onScroll);
  }, [d, redact]);

  const toolbar = (
    <>
      <Segmented label="Period" value={period} options={PERIODS} onChange={(p) => set({ period: p === "all" ? null : p, ...(p === "custom" ? {} : { since: null, until: null }) })} />
      {period === "custom" && (
        <span className="flex items-center gap-2">
          <Input type="date" aria-label="First day" className="w-36" value={params.get("since") ?? ""} onChange={(e) => set({ since: e.target.value || null })} />
          <span className="text-fog">→</span>
          <Input type="date" aria-label="Last day" className="w-36" value={params.get("until") ?? ""} onChange={(e) => set({ until: e.target.value || null })} />
        </span>
      )}
      <label className="flex cursor-pointer items-center gap-2" title="Numbered labels in place of folders, files, commands, MCP servers, skills, hooks and sessions, no link to the other pages, no proxy traffic. Done on the server: a page exported with it on can be shared as it is">
        <Switch checked={redact} onCheckedChange={(on) => set({ redact: on ? "true" : null })} />Hide names
      </label>
      <span className="flex-1" />
      {q.isFetching && <span className="text-dense text-fog">counting…</span>}
      <Button onClick={() => q.refetch()} title="Count again from the database">Refresh</Button>
      <Button disabled={!d} onClick={() => content.current && d && exportHtml(content.current, d)}
        title="One HTML file: the figures and charts as they are now, styles included, no server needed to open it">Export HTML</Button>
      <Button disabled={!d} onClick={() => window.print()} title="The print dialog, laid out for A4: choose “Save as PDF”">Export PDF</Button>
    </>
  );

  const rail = (
    <nav aria-label="Sections" className="py-3">
      {SECTIONS.filter(([id]) => !(redact && id === "traffic")).map(([id, name]) => (
        <button key={id} type="button" aria-current={current === id || undefined}
          onClick={() => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" })}
          className={cn("block w-full cursor-pointer border-l-2 border-transparent px-4 py-2 text-left text-fog hover:bg-slate hover:text-paper aria-[current]:border-lucid aria-[current]:bg-slate aria-[current]:text-paper")}>
          {name}
        </button>
      ))}
    </nav>
  );

  return (
    <Shell page="stats" toolbar={toolbar} rail={empty ? undefined : rail}>
      {q.error && <p className="px-6 py-4 text-off">{(q.error as Error).message}</p>}
      {!d && !q.error && <div className="pt-4"><div className="skeleton" /><div className="skeleton" /><div className="skeleton" /></div>}
      {d && (
        <div ref={content} className={cn("transition-opacity", q.isPlaceholderData && "opacity-60")}>
          <header className="flex flex-col gap-4 px-6 pt-5 pb-6">
            <Scope d={d} />
            <Overview d={d} />
          </header>
          {!empty && <>
            <Activity d={d} /><Spending d={d} /><Sessions d={d} /><Speed d={d} /><Tools d={d} /><Context d={d} /><Savings d={d} /><Records d={d} />
            {!redact && <Traffic traffic={traffic.data} />}
          </>}
        </div>
      )}
    </Shell>
  );
}
