// System (IA/PLAN_REFONTE.md, page 2): LucidIA itself. Seven sections in the rail, one inspector:
//   Running   the network map, and every program on the way of a call with its state, ports, place and actions
//   Routing   each harness × each way to its model, and the proxy's listeners as switches
//   Data      every file of the data folder (the database table by table), what LucidIA reads and writes outside it
//   Rules     request types and layer rules, edited in the inspector
//   Prices    the API prices every cost is computed with, updated from the provider's page
//   Settings  the ports and options of the proxy, the collector and the dashboard
//   Integrations  what LucidIA knows how to read, and whether each reader is behind the version on this machine
// What a value means is the server's (states, sensitivity, retention); the page shows it. `?select=<key>` opens a row
// (the health mark of every page links its integrations to check: /system?select=integration:<id>#integrations).
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router";
import { Dot } from "@/components/ui/marks";
import { cn } from "@/lib/cn";
import { useKept } from "@/lib/kept";
import { Shell, type Inspector } from "@/shell/Shell";
import { DataBody, DataTools, dataCount, dataInspector } from "./DataSection";
import { IntegrationsBody, IntegrationsTools, integrationInspector, integrationsCount, integrationsQuery } from "./Integrations";
import { PricesBody, priceInspector, pricesCount } from "./Prices";
import { RoutingBody, routingCount, routingInspector } from "./Routing";
import { RulesBody, RulesTools, ruleInspector, rulesCount } from "./Rules";
import { RunningBody, RunningTools, programInspector, runningCount } from "./Running";
import { SettingsBody, settingInspector, settingsCount } from "./Settings";
import { useSystemData, type Any, type SystemData } from "./parts";

type Keep = { window?: number; size?: string; net?: number; rules?: string; fly?: boolean };
export type Ctx = {
  sys: SystemData; integrations?: Any;
  selected: string | null; pick: (key: string | null) => void;
  show: (i: { title: ReactNode; body: ReactNode }) => void;  // a result with no row behind it (a backup, an error)
  busy: boolean; setBusy: (b: boolean) => void;
  errors: Record<string, string>; setError: (key: string, message: string | null) => void;
  notes: Record<string, string>; setNote: (key: string, note: string | null) => void;
  keep: Keep; setKeep: (k: Partial<Keep>) => void;
  query: string; setQuery: (q: string) => void;
  goTo: (target: string) => void;
};
type Section = { id: string; name: string; tip: string; Tools?: (p: { ctx: Ctx }) => ReactNode; Body: (p: { ctx: Ctx }) => ReactNode;
  count: (ctx: Ctx) => [string, boolean]; inspect: (ctx: Ctx, key: string) => Inspector };

const SECTIONS: Section[] = [
  { id: "running", name: "Running", tip: "The map of what runs and the way each call takes, the programs with their state", Tools: RunningTools, Body: RunningBody, count: runningCount, inspect: programInspector },
  { id: "routing", name: "Routing", tip: "How each harness reaches its model, and the proxy's listeners", Body: RoutingBody, count: routingCount, inspect: routingInspector },
  { id: "data", name: "Data", tip: "Every file LucidIA keeps, reads and writes, how big, how sensitive, how long kept", Tools: DataTools, Body: DataBody, count: dataCount, inspect: dataInspector },
  { id: "rules", name: "Rules", tip: "Request types and layer rules", Tools: RulesTools, Body: RulesBody, count: rulesCount, inspect: ruleInspector },
  { id: "prices", name: "Prices", tip: "The API prices every cost is computed with", Body: PricesBody, count: pricesCount, inspect: priceInspector },
  { id: "settings", name: "Settings", tip: "Ports and options of the proxy, the collector and the dashboard", Body: SettingsBody, count: settingsCount, inspect: settingInspector },
  { id: "integrations", name: "Integrations", tip: "What LucidIA knows how to read: harnesses, gateways, providers, local servers, layers; whether each reader is up to date", Tools: IntegrationsTools, Body: IntegrationsBody, count: integrationsCount, inspect: integrationInspector },
];

export function SystemPage() {
  const sys = useSystemData();
  const integrations = useQuery(integrationsQuery);
  const location = useLocation();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const fromHash = decodeURIComponent(location.hash.slice(1));
  const section = SECTIONS.find((s) => s.id === fromHash) ?? SECTIONS[0];
  const [selected, setSelected] = useState<string | null>(() => params.get("select"));
  const [shown, setShown] = useState<{ title: ReactNode; body: ReactNode } | null>(null);
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [query, setQuery] = useState("");
  const [keep, setKept] = useKept<Keep>("ui.system", {});

  const pick = useCallback((key: string | null) => { setShown(null); setSelected(key); }, []);
  const go = useCallback((id: string) => { pick(null); setQuery(""); navigate({ hash: id }, { replace: true }); }, [navigate, pick]);
  const put = <T,>(set: (f: (m: Record<string, T>) => Record<string, T>) => void) => (key: string, value: T | null) =>
    set((m) => { const next = { ...m }; if (value == null) delete next[key]; else next[key] = value; return next; });

  // a target of the map: "settings:proxy:forward_port", "routing:harness:claude_code", "data:kept:lucidia.sqlite", "prices"
  const goTo = useCallback((target: string) => {
    const [where, ...rest] = target.split(":");
    const key = where === "settings" ? `setting:${rest[0]}:${rest[1]}` : where === "routing" ? `harness:${rest[1]}` : where === "data" ? rest.join(":") : null;
    go(SECTIONS.some((s) => s.id === where) ? where : "running");
    if (!key) return;
    setSelected(key);
    requestAnimationFrame(() => {
      const row = document.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`);
      row?.scrollIntoView({ block: "center" });
      row?.querySelector<HTMLElement>("input:not([type=checkbox]), select, input")?.focus({ preventScroll: true });
    });
  }, [go]);

  const ctx: Ctx = {
    sys, integrations: integrations.data, selected, pick, show: setShown, busy, setBusy, errors, setError: put(setErrors), notes, setNote: put(setNotes),
    keep, setKeep: (k) => setKept((prev) => ({ ...prev, ...k })), query, setQuery, goTo,
  };

  // ---------- keyboard: ↑ ↓ move and open, along the rows in the order drawn ----------
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t?.closest?.("input, select, textarea, [role=dialog], [role=menu]") || !["ArrowDown", "ArrowUp"].includes(e.key)) return;
      const rows = [...document.querySelectorAll<HTMLElement>("main [data-key]")];
      if (!rows.length) return;
      e.preventDefault();
      const at = rows.findIndex((r) => r.dataset.key === selected);
      const next = rows[Math.max(0, Math.min(rows.length - 1, at + (e.key === "ArrowDown" ? 1 : -1)))];
      pick(next.dataset.key!);
      next.scrollIntoView({ block: "nearest" });
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [selected, pick]);

  const inspector = shown ?? (selected ? section.inspect(ctx, selected) : null);
  const rail = (
    <nav aria-label="Sections" className="py-3">
      {SECTIONS.map((s) => {
        const [n, problem] = s.count(ctx);
        return (
          <button key={s.id} type="button" title={s.tip} aria-current={s.id === section.id || undefined} onClick={() => go(s.id)}
            className={cn("grid w-full cursor-pointer grid-cols-[1fr_auto_auto] items-center gap-2 border-l-2 border-transparent px-4 py-2 text-left text-fog hover:bg-slate hover:text-paper aria-[current]:border-lucid aria-[current]:bg-slate aria-[current]:text-paper")}>
            <span>{s.name}</span>{problem ? <Dot state="problem" /> : <span />}<span className="text-meta">{n}</span>
          </button>
        );
      })}
    </nav>
  );
  const Tools = section.Tools;
  return (
    <Shell page="system" toolbar={Tools ? <Tools ctx={ctx} /> : <span />} rail={rail} inspector={inspector} onCloseInspector={() => { setShown(null); setSelected(null); }}>
      <section.Body ctx={ctx} />
    </Shell>
  );
}
