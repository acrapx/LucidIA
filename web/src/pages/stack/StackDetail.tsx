// An element of the stack in the inspector: its fields, its rules, the models its harness configures, its paths as
// they are now, then the reader: the file that declares it, the content of its files, where it was used.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { Loading } from "@/components/Loading";
import { Absent, Browser, CopyPath, Drawer, FileView, UsesView, type FileRead, type Uses } from "@/components/Reader";
import { Dot } from "@/components/ui/marks";
import { get } from "@/lib/api";
import { int, shortPath, size, when } from "@/lib/format";
import { Fields, SectionTitle } from "@/shell/Shell";
import { harnessOf, itemQuery, kindOne, rulesOf, type Item, type Stack } from "./model";

// What the scan read beyond the common fields (install method, updates, startups...), its key in words. Shown
// elsewhere already, or internal: left out.
const DETAIL_SKIP = new Set(["client", "seen", "version_seen", "failed", "unseen", "not_in_scan", "candidates", "rules", "tokens", "chars", "blocks", "names"]);
function detailFields(i: Item): [string, string][] {
  const isPlain = (v: unknown) => typeof v !== "object" || (Array.isArray(v) && v.length > 0 && v.every((x) => typeof x !== "object"));
  return Object.entries(i.detail ?? {}).filter(([k, v]) => !DETAIL_SKIP.has(k) && v != null && v !== "" && isPlain(v))
    .map(([k, v]) => [k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()),
      typeof v === "boolean" ? (v ? "yes" : "no") : Array.isArray(v) ? v.join(", ") : String(v)]);
}

const USE_KINDS = new Set(["hook", "tool", "mcp_server", "skill", "agent", "instructions"]);
const BUILT_IN = "built into its harness";

export function StackDetail({ item: i, data, items, nameOf }: { item: Item; data: Stack; items: Item[]; nameOf: (id: string) => string }) {
  const home = data.home;
  const failed = i.detail?.seen?.failed ?? i.detail?.failed;
  const models = i.kind === "client" ? items.filter((x) => x.family === "clients" && x.kind === "model" && x.group === i.group) : [];
  const rules = rulesOf(i);
  return (
    <>
      <Fields items={[
        ["State", <span className="inline-flex items-center gap-2"><Dot state={i.state} />
          {i.state === "problem" ? <span className="text-check">{i.state_reason || i.status}</span> : i.status || i.state}</span>],
        ["Kind", kindOne(i.kind)], ["Of", nameOf(harnessOf(i))], ["Section", i.section],
        ["Version", i.version && <span className="font-mono">{i.version}</span>],
        ["On the wire", i.detail?.version_seen && <span className="font-mono text-check">{String(i.detail.version_seen)}</span>],
        ["Failed", failed ? <span className="text-check">{int(failed)}</span> : null],
        ["Value", i.detail?.description ? null : i.summary], ["Scope", i.scope], ["Layer", i.layer],
        ["Last used", i.last_used ? <span>{when(i.last_used)} <Link to="/stats" target="_blank" rel="noopener" className="text-lucid hover:underline"
          title="How much it is used: the Stats page (new tab)">Stats</Link></span> : i.detail?.unseen ? "never" : null],
        ["Found by", (i.sources ?? []).join(", ")],
        ...detailFields(i),
      ]} />
      {rules.length > 0 && <>
        <SectionTitle count={int(rules.length)}>Rules</SectionTitle>
        <ul>{rules.map((r, k) => <li key={k} className="border-b border-line py-1 font-mono text-dense">{r}</li>)}</ul>
      </>}
      {models.length > 0 && <>
        <SectionTitle count={int(models.length)}>Configured models</SectionTitle>
        <ul>{models.map((m) => (
          <li key={m.name} className="flex items-center gap-2 border-b border-line py-1 text-dense"><Dot state={m.state || "active"} />{m.name}<span className="text-fog">{m.summary}</span></li>
        ))}</ul>
      </>}
      <Paths i={i} home={home} />
      <Readers i={i} data={data} />
    </>
  );
}

type PathNow = { path: string; exists: boolean; type?: string; target?: string; bytes?: number | null; changed?: string | null };

/** the element's own paths as they are now: folder, file or link, size, when last written */
function Paths({ i, home }: { i: Item; home?: string }) {
  const scanned = (i.sources ?? []).includes("scan");
  const { data } = useQuery({
    queryKey: ["stack-paths", itemQuery(i).toString()],
    queryFn: () => get<{ paths: PathNow[] }>(`/api/stack/paths?${itemQuery(i)}`),
    enabled: scanned,
  });
  const full = (p: string) => (home ? p.replace(/^~/, home) : p);
  if (scanned && data?.paths.length) {
    return (
      <>
        <SectionTitle>Paths</SectionTitle>
        <ul className="mb-4">{data.paths.map((p) => (
          <li key={p.path} className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-2 py-1">
            <span className="font-mono text-dense [overflow-wrap:anywhere]">{shortPath(p.path, home)}</span>
            <CopyPath path={full(p.path)} />
            <span className="col-span-2 text-meta text-fog">{[
              p.exists ? (p.type === "link" ? `link to ${shortPath(p.target, home)}` : p.type) : "gone",
              p.bytes != null ? size(p.bytes) : null,
              p.changed ? `written ${when(p.changed)}` : null,
            ].filter(Boolean).join(", ")}</span>
          </li>
        ))}</ul>
      </>
    );
  }
  if (scanned || !(i.paths ?? []).length) return null;
  return (
    <>
      <SectionTitle>Paths</SectionTitle>
      <ul className="mb-4">{i.paths!.map((p) => (
        <li key={p} className="flex items-center gap-2 py-1"><span className="flex-1 font-mono text-dense [overflow-wrap:anywhere]">{shortPath(p, home)}</span><CopyPath path={full(p)} /></li>
      ))}</ul>
    </>
  );
}

function Readers({ i, data }: { i: Item; data: Stack }) {
  const scanned = (i.sources ?? []).includes("scan");
  const has = (c: string) => (i.contents ?? []).includes(c);
  const readsLog = !!data.clients?.[harnessOf(i)];
  return (
    <>
      {has("declared")
        ? <Drawer label="Declared in" meta={i.kind === "settings_file" ? "the file itself" : "its declaration highlighted"}
          title="The file that declares it, read now, secrets blanked, the declaration highlighted"><Declared i={i} /></Drawer>
        : <Absent label="Declared in" why={i.kind === "tool" ? `${BUILT_IN}: nothing declares it` : !scanned ? "not in the last scan" : "no file declares it"} />}
      {has("files")
        ? <Drawer label="Content of its files" meta="read on opening, secrets masked" title="Its files as a tree, each read when chosen"><Files i={i} /></Drawer>
        : <Absent label="Content of its files" why={i.kind === "tool" ? `${BUILT_IN}: its definition is in the requests` : !scanned ? "not in the last scan" : "no file of its own"} />}
      {USE_KINDS.has(i.kind) && readsLog && i.uses
        ? <Drawer label="Where it was used" meta={`${int(i.uses)} use${i.uses > 1 ? "s" : ""}`} title="The sessions where the harness log shows it, each use a link to its line"><Used i={i} /></Drawer>
        : <Absent label="Where it was used" why={!USE_KINDS.has(i.kind) ? "its harness does not log its use" : !readsLog ? "LucidIA does not read its harness's log" : "never"} />}
    </>
  );
}

function Declared({ i }: { i: Item }) {
  const q = useQuery({ queryKey: ["stack-declaration", itemQuery(i).toString()], queryFn: () => get<{ files?: FileRead[]; note?: string }>(`/api/stack/declaration?${itemQuery(i)}`) });
  return (
    <Loading q={q}>{(d) => !d.files?.length ? <p className="text-fog">{d.note || "no file"}</p> : (
      <>
        {d.note && <p className="text-fog">{d.note}</p>}
        <Browser head={`${int(d.files.length)} file${d.files.length > 1 ? "s" : ""}`}
          entries={d.files.map((f) => ({ rel: f.path.split("/").pop()!, key: f.path, meta: size(f.bytes), title: f.path, f }))}
          show={(e) => <FileView f={{ ...e.f, first_line: e.f.first_line || 1 }} />} />
      </>
    )}</Loading>
  );
}

function Files({ i }: { i: Item }) {
  const q = useQuery({ queryKey: ["stack-tree", itemQuery(i).toString()], queryFn: () => get<{ files: { rel: string; path: string; bytes: number }[]; cut?: boolean; main?: string }>(`/api/stack/tree?${itemQuery(i)}`) });
  return (
    <Loading q={q}>{(t) => !t.files.length ? <p className="text-fog">no file</p> : (
      <Browser head={`${int(t.files.length)}${t.cut ? "+" : ""} files · ${size(t.files.reduce((a, f) => a + f.bytes, 0))}`} main={t.main}
        entries={t.files.map((f) => ({ rel: f.rel, key: f.path, meta: size(f.bytes), title: f.path }))}
        show={(e) => <OneFile i={i} path={e.key} />} />
    )}</Loading>
  );
}

function OneFile({ i, path }: { i: Item; path: string }) {
  const q = useQuery({ queryKey: ["stack-file", itemQuery(i).toString(), path], queryFn: () => get<FileRead>(`/api/stack/file?${itemQuery(i)}&path=${encodeURIComponent(path)}`) });
  return <Loading q={q}>{(f) => <FileView f={f} />}</Loading>;
}

function Used({ i }: { i: Item }) {
  const params = itemQuery(i);
  (i.paths ?? []).forEach((p) => params.append("path", p));
  (i.detail?.aliases ?? []).forEach((a) => params.append("alias", a));
  const q = useQuery({ queryKey: ["stack-uses", params.toString()], queryFn: () => get<Uses>(`/api/stack/uses?${params}`) });
  return <Loading q={q}>{(d) => <UsesView d={d} name={i.name} />}</Loading>;
}
