// One row in the inspector: where it comes from (source, type, via, when, session, model, status, by, price), then
// its request and response as captured (or the log entry of an event), then every field LucidIA read from it.
// The type of a call is a rule on its provider, method and path (storage/labels.py): edited here, it applies to
// every call it matches.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil } from "lucide-react";
import { useEffect, useState } from "react";
import { Headers, JsonNode, JsonRoot, StartLine } from "@/components/JsonTree";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/input";
import { Segmented } from "@/components/ui/marks";
import { ApiError, get, qs, send } from "@/lib/api";
import { NONE, int, usd, whenExact } from "@/lib/format";
import { Fields } from "@/shell/Shell";
import { SessionLink } from "./columns";
import type { LabelRule, Row } from "./types";

type Raw = {
  request_line: string | null; response_line: string | null;
  request_headers: [string, string][] | null; response_headers: [string, string][] | null;
  request_body: unknown; response_body: unknown;
};
type Entry = { source: string; entry: unknown };
type Part = "request" | "response" | "entry" | "fields";

export function RowDetail({ row, labels, mark }: { row: Row; labels: Map<number, string>; mark?: string }) {
  const parts: { id: Part; label: string; title: string }[] = row.kind === "harness"
    ? [{ id: "entry", label: "Entry", title: "The log line this event was read from" }]
    : [{ id: "request", label: "Request", title: "What was sent: start line, headers, body" }, { id: "response", label: "Response", title: "What came back" }];
  parts.push({ id: "fields", label: "Fields", title: "Every field LucidIA read from it" });
  const [part, setPart] = useState<Part>(parts[0].id);
  const [editing, setEditing] = useState(false);
  useEffect(() => { setPart(row.kind === "harness" ? "entry" : "request"); setEditing(false); }, [row.seq, row.kind]);

  const label = row.kind === "llm" ? labels.get(row.label_id as number) : undefined;
  return (
    <>
      <Fields items={[
        ["Source", row.source_name],
        ["Type", row.kind === "llm" && (
          <span className="inline-flex items-center gap-2">
            {label ?? <span className="text-fog">{NONE}</span>}
            <button type="button" title="Edit the type of this request: it applies to every call of the same route" aria-label="Edit the type"
              onClick={() => setEditing((x) => !x)} className="cursor-pointer text-lucid hover:text-paper"><Pencil size={13} /></button>
          </span>
        )],
        ["Via", row.gateway_name as string | undefined],
        ["When", whenExact(row.started_at)],
        ["Session", row.session_id && <SessionLink r={row} />],
        ["Model", row.model as string | undefined],
        ["Status", row.status_code != null ? String(row.status_code) : null],
        ["By", row.layer as string | undefined],
        ["Cost", row.cost != null ? usd(row.cost as number) : null],
      ]} />
      {editing && <TypeEditor row={row} close={() => setEditing(false)} />}
      <Segmented label="Part" value={part} onChange={setPart} className="my-2 w-fit" options={parts} />
      {part === "fields" ? <JsonNode k="fields" label value={row} open={false} /> : <RawPart row={row} part={part} mark={mark} />}
    </>
  );
}

function RawPart({ row, part, mark }: { row: Row; part: Exclude<Part, "fields">; mark?: string }) {
  const entry = row.kind === "harness";
  const { data, error, isPending } = useQuery({
    queryKey: ["raw", entry, row.raw_ref],
    queryFn: () => get<Raw | Entry>(entry ? `/api/raw-entry/${encodeURIComponent(row.raw_ref!)}` : `/api/raw/${encodeURIComponent(row.raw_ref!)}`),
    enabled: !!row.raw_ref,
    staleTime: Infinity,
  });
  if (!row.raw_ref) return <p className="text-fog">No raw content kept for this row</p>;
  if (error) return <p className="text-fog">{(error as ApiError).status === 404 ? "Its raw content is gone (retention)" : (error as Error).message}</p>;
  if (isPending || !data) return <p className="text-fog">…</p>;
  if (part === "entry") {
    const e = data as Entry;
    return <><StartLine text={e.source} note="log file" mark={mark} /><JsonNode k="entry" label value={e.entry} mark={mark} open={false} /></>;
  }
  const r = data as Raw;
  const captured = r[`${part}_line`];
  const line = captured || (part === "request" ? `${row.http_method} ${row.endpoint}` : `HTTP ${row.status_code}`);
  return (
    <>
      <StartLine text={line} note={captured ? null : "rebuilt: captured before start lines were kept"} mark={mark} />
      {r[`${part}_headers`] && <Headers list={r[`${part}_headers`]} mark={mark} />}
      <JsonRoot k="body" value={r[`${part}_body`]} mark={mark} />
    </>
  );
}

function TypeEditor({ row, close }: { row: Row; close: () => void }) {
  const queries = useQueryClient();
  const { data, error } = useQuery({
    queryKey: ["label-of-call", row.seq],
    queryFn: () => get<{ rule: LabelRule | null; suggestion: { vendor: string; method: string; path: string } }>(`/api/labels/call/${row.seq}`),
  });
  if (error) return <p className="mb-3 text-off">{(error as Error).message}</p>;
  if (!data) return <p className="mb-3 text-fog">…</p>;
  return <TypeForm row={row} rule={data.rule} start={data.rule ?? data.suggestion} close={close}
    saved={() => Promise.all([queries.invalidateQueries({ queryKey: ["labels"] }), queries.invalidateQueries({ queryKey: ["explorer"] }),
      queries.invalidateQueries({ queryKey: ["label-of-call"] })])} />;
}

function TypeForm({ row, rule, start, close, saved }: {
  row: Row; rule: LabelRule | null; start: { method: string; path: string }; close: () => void; saved: () => Promise<unknown>;
}) {
  const [label, setLabel] = useState(rule?.label ?? "");
  const [description, setDescription] = useState(rule?.description ?? "");
  const [method, setMethod] = useState(start.method);
  const [path, setPath] = useState(start.path);
  const [problem, setProblem] = useState<string | null>(null);
  const [debounced, setDebounced] = useState(path);
  useEffect(() => { const t = setTimeout(() => setDebounced(path.trim()), 300); return () => clearTimeout(t); }, [path]);
  const preview = useQuery({
    queryKey: ["label-preview", row.vendor, method, debounced, row.seq],
    queryFn: () => get<{ matches: number; this_call: boolean }>(`/api/labels/preview${qs({ vendor: row.vendor as string, method, path: debounced, seq: row.seq })}`),
  });
  const run = async (action: () => Promise<unknown>) => {
    try { await action(); setProblem(null); await saved(); close(); } catch (e) { setProblem((e as Error).message); }
  };
  const body = () => ({ vendor: row.vendor, method, path: path.trim(), label: label.trim(), description: description.trim() });
  const save = (asNew = false) => run(() => (rule && !asNew ? send("PUT", `/api/labels/${rule.id}`, body()) : send("POST", "/api/labels", body())));
  const remove = () => rule && confirm(`Delete the type "${rule.label}"?`) && run(() => send("DELETE", `/api/labels/${rule.id}`));
  const note = preview.error ? (preview.error as Error).message
    : preview.data ? `${int(preview.data.matches)} call${preview.data.matches === 1 ? "" : "s"}${preview.data.this_call ? "" : " · not this one"}` : "…";
  const bad = !!preview.error || (preview.data && !preview.data.this_call);
  return (
    <form className="mb-4" onSubmit={(e) => { e.preventDefault(); save(); }} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } }}>
      <div className="mb-2 grid grid-cols-[112px_1fr] items-center gap-x-3 gap-y-2">
        <label className="text-fog" htmlFor="type-label">Type</label>
        <Input id="type-label" autoFocus value={label} onChange={(e) => setLabel(e.target.value)} />
        <label className="text-fog" htmlFor="type-description">Description</label>
        <Input id="type-description" value={description} onChange={(e) => setDescription(e.target.value)} />
        <label className="text-fog" htmlFor="type-method">Method</label>
        <Select id="type-method" value={method} onChange={(e) => setMethod(e.target.value)}>
          <option value={row.http_method as string}>{row.http_method as string}</option>
          <option value="*">any</option>
        </Select>
        <label className="text-fog" htmlFor="type-path">Path</label>
        <Input id="type-path" value={path} onChange={(e) => setPath(e.target.value)} invalid={bad} />
      </div>
      <p className={bad ? "text-dense text-off" : "text-dense text-fog"}>{note}</p>
      {problem && <p className="text-dense text-off">{problem}</p>}
      <div className="mt-3 flex gap-2">
        <Button type="submit" variant="primary">{rule ? "Save" : "Add"}</Button>
        {rule && <Button title="Keep this rule and add another one" onClick={() => save(true)}>Add as new</Button>}
        {rule && <Button variant="danger" onClick={remove}>Delete</Button>}
        <Button variant="ghost" onClick={close}>Cancel</Button>
      </div>
    </form>
  );
}
