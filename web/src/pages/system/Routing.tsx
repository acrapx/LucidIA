// System › Routing: each harness × each way to its model (to its provider, then through each program, each one direct
// or through LucidIA), and the proxy's listeners as switches.
import { Logo, Chip, Dot, Switch } from "@/components/ui/marks";
import { Select } from "@/components/ui/input";
import { send } from "@/lib/api";
import { cn } from "@/lib/cn";
import { int, when } from "@/lib/format";
import { Fields } from "@/shell/Shell";
import { CONN_STATE, RUNNING, exposedAddr, isGateway, listenAddr, listenerRows, wayParts, type ListenerRow } from "./netmap";
import { DataReader, Group, Head, PathValue, Row, installedClients, installedPrograms, leftOut, valuesOf, type Any } from "./parts";
import type { Ctx } from "./SystemPage";

type Way = { path: string; seen: boolean; program?: Any };
const LT = "48px minmax(140px,1fr) minmax(160px,1.2fr) minmax(160px,1.2fr) 96px";

const proxyRuns = (ctx: Ctx) => RUNNING.includes(ctx.sys.core?.live?.proxy);
const progOf = (ctx: Ctx, id: string) => ctx.sys.core?.rt?.programs?.find((p: Any) => p.id === id);
const target = (c: Any) => { const [via] = wayParts(c.path ?? "direct"); return (c.gateways ?? []).find((g: Any) => g.id === via); };
function cannot(ctx: Ctx, c: Any) {
  if (c.state === "connected" && !proxyRuns(ctx)) return "proxy not running";
  const g = target(c), p = g && progOf(ctx, g.id);
  return p && p.state !== "running" ? `${g.name} ${p.state}` : "";
}
export const harnessState = (ctx: Ctx, c: Any) => (cannot(ctx, c) ? "problem" : CONN_STATE[c.state] ?? "problem");
function modelFor(ctx: Ctx, c: Any, program: Any) {
  const known = ctx.sys.core?.live?.models?.[program.id] ?? [];
  const [r] = c.path ? wayParts(c.path) : [];
  for (const m of [r === program.id ? c.model : null, c.route === program.id ? c.picked : null]) if (m) return m;
  return program.kind === "server" ? known[0] ?? null : null;
}
function unavailable(ctx: Ctx, c: Any, way: Way) {
  if (c.state === "not installed") return "not installed";
  const g = way.program && (c.gateways ?? []).find((x: Any) => x.id === way.program.id);
  if (way.program && !g) return "not offered";
  if (g && !g.supported) return g.why;
  if (g && way.seen && !g.listener) return `${g.name} listener off`;
  if (!g && way.seen && ctx.sys.core?.live?.forward === false) return "forward listener off";
  if (g?.needs_model && !modelFor(ctx, c, g)) return `${g.name}: no model`;
  return "";
}

async function route(ctx: Ctx, c: Any, path: string, model: string | null) {
  ctx.setBusy(true);
  try { await send("POST", `/api/connections/${c.id}/route`, { path, model }, "service"); ctx.setError(c.id, null); } catch (e) { ctx.setError(c.id, (e as Error).message); }
  ctx.setBusy(false);
  await ctx.sys.refresh(["core"]);
}

export function RoutingBody({ ctx }: { ctx: Ctx }) {
  const live = ctx.sys.core?.live;
  if (!live) return <div className="skeleton" />;
  // only what is on this machine: its harnesses, the programs behind the listeners found here (parts.tsx)
  const clients = installedClients(ctx.sys.core);
  const here = installedPrograms(ctx.sys.core);
  const all = [...new Map((live.clients ?? []).flatMap((c: Any) => c.gateways ?? []).map((g: Any) => [g.id, g])).values()] as Any[];
  const programs = all.filter((p) => here.has(p.id));
  const columns: { name: string; program?: Any; ways: Way[] }[] = [{ name: "Provider", ways: [{ path: "direct", seen: false }, { path: "lucidia", seen: true }] },
    ...programs.map((p) => ({ name: p.name, program: p, ways: [{ path: p.id, seen: false, program: p }, { path: `${p.id}+lucidia`, seen: true, program: p }] }))];
  const listeners = listenerRows(ctx.sys.core!.settings.local_servers).filter((r) => r.id === "forward" || here.has(r.id));
  const absent = leftOut([...(live.clients ?? []).filter((c: Any) => c.state === "not installed").map((c: Any) => c.name),
    ...ctx.sys.core!.settings.local_servers.filter((s: Any) => !here.has(s.id)).map((s: Any) => s.name)]);
  return (
    <>
      <Group title={<>Harnesses <span className="text-dense font-normal text-fog">{int(clients.length)}</span></>}>
        <div className="overflow-x-auto pb-4">
          <table className="w-full border-collapse text-dense">
            <thead>
              <tr>
                <th /><th />
                {columns.map((col) => <th key={col.name} colSpan={2} className="border-l border-line px-3 pt-2 text-center whitespace-nowrap">
                  <span className="inline-flex items-center gap-2">{col.program && <Logo id={col.program.id} />}{col.name}</span></th>)}
                <th />
              </tr>
              <tr className="text-meta text-fog [&>th]:border-b [&>th]:border-line [&>th]:px-3 [&>th]:py-2 [&>th]:font-semibold">
                <th className="text-left">Harness</th><th className="text-left">State</th>
                {columns.flatMap((col) => col.ways.map((w, i) => <th key={`${col.name}:${w.path}`} className={cn("text-center", !i && "border-l border-line")}>
                  {w.seen ? <span className="text-lucid" title="LucidIA">◉ LucidIA</span> : "direct"}</th>))}
                <th className="text-left">Model</th>
              </tr>
            </thead>
            <tbody>{clients.map((c: Any) => <HarnessRow key={c.id} c={c} columns={columns} ctx={ctx} />)}</tbody>
          </table>
          {absent && <p className="m-0 px-3 pt-3 text-meta text-fog" title="Read at each refresh: a harness or a program installed later appears by itself">{absent}</p>}
        </div>
      </Group>
      <Group title="Listeners" end={<>{ctx.notes.switch && <span className="text-fog">{ctx.notes.switch}</span>}{ctx.errors.switch && <span className="text-off">{ctx.errors.switch}</span>}</>}>
        <Head template={LT} titles={["", "Listener", "Listens on", "Sends to", "Proxy"]} />
        {listeners.map((r) => <ListenerLine key={r.id} r={r} ctx={ctx} />)}
      </Group>
    </>
  );
}

function HarnessRow({ c, columns, ctx }: { c: Any; columns: { name: string; program?: Any; ways: Way[] }[]; ctx: Ctx }) {
  const key = `harness:${c.id}`;
  const state = harnessState(ctx, c);
  const path = c.path ?? "direct";
  const program = target(c);
  const live = ctx.sys.core!.live;
  const cell = (w: Way, first: boolean) => {
    const why = unavailable(ctx, c, w);
    const on = path === w.path;
    const flow = [c.name, w.seen ? "LucidIA" : null, w.program ? w.program.name : null, w.program?.kind === "server" ? null : "provider"].filter(Boolean).join(" → ");
    const tip = why ? `Not possible: ${why}` : on ? `Its way now: ${flow}` : `Click: send ${c.name}'s calls ${flow.slice(c.name.length + 3) ? `through ${flow}` : ""}`
      + (w.seen ? " (LucidIA sees each call)" : " (LucidIA does not see them)");
    const want = c.want === w.path && c.want !== path;
    return (
      <td key={w.path} className={cn("border-b border-line px-3 py-2 text-center", first && "border-l")}>
        <button type="button" disabled={!!why || ctx.busy} title={tip} aria-label={`${c.name}: ${w.path}`} aria-pressed={on}
          onClick={() => route(ctx, c, w.path, w.program ? modelFor(ctx, c, (c.gateways ?? []).find((g: Any) => g.id === w.program.id)) : null)}
          className={cn("relative h-6 w-6 cursor-pointer rounded-full border-[1.5px] border-fog hover:enabled:border-lucid disabled:cursor-default disabled:border-line",
            on && "border-lucid after:absolute after:inset-1 after:rounded-full after:bg-lucid", on && state === "problem" && "border-check after:bg-check",
            want && "border-dashed border-lucid")}>
          {why && <span className="absolute inset-0 grid place-items-center text-line">–</span>}
        </button>
      </td>
    );
  };
  let model = <span className="text-fog">{c.model ?? ""}</span>;
  if (program?.picks_model && c.state !== "not installed") {
    const choices = [...new Set([...(live.models?.[program.id] ?? []), ...(c.model ? [c.model] : [])])] as string[];
    model = (
      <Select disabled={ctx.busy} value={c.model ?? ""} title={`The model ${c.name} asks ${program.name} for`} aria-label={`Model of ${c.name}`}
        onChange={(e) => route(ctx, c, path, e.target.value || null)}>
        {program.kind !== "server" && <option value="">its own</option>}
        {choices.map((m) => <option key={m} value={m}>{m}</option>)}
      </Select>
    );
  }
  return (
    <tr tabIndex={0} data-key={key} aria-selected={ctx.selected === key} title={`${c.name}: click for its file, its way and its log`}
      onClick={(e) => { if (!(e.target as HTMLElement).closest("button, select")) ctx.pick(key); }}
      className={cn("cursor-pointer hover:bg-slate aria-selected:bg-ridge aria-selected:shadow-[inset_2px_0_var(--color-lucid)]", state === "problem" && "bg-check/[0.08]")}>
      <td className="border-b border-line px-3 py-2 text-left"><span className="inline-flex items-center gap-2 font-semibold"><Logo id={c.id} />{c.name}</span></td>
      <td className="border-b border-line px-3 py-2 text-left"><span className="inline-flex items-center gap-2"><Dot state={state} />
        <span className={state === "problem" ? "text-check" : "text-fog"}>{cannot(ctx, c) || c.state}</span></span></td>
      {columns.flatMap((col) => col.ways.map((w, i) => cell(w, i === 0)))}
      <td className="border-b border-line px-3 py-2 text-left">{model}</td>
    </tr>
  );
}

function ListenerLine({ r, ctx }: { r: ListenerRow; ctx: Ctx }) {
  const v = valuesOf(ctx.sys.core, "proxy");
  const live = ctx.sys.core!.live;
  const on = v[r.key] !== false;
  const open = live?.listening?.[r.id];
  const addr = listenAddr(r, v, ctx.sys.core?.rt);
  const to = r.id === "forward" ? "provider APIs :443" : `${v[r.s.host_key] ?? "127.0.0.1"}:${v[r.s.target_key]}`;
  const state = !on ? "disabled" : open === undefined ? "inactive" : open ? "active" : "problem";
  const key = `listener:${r.id}`;
  return (
    <Row k={key} template={LT} selected={ctx.selected === key} onPick={ctx.pick} state={state} title={`${r.name} listener: click for where it listens and where it sends`}>
      <Switch checked={on} disabled={ctx.busy || !r.key} aria-label={`${r.name} listener`}
        title={on ? `Turn the ${r.name} listener off (the proxy restarts if it runs)` : `Turn the ${r.name} listener on (the proxy restarts if it runs)`}
        onCheckedChange={(next) => saveSwitch(ctx, r.key, next)} />
      <span className="flex items-center gap-2 truncate font-semibold">{r.s && <Logo id={r.s.id} />}{r.id === "forward" ? "forward" : `${isGateway(r.s) ? "gateway" : "reverse"} · ${r.s.name}`}</span>
      <span><Chip state={!on ? "inactive" : exposedAddr(addr) ? "problem" : "active"}>{on ? addr : "off"}</Chip></span>
      <span className="truncate font-mono text-dense text-fog">{to}</span>
      <span className="inline-flex items-center gap-2"><Dot state={state} /><span className="text-fog">{!on ? "off" : open === undefined ? "stopped" : open ? "open" : "closed"}</span></span>
    </Row>
  );
}

/** a listener's switch: the proxy's values saved with it changed; a running proxy restarts with them */
async function saveSwitch(ctx: Ctx, key: string, on: boolean) {
  const runs = proxyRuns(ctx);
  if (runs && !confirm("Restart the proxy? Harnesses routed through it lose their connection for a moment.")) return;
  ctx.setBusy(true);
  ctx.setNote("switch", runs ? "restarting the proxy" : "saving");
  try {
    await send("PUT", "/api/settings/services/proxy", { values: { ...valuesOf(ctx.sys.core, "proxy"), [key]: on }, apply: runs }, "service");
    ctx.setError("switch", null);
  } catch (e) {
    const errors = (e as { body?: { errors?: Record<string, string> } }).body?.errors;
    ctx.setError("switch", errors ? Object.values(errors).join(" ") : (e as Error).message);
  }
  ctx.setNote("switch", null);
  ctx.setBusy(false);
  await ctx.sys.refresh(["core"]);
}

export function routingInspector(ctx: Ctx, key: string) {
  const [kind, id] = key.split(":");
  const live = ctx.sys.core?.live;
  if (kind === "harness") {
    const c = live?.clients.find((x: Any) => x.id === id);
    if (!c) return null;
    const entries = ctx.sys.data?.entries;
    return {
      title: <span className="inline-flex items-center gap-2"><Logo id={c.id} className="h-5 w-5" />{c.name}</span>,
      body: (
        <>
          <Fields items={[
            ["State", <span className="inline-flex items-center gap-2"><Dot state={harnessState(ctx, c)} />{c.state}</span>],
            ["Way", <span className="font-mono">{c.path ?? "direct"}</span>],
            ["On start", c.want && c.want !== c.path ? <span className="font-mono text-check">{c.want}</span> : c.wanted ? "connected" : "left alone"],
            ["Through", c.detail], ["Cannot", cannot(ctx, c) && <span className="text-check">{cannot(ctx, c)}</span>],
            ["Model", c.model], ["File", <PathValue path={c.file} />], ["Format", c.format], ["Applies", c.applies],
            ["Credentials", (c.credentials ?? []).length ? <span className="font-mono">{c.credentials.join(", ")}</span> : null],
            ["Last call", c.last_call?.last_at ? `${when(c.last_call.last_at)} · ${int(c.last_call.calls)} calls` : null],
          ]} />
          {ctx.errors[c.id] && <p className="text-dense text-off">{ctx.errors[c.id]}</p>}
          <DataReader entries={entries} id={`writes:${c.id}`} label="Declared in" meta={String(c.file).split("/").pop()} title="The file its way is written in, read now, secrets masked, LucidIA's lines highlighted" />
          {entries?.some((e: Any) => e.id === `reads:${c.id}`) && <DataReader entries={entries} id={`reads:${c.id}`} label="Content of its files" meta="its log, as LucidIA reads it" />}
        </>
      ),
    };
  }
  if (kind === "listener") {
    const r = listenerRows(ctx.sys.core?.settings?.local_servers ?? []).find((x) => x.id === id);
    if (!r) return null;
    const v = valuesOf(ctx.sys.core, "proxy");
    const to = r.id === "forward" ? "provider APIs :443" : `${v[r.s.host_key] ?? "127.0.0.1"}:${v[r.s.target_key]}`;
    return {
      title: r.name,
      body: <Fields items={[["Listens on", <span className="font-mono">{listenAddr(r, v, ctx.sys.core?.rt)}</span>], ["Sends to", <span className="font-mono">{to}</span>],
        ["Setting", <span className="font-mono">{r.key}</span>], ["Program", r.s?.program]]} />,
    };
  }
  return null;
}

export const routingCount = (ctx: Ctx): [string, boolean] => {
  const hs = installedClients(ctx.sys.core);
  return [int(hs.length), hs.some((c: Any) => harnessState(ctx, c) === "problem")];
};
