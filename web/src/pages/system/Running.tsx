// System › Running: the network map at the width of the page (never fitted to its height: fitted to the
// screen it was unreadable), the programs under it with their state, ports, place and actions.
import { useQuery } from "@tanstack/react-query";
import { Play, RotateCw, Square } from "lucide-react";
import { useMemo } from "react";
import { Absent } from "@/components/Reader";
import { Chip, Dot, Logo, Segmented, Switch } from "@/components/ui/marks";
import { get, send } from "@/lib/api";
import { NONE, ago, int, when } from "@/lib/format";
import { Fields, SectionTitle } from "@/shell/Shell";
import { NetMap } from "./NetMap";
import { RUNNING, exposedAddr, placeTip, placeWord } from "./netmap";
import { DataReader, Head, Row, commandLines, follow, installedPrograms, leftOut, linesWith, serviceOf, valuesOf, type Any } from "./parts";
import type { Ctx } from "./SystemPage";

const SIZES: Record<string, { w: number; h: number }> = { S: { w: 0.85, h: 48 }, M: { w: 1, h: 48 }, L: { w: 1.2, h: 72 } };
const SIZE_TIPS: Record<string, string> = { S: "Small boxes: the most on screen", M: "Normal boxes", L: "Large boxes: taller and wider" };
const WINDOWS: [number, string][] = [[5, "5 s"], [10, "10 s"], [30, "30 s"], [60, "1 min"], [300, "5 min"]];
const KIND: Record<string, string> = { lucidia: "LucidIA", server: "local server", gateway: "gateway" };
const LUCIDIA_STATE: Record<string, string> = { running: "active", stopped: "problem", unhealthy: "problem", dead: "problem", unknown: "problem" };
const PROGRAM_STATE: Record<string, string> = { running: "active", stopped: "inactive", unhealthy: "problem", dead: "problem", unknown: "problem" };
export const programState = (p: Any, own: boolean) => (own ? LUCIDIA_STATE : PROGRAM_STATE)[p.state] ?? "problem";
const LOGS: Record<string, string> = { proxy: "mitmdump.log", collector: "collector.log", dashboard: "dashboard.log" };
const TEMPLATE = "16px minmax(150px,1.2fr) 104px 80px minmax(220px,2.4fr) 80px 88px 104px 100px";

export function useTraffic(ctx: Ctx, on: boolean) {
  return useQuery({ queryKey: ["traffic", ctx.keep.window ?? 10], queryFn: () => get<Any>(`/api/traffic?window=${ctx.keep.window ?? 10}`).catch(() => null), refetchInterval: on ? 2000 : false, enabled: on });
}

export function RunningTools({ ctx }: { ctx: Ctx }) {
  const t = useTraffic(ctx, true).data;
  const calls = (t?.trails ?? []).reduce((a: number, x: Any) => a + x.calls, 0);
  const events = Object.values(t?.collected ?? {}).reduce((a: number, b) => a + (b as number), 0);
  const seen = [`${int(calls)} call${calls === 1 ? "" : "s"}`, events ? `${int(events)} event${events === 1 ? "" : "s"}` : null,
    t?.reads ? `${int(t.reads)} read${t.reads === 1 ? "" : "s"}` : null].filter(Boolean).join(" · ");
  return (
    <>
      <span className="text-fog">Calls</span>
      <Segmented label="Window" value={String(ctx.keep.window ?? 10)} onChange={(v) => ctx.setKeep({ window: Number(v) })}
        options={WINDOWS.map(([v, t]) => ({ id: String(v), label: t, title: `Light the lines with the calls of the last ${t}` }))} />
      <span className="text-fog">{seen}</span>
      <span className="flex-1" />
      <label className="flex cursor-pointer items-center gap-2" title="Each call's API price and tokens rise on the map where it reached its model">
        <Switch checked={ctx.keep.fly ?? true} onCheckedChange={(on) => ctx.setKeep({ fly: on })} />Prices
      </label>
      <Segmented label="Size" value={ctx.keep.size ?? "M"} onChange={(v) => ctx.setKeep({ size: v })}
        options={Object.keys(SIZES).map((k) => ({ id: k, label: k, title: SIZE_TIPS[k] }))} />
    </>
  );
}

export function RunningBody({ ctx }: { ctx: Ctx }) {
  const { core } = ctx.sys;
  const traffic = useTraffic(ctx, true).data;
  const { size = "M", net } = ctx.keep;
  // the map's input: a new one only when what it draws changes (the answers keep their identity while unchanged)
  const input = useMemo(() => (core?.rt ? {
    v: valuesOf(core, "proxy"), dashPort: valuesOf(core, "dashboard").port ?? null, live: core.live, rt: core.rt, harn: core.harn,
    servers: core.settings.local_servers.filter((s: Any) => installedPrograms(core).has(s.id)), size: { ...SIZES[size], ...(net ? { net } : {}) },
  } : null), [core, size, net]);
  if (!input || !core) return <div className="skeleton" />;
  const here = installedPrograms(core);
  const absent = leftOut(core.rt.programs.filter((p: Any) => !here.has(p.id)).map((p: Any) => p.name));
  return (
    <>
      <div className="border-b border-line p-4">
        <NetMap input={input} traffic={traffic} fly={ctx.keep.fly ?? true} onGo={ctx.goTo} onNet={(w) => ctx.setKeep({ net: w ?? undefined })} />
      </div>
      <div className="[&_[role=row]]:min-h-8">
        <Head template={TEMPLATE} titles={["", "Program", "Kind", "State", "Address", "Place", "Version", "Since", ""]} />
        {core.rt.lucidia.map((p: Any) => <ProgramRow key={`lucidia:${p.id}`} p={p} own ctx={ctx} />)}
        {core.rt.programs.filter((p: Any) => here.has(p.id)).map((p: Any) => <ProgramRow key={`program:${p.id}`} p={p} own={false} ctx={ctx} />)}
        {absent && <p className="m-0 px-4 py-2 text-meta text-fog" title="Read at each refresh: a program installed or started later appears by itself">{absent}</p>}
      </div>
    </>
  );
}

function addresses(p: Any, own: boolean) {
  if (own) {
    return p.ports.map((q: Any) => {
      const addr = `${q.binds[0] ?? "127.0.0.1"}:${q.port}`;
      return <Chip key={q.port} title={addr} state={!q.open ? "inactive" : exposedAddr(addr) ? "problem" : "active"}>{p.ports.length > 1 && <b className="font-sans font-semibold text-fog">{q.what}</b>}{addr}</Chip>;
    });
  }
  const addr = `${p.binds[0] ?? "127.0.0.1"}:${p.port}`;
  return <Chip state={p.state === "stopped" ? "inactive" : exposedAddr(addr) && p.binds.length ? "problem" : "active"}>{addr}</Chip>;
}

function ProgramRow({ p, own, ctx }: { p: Any; own: boolean; ctx: Ctx }) {
  const key = `${own ? "lucidia" : "program"}:${p.id}`;
  const state = programState(p, own);
  return (
    <Row k={key} template={TEMPLATE} selected={ctx.selected === key} onPick={ctx.pick} state={state}
      title={`${own ? `LucidIA ${p.name}` : p.name}: click for its ports, its command line${own ? ", its settings and its log" : ""}`}>
      <Dot state={state} />
      <span className="flex items-center gap-2 truncate font-semibold">{!own && <Logo id={p.id} />}{own ? `LucidIA ${p.name}` : p.name}</span>
      <span className="truncate text-dense text-fog">{KIND[own ? "lucidia" : p.kind] ?? p.kind}</span>
      <span className={state === "problem" ? "truncate text-dense text-check" : "truncate text-dense text-fog"}>{p.state}</span>
      <span className="flex flex-wrap gap-1 overflow-hidden">{addresses(p, own)}</span>
      <span className="truncate text-dense text-fog" title={placeTip(p.where)}>{p.where ? placeWord(p.where) : NONE}</span>
      <span className="truncate font-mono text-dense text-fog">{p.version ?? ""}</span>
      <span className="truncate text-dense text-fog" title={p.since ? when(p.since) : ""}>{p.since ? ago(p.since) : ""}</span>
      {own ? <ServiceActions p={p} ctx={ctx} /> : <span />}
    </Row>
  );
}

function ServiceActions({ p, ctx }: { p: Any; ctx: Ctx }) {
  const runs = RUNNING.includes(p.state);
  const b = (icon: React.ReactNode, action: string, label: string, disabled = false) => (
    <button type="button" title={label} aria-label={`${label} ${p.name}`} disabled={disabled || ctx.busy} onClick={() => serviceAction(ctx, p.id, action)}
      className="grid h-7 w-7 cursor-pointer place-items-center rounded-sm border border-transparent text-fog hover:border-line hover:text-paper disabled:cursor-default disabled:opacity-30">{icon}</button>
  );
  return (
    <span className="flex justify-end gap-1">
      {!runs && b(<Play size={13} />, "start", "Start")}
      {b(<RotateCw size={13} />, "restart", "Restart", !runs)}
      {runs && b(<Square size={12} />, "stop", "Stop", p.id === "dashboard")}
    </span>
  );
}

async function serviceAction(ctx: Ctx, name: string, action: string) {
  if (name === "proxy" && action !== "start"
    && !confirm(`${action === "stop" ? "Stop" : "Restart"} the proxy? Harnesses routed through it lose their connection${action === "stop" ? " until it starts again" : " for a moment"}.`)) return;
  ctx.setBusy(true);
  try {
    const answer = await send<Any>("POST", `/api/services/${name}/${action}`, undefined, "service");
    if (answer?.restarting === "dashboard") {
      if (!(await follow(answer))) ctx.setError(name, "not back after 30 s: dashboard.log");
      return;
    }
    ctx.setError(name, null);
  } catch (e) {
    ctx.setError(name, `${action}: ${(e as Error).message}`);
    ctx.pick(`lucidia:${name}`);
  } finally {
    ctx.setBusy(false);
    await ctx.sys.refresh(["core"]);
  }
}

export function programInspector(ctx: Ctx, key: string) {
  const [where, id] = key.split(":");
  const own = where === "lucidia";
  const p = (own ? ctx.sys.core?.rt?.lucidia : ctx.sys.core?.rt?.programs)?.find((x: Any) => x.id === id);
  if (!p) return null;
  const cmd: string[] = p.where?.command ?? [];
  const svc = serviceOf(ctx.sys.core, p.id);
  const ports = own ? p.ports : [{ what: p.name, port: p.port, binds: p.binds, open: p.state !== "stopped" }];
  return {
    title: <span className="inline-flex items-center gap-2">{!own && <Logo id={p.id} className="h-5 w-5" />}{own ? `LucidIA ${p.name}` : p.name}</span>,
    body: (
      <>
        <Fields items={[
          ["State", <span className="inline-flex items-center gap-2"><Dot state={programState(p, own)} />{p.state}</span>],
          ["Program", p.program], ["Kind", p.kind], ["Version", p.version && <span className="font-mono">{p.version}</span>],
          ["Place", p.where && placeWord(p.where)], ["How", p.where?.how], ["Pid", p.where?.pid ?? p.pid], ["User", p.where?.user],
          ["Container IP", p.where?.forwarded?.ip], ["Found by", p.where?.found_by],
          ["Since", p.since && when(p.since)], ["Health", p.health && <span className="font-mono">{p.health}</span>], ["Note", p.note],
        ]} />
        <SectionTitle count={int(ports.length)}>Ports</SectionTitle>
        <ul>{ports.map((q: Any) => (
          <li key={q.port} className="flex items-center gap-2 border-b border-line py-1 text-dense"><Dot state={q.open ? "active" : "inactive"} />{q.what}
            <span className="font-mono text-fog">{(q.binds ?? [])[0] ?? "127.0.0.1"}:{q.port}</span></li>
        ))}</ul>
        {cmd.length > 0 && <>
          <SectionTitle>Command</SectionTitle>
          <div className="code my-2">{commandLines(cmd).map((l, n) => <div key={n} className="line"><span className="ln">{n + 1}</span><span className="lt">{l}</span></div>)}</div>
        </>}
        {ctx.errors[p.id] && <p className="text-dense text-off">{ctx.errors[p.id]}</p>}
        {own ? <>
          {Object.keys(svc?.saved ?? {}).length
            ? <DataReader entries={ctx.sys.data?.entries} id="kept:services.json" label="Declared in" meta="services.json" title="Its settings as saved, the ones that differ from the defaults"
              lines={(text) => Object.keys(svc.saved).flatMap((k) => linesWith(`"${k}"`)(text))} />
            : <Absent label="Declared in" why="every setting at its default: in no file" />}
          <DataReader entries={ctx.sys.data?.entries} id={`kept:${LOGS[p.id]}`} label="Content of its files" meta={`its log · ${LOGS[p.id]}`} title="Its log, read from its end" />
        </> : <Absent label="Declared in" why="runs apart from LucidIA: Stack shows its files" />}
      </>
    ),
  };
}

export const runningCount = (ctx: Ctx): [string, boolean] => {
  const rt = ctx.sys.core?.rt;
  const here = installedPrograms(ctx.sys.core);
  const all = [...(rt?.lucidia ?? []), ...(rt?.programs ?? []).filter((p: Any) => here.has(p.id))];
  const own = new Set(rt?.lucidia ?? []);
  return [`${all.filter((p: Any) => p.state === "running").length}/${all.length}`, all.some((p: Any) => programState(p, own.has(p)) === "problem")];
};
