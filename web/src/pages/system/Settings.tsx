// System › Settings: the ports and options of the proxy, the collector and the dashboard. The proxy's fields in the
// groups of the map: forward, each listener (its switch, its ports, where its program runs), the reverse interface,
// mitmweb, recording; the other services, one group each. Saved, or saved and restarted with them.
import { useState } from "react";
import { Absent } from "@/components/Reader";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dot } from "@/components/ui/marks";
import { ApiError, send } from "@/lib/api";
import { NONE } from "@/lib/format";
import { Fields } from "@/shell/Shell";
import { RUNNING } from "./netmap";
import { DataReader, Group, Head, PathValue, Row, SubHead, follow, linesWith, type Any } from "./parts";
import type { Ctx } from "./SystemPage";

const TEMPLATE = "16px minmax(180px,1.4fr) minmax(160px,1.4fr) minmax(90px,0.8fr) minmax(140px,1.2fr)";
const UNIT: Record<string, string> = { seconds: "s", days: "d" };
const shownValue = (v: unknown) => (v === true ? "on" : v === false ? "off" : v === "" || v == null ? NONE : String(v));
function warning(f: Any, value: unknown) {
  if (f.type === "host" && !["127.0.0.1", "::1", "localhost"].includes(String(value).trim())) return "open to the network";
  if (f.key === "save" && value === true) return "unredacted";
  return "";
}

function settingGroups(svc: Any, servers: Any[]): [string | null, Any[]][] {
  if (svc.name !== "proxy") return [[null, svc.fields]];
  const byKey: Record<string, Any> = Object.fromEntries(svc.fields.map((f: Any) => [f.key, f]));
  const take = (keys: string[]) => keys.map((k) => byKey[k]).filter(Boolean);
  const out: [string | null, Any[]][] = [["forward", take(["forward_enabled", "forward_port"])],
    ...servers.map((s) => [s.name, take([s.enabled_key, s.port_key, s.host_key, s.target_key, s.secret_key])] as [string, Any[]]),
    ["reverse interface", take(["reverse_host"])], ["mitmweb", take(["web", "web_port"])], ["recording", take(["save"])]];
  const placed = new Set(out.flatMap(([, fs]) => fs.map((f) => f.key)));
  const rest = svc.fields.filter((f: Any) => !placed.has(f.key));
  return rest.length ? [...out, ["other", rest]] : out;
}

export function SettingsBody({ ctx }: { ctx: Ctx }) {
  const settings = ctx.sys.core?.settings;
  if (!settings) return <div className="skeleton" />;
  return (
    <>
      {settings.services.map((svc: Any) => <Service key={`${svc.name}:${JSON.stringify(svc.fields.map((f: Any) => f.value))}`} svc={svc} ctx={ctx} />)}
      <div className="px-4 py-8 text-fog">File {settings.file && <PathValue path={settings.file} />}</div>
    </>
  );
}

const startOf = (svc: Any): Record<string, Any> => Object.fromEntries(svc.fields.filter((f: Any) => f.type !== "secret").map((f: Any) => [f.key, f.type === "bool" ? !!f.value : String(f.value ?? "")]));

function Service({ svc, ctx }: { svc: Any; ctx: Ctx }) {
  const [values, setValues] = useState<Record<string, Any>>(() => startOf(svc));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const state = RUNNING.includes(svc.status?.state) ? "active" : "problem";
  const submit = async (apply: boolean) => {
    if (apply && svc.name === "proxy" && svc.status?.state !== "stopped" && !confirm("Restart the proxy? Harnesses routed through it lose their connection for a moment.")) return;
    setBusy(true);
    setNote({ ok: true, text: apply ? "saving, restarting" : "saving" });
    const sent = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, typeof v === "string" ? v.trim() : v]));
    try {
      const r = await send<Any>("PUT", `/api/settings/services/${svc.name}`, { values: sent, apply }, "service");
      if (r?.restarting === "dashboard") { if (!(await follow(r))) setNote({ ok: false, text: "not back after 30 s: dashboard.log" }); return; }
      setErrors({});
      setNote(null);
    } catch (e) {
      setErrors(((e as ApiError).body?.errors as Record<string, string>) ?? {});
      setNote({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
    await ctx.sys.refresh(["core"]);
  };
  const defaults = () => setValues(Object.fromEntries(svc.fields.filter((f: Any) => f.type !== "secret").map((f: Any) => [f.key, f.type === "bool" ? !!f.default : String(f.default ?? "")])));
  const field = (f: Any) => {
    const key = `setting:${svc.name}:${f.key}`;
    const id = `f-${svc.name}-${f.key}`;
    const warn = errors[f.key] || warning(f, f.value) || (f.type === "secret" && !f.set ? "not set" : "");
    const changed = f.type !== "secret" && String(f.value) !== String(f.default);
    const number = ["port", "seconds", "days"].includes(f.type);
    const input = f.type === "bool"
      ? <input id={id} type="checkbox" checked={!!values[f.key]} onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.checked }))} aria-label={f.label} className="h-4 w-4" />
      : f.type === "secret"
        ? <Input id={id} type="password" autoComplete="off" aria-label={f.label} placeholder={f.set ? "set" : "not set"} onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))} />
        : <Input id={id} spellCheck={false} aria-label={f.label} invalid={!!errors[f.key]} value={values[f.key] ?? ""} onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
          {...(number ? { type: "number", min: f.type === "port" ? 1 : f.min ?? 0, max: f.type === "port" ? 65535 : f.max ?? undefined, step: f.type === "seconds" ? 0.5 : 1 } : {})} />;
    return (
      <Row key={key} k={key} template={TEMPLATE} selected={ctx.selected === key} onPick={ctx.pick} state={errors[f.key] || warning(f, f.value) ? "problem" : null}
        title={`${f.label}: click for what it does and the file it is saved in`}>
        <span className="text-meta text-lucid" title={changed ? `default ${shownValue(f.default)}` : ""}>{changed ? "●" : ""}</span>
        <label htmlFor={id} className="truncate font-semibold" title={f.label}>{f.label}</label>
        <span className="inline-flex items-center gap-2">{input}{UNIT[f.type] && <span className="text-fog">{UNIT[f.type]}</span>}</span>
        <span className="truncate font-mono text-dense text-fog" title="default">{f.type === "secret" ? "" : shownValue(f.default)}</span>
        <span className={errors[f.key] ? "truncate text-dense text-off" : "truncate text-dense text-check"}>{warn}</span>
      </Row>
    );
  };
  return (
    <Group title={<span className="inline-flex items-center gap-2"><Dot state={state} />{svc.name}</span>}
      end={<>
        {note && <span className={note.ok ? "text-fog" : "text-off"}>{note.text}</span>}
        <span className="text-fog">{svc.status?.state ?? ""}</span>
        <Button size="small" disabled={busy} onClick={defaults} title="Put the default values back in the fields (then save)">Defaults</Button>
        <Button size="small" disabled={busy} onClick={() => submit(false)} title={`Keep these values for the next start of the ${svc.name}`}>Save</Button>
        <Button size="small" variant="primary" disabled={busy} onClick={() => submit(true)}
          title={svc.name === "dashboard" ? "Keep these values and restart these pages with them" : `Keep these values and restart the ${svc.name} now`}>
          {svc.name === "dashboard" ? "Save, reload" : "Save, restart"}
        </Button>
      </>}>
      <Head template={TEMPLATE} titles={["", "Setting", "Value", "Default", ""]} />
      {settingGroups(svc, ctx.sys.core?.settings.local_servers ?? []).map(([name, fs]) => !fs.length ? null : name
        ? <div key={name} className="[&>[role=row]]:pl-[52px]"><SubHead>{name}</SubHead>{fs.map(field)}</div>
        : <div key="all">{fs.map(field)}</div>)}
    </Group>
  );
}

export function settingInspector(ctx: Ctx, key: string) {
  const [, name, fieldKey] = key.split(":");
  const svc = ctx.sys.core?.settings?.services.find((s: Any) => s.name === name);
  const f = svc?.fields.find((x: Any) => x.key === fieldKey);
  if (!f) return null;
  const saved = Object.hasOwn(svc.saved ?? {}, f.key);
  return {
    title: f.label,
    body: (
      <>
        {f.help && <p className="mb-4 text-dense/[1.55]">{f.help}</p>}
        <Fields items={[["Service", svc.name], ["Key", <span className="font-mono">{f.key}</span>], ["Type", f.type],
          ["Value", f.type === "secret" ? (f.set ? "set" : "not set") : <span className="font-mono">{shownValue(f.value)}</span>],
          ["Default", f.type === "secret" ? null : <span className="font-mono">{shownValue(f.default)}</span>],
          ["Saved", saved ? "in the file" : "default"], ["Range", f.min != null ? `${f.min} – ${f.max}` : null]]} />
        {f.type === "secret" ? <Absent label="Declared in" why="secrets.json: never shown" />
          : saved ? <DataReader entries={ctx.sys.data?.entries} id="kept:services.json" label="Declared in" meta="services.json" title="The file it is saved in, its line highlighted" lines={linesWith(`"${f.key}"`)} />
            : <Absent label="Declared in" why="its default: in no file" />}
      </>
    ),
  };
}

export const settingsCount = (ctx: Ctx): [string, boolean] => {
  const services = ctx.sys.core?.settings?.services ?? [];
  return [String(services.length), services.some((s: Any) => (s.exposed ?? []).length)];
};
