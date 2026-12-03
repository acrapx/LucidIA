// System › Data: every file of the data folder (the database table by table), what LucidIA reads and writes outside
// it: how big, how sensitive, how long kept; the retention, a backup, the purges.
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Bar, Chip } from "@/components/ui/marks";
import { ApiError, send } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ago, int, size, when } from "@/lib/format";
import { Fields, SectionTitle } from "@/shell/Shell";
import { DataReader, Group, Head, PathValue, Row, serviceOf, sumBytes, valuesOf, type Any } from "./parts";
import type { Ctx } from "./SystemPage";

const ICON: Record<string, string> = { database: "⛁", folder: "▤", file: "▫", log: "≡", runtime: "◦", logs: "≡" };
const PLACES: [string, string][] = [["kept", "Data folder"], ["reads", "Read by LucidIA"], ["writes", "Written by LucidIA"]];
const TEMPLATE = "16px minmax(150px,1.4fr) minmax(100px,2fr) 80px 48px 88px minmax(88px,1fr) 96px";
const SENS: Record<string, string> = { credentials: "border-off text-off bg-off/10", content: "border-check text-check", settings: "border-lucid/50 text-lucid" };

export function Sensitivity({ s }: { s: string }) {
  return <span className={cn("inline-block rounded-full border border-line px-2 text-meta leading-5 whitespace-nowrap text-fog", SENS[s])}>{s}</span>;
}

export function DataTools({ ctx }: { ctx: Ctx }) {
  const data = ctx.sys.data;
  const [days, setDays] = useState(String(data?.keep_days ?? 30));
  const [bad, setBad] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const saveRetention = async () => {
    const runs = serviceOf(ctx.sys.core, "collector")?.status?.state === "running";
    setBusy(true);
    try {
      await send("PUT", "/api/settings/services/collector", { values: { ...valuesOf(ctx.sys.core, "collector"), keep_days: Number(days) }, apply: runs }, "service");
      setBad(null);
      await ctx.sys.refresh(["data", "core"]);
    } catch (e) { setBad(((e as ApiError).body?.errors as Record<string, string> | undefined)?.keep_days ?? (e as Error).message); }
    setBusy(false);
  };
  const backup = async () => {
    setBusy(true);
    try {
      const r = await send<Any>("POST", "/api/data/backup", undefined, "backup");
      ctx.show({ title: "Backup", body: <Fields items={[["File", <PathValue path={r.path} />], ["Size", size(r.bytes)]]} /> });
      await ctx.sys.refresh(["data"]);
    } catch (e) { ctx.show({ title: "Backup", body: <p className="text-off">{(e as Error).message}</p> }); }
    setBusy(false);
  };
  return (
    <>
      <span className="text-fog">Folder</span>{data && <PathValue path={data.dir} />}
      <span className="flex-1" />
      <label className="inline-flex items-center gap-2 whitespace-nowrap">
        <span className="text-fog">Raw content</span>
        <Input className="w-[72px]" type="number" min={0} max={3650} step={1} value={days} onChange={(e) => setDays(e.target.value)} invalid={!!bad}
          title={bad ?? "Days the bodies of the calls and the log entries are kept; counts, tokens and costs stay. 0: forever"} aria-label="Days the raw content is kept" />
        <span className="text-fog">days</span>
      </label>
      <Button size="small" disabled={busy} onClick={saveRetention} title="Save the retention (the collector restarts with it if it runs)">Save</Button>
      <Button disabled={busy} onClick={backup} title="Copy the database into snapshots/ of the data folder: one consistent file, readable by you only">
        {busy ? "Copying…" : "Back up the database"}
      </Button>
    </>
  );
}

export function DataBody({ ctx }: { ctx: Ctx }) {
  const data = ctx.sys.data;
  if (!data) return <><div className="skeleton" /><div className="skeleton" /></>;
  return (
    <>
      {PLACES.map(([place, name]) => {
        const list = data.entries.filter((e: Any) => e.place === place);
        if (!list.length) return null;
        return (
          <Group key={place} title={<>{name} <span className="text-dense font-normal text-fog">{int(list.length)} · {size(sumBytes(list))}</span></>}>
            <Head template={TEMPLATE} titles={["", "Name", "Holds", "#Size", "#Files", "Written", "Kept", "Sensitivity"]} />
            {list.map((e: Any) => (
              <Row key={e.id} k={e.id} template={TEMPLATE} selected={ctx.selected === e.id} onPick={ctx.pick}
                title={`${e.name}: click for its path${e.actions.includes("read") ? ", its content" : ""}${e.tables.length ? ", its tables" : ""}${e.actions.includes("purge") ? ", backup and purge" : ""}`}>
                <span className="text-center text-fog" title={e.kind} aria-hidden>{ICON[e.kind] ?? "▫"}</span>
                <span className="truncate font-semibold" title={e.path}>{e.name}{e.state === "written" && <span className="text-meta text-lucid"> ●</span>}</span>
                <span className="truncate text-dense text-fog" title={e.holds}>{e.holds}</span>
                <span className="text-right text-dense">{size(e.bytes)}</span>
                <span className="text-right text-dense text-fog">{e.files == null ? "" : int(e.files)}</span>
                <span className="truncate text-dense text-fog" title={e.modified ? when(e.modified) : ""}>{e.modified ? ago(e.modified) : ""}</span>
                <span className="truncate text-dense text-fog">{e.keep}</span>
                <span><Sensitivity s={e.sensitivity} /></span>
              </Row>
            ))}
          </Group>
        );
      })}
    </>
  );
}

/** the purges of a database: one store at a time (/api/database/clear), what each deletes, counted */
function purges(e: Any, db: Any): [string, string, string][] {
  if (e.name === "lucidia.sqlite" && db) {
    return [["data", `Delete the captured data: ${int(db.calls)} calls, ${int(db.events)} events, ${int(db.raw_flows)} bodies`, "Captured data"],
      ["kept", `Delete the results kept: ${Object.entries(db.kept).map(([k, n]) => `${n} ${k}`).join(", ")}`, "Kept results"]];
  }
  if (e.name === "labels.sqlite" && db) return [["rules", `Delete every rule: ${Object.entries(db.rules).map(([k, n]) => `${n} ${k}`).join(", ")}`, "Rules"]];
  return [];
}

function DataActions({ e, ctx }: { e: Any; ctx: Ctx }) {
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const open = async () => {
    try { const r = await send<Any>("POST", "/api/data/open", { id: e.id }, "open"); setResult({ ok: true, text: String(r.with) }); } catch (x) { setResult({ ok: false, text: (x as Error).message }); }
  };
  const purge = async (target: string, question: string) => {
    if (!confirm(`${question}?`)) return;
    try {
      const r = await send<Any>("POST", `/api/database/clear?target=${target}`, undefined, "clear");
      setResult({ ok: true, text: `${size(r.size_before)} → ${size(r.size_after)}` });
      await ctx.sys.refresh(["data", "rules"]);
    } catch (x) { setResult({ ok: false, text: (x as Error).message }); }
  };
  const danger = e.actions.includes("purge") ? purges(e, ctx.sys.db) : [];
  return (
    <>
      {e.actions.includes("open") && <div className="mt-3 mb-4 flex gap-2">
        <Button onClick={open} title="Open it on this machine: a folder in the file manager, a file in the text editor">Open</Button>
      </div>}
      {result && <p className={result.ok ? "text-dense text-fog" : "text-dense text-off"}>{result.text}</p>}
      {e.actions.includes("read") && <DataReader entries={ctx.sys.data?.entries} id={e.id} label="Content of its files" />}
      {danger.length > 0 && (
        <div className="mt-6 border-t border-off pt-3">
          <SectionTitle>Purge</SectionTitle>
          <div className="flex flex-wrap gap-2">{danger.map(([target, question, label]) => (
            <Button key={target} variant="danger" title={question} onClick={() => purge(target, question)}>{label}</Button>
          ))}</div>
        </div>
      )}
    </>
  );
}

export function dataInspector(ctx: Ctx, key: string) {
  const e = ctx.sys.data?.entries.find((x: Any) => x.id === key);
  if (!e) return null;
  const total = Math.max(1, ...e.tables.map((t: Any) => t.bytes || 0));
  return {
    title: <span><span className="text-fog">{ICON[e.kind] ?? "▫"}</span> {e.name}</span>,
    body: (
      <>
        <Fields items={[
          ["Path", <PathValue path={e.path} />], ["Holds", e.holds], ["Kind", e.kind], ["Size", size(e.bytes)], ["Files", e.files == null ? null : int(e.files)],
          ["Written", e.modified && when(e.modified)], ["Kept", e.keep], ["Sensitivity", <Sensitivity s={e.sensitivity} />],
          ["Harness", e.owner], ["Now", e.state && (e.state === "written" ? <span className="text-meta text-lucid">LucidIA's values in it</span> : "clean")],
        ]} />
        {e.keys.length > 0 && <>
          <SectionTitle count={int(e.keys.length)}>Keys</SectionTitle>
          <div className="mb-4 flex flex-wrap gap-1">{e.keys.map((k: string) => <Chip key={k}>{k}</Chip>)}</div>
        </>}
        {e.tables.length > 0 && <>
          <SectionTitle count={int(e.tables.length)}>Tables</SectionTitle>
          <ul className="mb-4">{e.tables.map((t: Any) => (
            <li key={t.name} className="grid grid-cols-[minmax(0,1fr)_72px_80px] items-center gap-x-3 gap-y-1 border-b border-line py-2 text-dense">
              <span><span className="font-mono">{t.name}</span> <span className="text-fog">{t.holds}</span>
                {t.raw && <Chip className="ml-1" title="retention">{ctx.sys.data.keep_days || "∞"} d</Chip>}</span>
              <span className="text-right text-fog">{int(t.rows)}</span><span className="text-right">{size(t.bytes)}</span>
              <Bar value={(t.bytes || 0) / total} className="col-span-3" />
            </li>
          ))}</ul>
        </>}
        <DataActions e={e} ctx={ctx} />
      </>
    ),
  };
}

export const dataCount = (ctx: Ctx): [string, boolean] => [ctx.sys.data ? size(sumBytes(ctx.sys.data.entries.filter((e: Any) => e.place === "kept"))) : "", false];
