// What each provider has consumed, in the top bar, left of the health mark: one chip per provider, led by its logo (its
// name on hover) and tinted with its own colour, so two providers are never confused. In a chip: the tokens of the day,
// then what the provider reports of its plan (the share of each window used), else the API price of the month. Nothing
// is declared by the owner: everything is computed by the dashboard from the calls it stored (GET /api/usage,
// analysis/usage.py), and a provider that appears there appears here with no change to this file. A click opens the
// detail: the windows with their reset, then the tokens and the price of the day, the 7 days and the month.
import { useQuery } from "@tanstack/react-query";
import { useState, type CSSProperties } from "react";
import { useLogos } from "@/components/ui/marks";
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover";
import { Tip } from "@/components/ui/tooltip";
import { get } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ago, compact, until, usd } from "@/lib/format";

type Meter = {
  id: string; label: string; kind: "share" | "money"; used: number; headline: boolean;
  resets_at?: string | null; seen_at?: string; expired?: boolean;
};
type Tokens = { new: number; input: number; output: number; cache_read: number; cache_write: number };
type Provider = {
  id: string; name: string; calls: number; last_at: string | null; strip: boolean;
  tokens: Record<"day" | "week" | "month", Tokens>;
  cost: (Record<"day" | "week" | "month", number> & { unpriced: number }) | null;
  meters: Meter[];
};
type Usage = { at: string; providers: Provider[] };

const PERIODS = [["day", "Today"], ["week", "7 days"], ["month", "Month"]] as const;

/** the colours that tell providers apart: the network map's (app.css), one per provider in the order of their ids, so a
 * provider keeps its colour as long as the set of providers does not change */
const HUES = ["cloud", "harness", "data", "local", "program", "gw", "iface"] as const;
const accents = (providers: Provider[]) => {
  const ids = providers.map((p) => p.id).sort();
  return (id: string) => `var(--color-map-${HUES[Math.max(0, ids.indexOf(id)) % HUES.length]})`;
};

/** how full a meter is, 0-1; none for a figure with no limit */
const fill = (m: Meter) => (m.kind === "share" ? m.used : null);
/** the provider's colour until it matters: amber from three quarters, red from 95% */
const barColour = (v: number, accent: string) => (v >= 0.95 ? "var(--color-off)" : v >= 0.75 ? "var(--color-check)" : accent);
const toneText = (v: number | null) => (v == null ? "" : v >= 0.95 ? "text-off" : v >= 0.75 ? "text-check" : "");
const percent = (v: number) => `${Math.round(v * 100)}%`;
const figure = (m: Meter) => (m.kind === "share" ? percent(m.used) : usd(m.used));

function Gauge({ value, accent, className }: { value: number; accent: string; className?: string }) {
  return (
    <span className={cn("block h-1 overflow-hidden rounded-full bg-ridge", className)}>
      <span className="block h-full rounded-full" style={{ width: `${Math.max(2, Math.min(100, value * 100))}%`, background: barColour(value, accent) }} />
    </span>
  );
}

/** the provider's mark; a provider with no logo gets its initial in its colour */
function Mark({ p, accent, className }: { p: Provider; accent: string; className?: string }) {
  const src = useLogos()[p.id];
  return src
    ? <img src={src} alt="" className={cn("h-[18px] w-[18px] flex-none object-contain", className)} />
    : <span aria-hidden className={cn("grid h-[18px] w-[18px] flex-none place-items-center rounded-full text-[10px] leading-none font-semibold text-ink", className)}
        style={{ background: accent }}>{p.name.slice(0, 1).toUpperCase()}</span>;
}

/** what the chip says on hover: the provider's name first, then its figures in words */
function Hover({ p, accent }: { p: Provider; accent: string }) {
  return (
    <div className="grid gap-1">
      <div className="flex items-center gap-2 font-semibold"><Mark p={p} accent={accent} />{p.name}</div>
      <div className="grid grid-cols-[auto_auto] gap-x-4 font-mono text-meta">
        {PERIODS.map(([k, label]) => (
          <span key={k} className="contents">
            <span className="font-sans text-fog">{label}</span>
            <span className="text-right">{compact(p.tokens[k].new)}{p.cost && <span className="text-fog"> · {usd(p.cost[k])}</span>}</span>
          </span>
        ))}
      </div>
      {p.meters.filter((m) => m.kind === "share").map((m) => (
        <div key={m.id} className="text-meta text-fog">
          {m.label}: <span className={cn("text-paper", toneText(fill(m)))}>{figure(m)}</span>
          {m.resets_at && ` · resets in ${until(m.resets_at)}`}
        </div>
      ))}
      <div className="text-meta text-fog">Click: the detail</div>
    </div>
  );
}

/** one provider in the strip: logo, tokens of the day, the headline meters */
function Chip({ p, accent, onOpen }: { p: Provider; accent: string; onOpen: () => void }) {
  return (
    <Tip content={<Hover p={p} accent={accent} />}>
      <button type="button" onClick={onOpen} aria-label={`${p.name}: ${compact(p.tokens.day.new)} tokens today. Open the detail`}
        style={{ "--accent": accent } as CSSProperties}
        className="flex h-8 cursor-pointer items-center gap-2 rounded-md border border-line border-l-2 border-l-(--accent) bg-[color-mix(in_oklab,var(--accent)_9%,transparent)] px-2.5 text-meta text-fog transition-colors hover:bg-[color-mix(in_oklab,var(--accent)_18%,transparent)] hover:text-paper">
        <Mark p={p} accent={accent} />
        <span className="font-mono text-dense text-paper">{compact(p.tokens.day.new)}</span>
        {p.meters.filter((m) => m.headline).map((m) => {
          const f = fill(m);
          return (
            <span key={m.id} className="inline-flex items-center gap-1.5">
              <span className="lowercase">{m.label}</span>
              {f != null && <Gauge value={f} accent={accent} className="w-7" />}
              <span className={cn("font-mono", toneText(f))}>{figure(m)}</span>
            </span>
          );
        })}
      </button>
    </Tip>
  );
}

/** one tile of the detail: what a period consumed */
function Tile({ label, t, price, unpriced }: { label: string; t: Tokens; price: number | null; unpriced: number }) {
  return (
    <div className="rounded-sm bg-ink/60 px-3 py-2">
      <div className="text-meta text-fog">{label}</div>
      <div className="font-mono text-lead text-paper" title="Input, cache writes and output: what the model processed">{compact(t.new)}</div>
      <div className="font-mono text-meta text-fog" title="Read back from the provider's cache: counted apart">{compact(t.cache_read)} cached</div>
      {price != null && <div className="font-mono text-meta text-paper/80" title={unpriced ? `${unpriced} call${unpriced > 1 ? "s" : ""} of the month with no price are not counted` : "At the prices of System › Prices"}>{usd(price)}{unpriced > 0 && "*"}</div>}
    </div>
  );
}

function Detail({ p, accent, focused }: { p: Provider; accent: string; focused: boolean }) {
  const plan = p.meters.filter((m) => m.kind === "share");
  return (
    <section style={{ "--accent": accent } as CSSProperties}
      className={cn("border-l-2 border-l-(--accent) bg-[color-mix(in_oklab,var(--accent)_5%,transparent)] px-4 py-3 not-first:border-t not-first:border-t-line", focused && "bg-[color-mix(in_oklab,var(--accent)_12%,transparent)]")}>
      <h4 className="m-0 flex items-center gap-2 text-body font-semibold">
        <Mark p={p} accent={accent} className="h-5 w-5" />{p.name}
        <span className="ml-auto text-meta font-normal text-fog">{p.last_at ? `last call ${ago(p.last_at)}` : "no call this week"}</span>
      </h4>
      {plan.length > 0 && (
        <ul className="my-2 grid gap-1.5">
          {plan.map((m) => (
            <li key={m.id} className="grid grid-cols-[2.5rem_1fr_2.5rem] items-center gap-2 text-dense">
              <span className="text-fog">{m.label}</span>
              <Gauge value={m.used} accent={accent} className="h-1.5" />
              <span className={cn("text-right font-mono", toneText(m.used))}>{figure(m)}</span>
              <span />
              <span className="col-span-2 -mt-1 text-meta text-fog" title={m.seen_at ? `Read from the response of the call at ${new Date(m.seen_at).toLocaleString("fr-FR")}` : undefined}>
                {m.expired ? "window ended: a new one starts at the next call" : m.resets_at ? `resets in ${until(m.resets_at)}` : `read ${ago(m.seen_at)}`}
              </span>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-2 grid grid-cols-3 gap-2">
        {PERIODS.map(([k, label]) => <Tile key={k} label={label} t={p.tokens[k]} price={p.cost ? p.cost[k] : null} unpriced={k === "month" && p.cost ? p.cost.unpriced : 0} />)}
      </div>
      {p.cost && plan.length > 0 && <p className="mt-2 mb-0 text-meta text-fog">Prices are the API list prices of the same traffic: a plan is not billed this way.</p>}
    </section>
  );
}

export function UsageStrip() {
  const { data } = useQuery({ queryKey: ["usage"], queryFn: () => get<Usage>("/api/usage"), refetchInterval: 30_000 });
  const [open, setOpen] = useState(false);
  const [focus, setFocus] = useState<string | null>(null);
  const shown = data?.providers.filter((p) => p.strip) ?? [];
  if (!data || shown.length === 0) return null;  // nothing consumed yet: nothing to show (the health mark says what is down)
  const accent = accents(data.providers);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverAnchor asChild>
        {/* one line high: a provider that does not fit wraps out of sight whole (the detail lists them all) */}
        <div role="group" aria-label="What each provider has consumed" className="hidden h-8 min-w-0 flex-wrap items-center justify-end gap-2 overflow-hidden lg:flex">
          {shown.map((p) => <Chip key={p.id} p={p} accent={accent(p.id)} onOpen={() => { setFocus(p.id); setOpen(true); }} />)}
        </div>
      </PopoverAnchor>
      <PopoverContent align="end" sideOffset={8} className="w-[30rem] max-w-[calc(100vw-2rem)] overflow-hidden p-0">
        {/* only the providers used this month: a priced provider with no call (one not used on this machine) is left out */}
        {data.providers.filter((p) => p.strip || p.tokens.month.new > 0 || p.tokens.month.cache_read > 0).map((p) => <Detail key={p.id} p={p} accent={accent(p.id)} focused={p.id === focus} />)}
        <p className="m-0 border-t border-line px-4 py-2 text-meta text-fog">Computed from the calls stored here. Tokens: input, cache writes and output; cache reads apart. Today and the month are local; 7 days is the last 168 hours.</p>
      </PopoverContent>
    </Popover>
  );
}
