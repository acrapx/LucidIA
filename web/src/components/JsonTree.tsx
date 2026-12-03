// A request or a response as the pages show it: its start line, its headers (closed), its JSON body as a tree. An
// object or an array is a drawer with its size, its children drawn on first open so huge prompts stay fast; a leaf
// is a line, a long text a block cut at 4 000 characters. `cache_control` keys and the breakpoints inside a node are
// marked (the cache of a prompt). `mark`: a text to highlight (a search); a node holding it opens.
import { useState, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import { int, size } from "@/lib/format";

const PREVIEW_KEYS = ["type", "role", "name", "event", "id", "tool_use_id"];
const TEXT_LIMIT = 4000;
const isObj = (v: unknown): v is Record<string, unknown> | unknown[] => v !== null && typeof v === "object";
export const isLongText = (v: unknown): v is string => typeof v === "string" && (v.length > 160 || v.includes("\n"));
const childPath = (path: string | undefined, key: string | number) => (path == null ? undefined : path === "" ? String(key) : `${path}.${key}`);

type Opts = { mark?: string; path?: string; open?: boolean; label?: boolean };

/** `text` with every match of `mark` (case-insensitive) highlighted */
export function Marked({ text, mark }: { text: string; mark?: string }) {
  if (!mark) return <>{text}</>;
  const lower = text.toLowerCase();
  const m = mark.toLowerCase();
  const parts: ReactNode[] = [];
  let at = 0;
  for (let i = lower.indexOf(m); i >= 0; i = lower.indexOf(m, i + m.length)) {
    if (i > at) parts.push(text.slice(at, i));
    parts.push(<mark key={i} className="rounded-sm bg-check/40 text-paper">{text.slice(i, i + m.length)}</mark>);
    at = i + m.length;
  }
  parts.push(text.slice(at));
  return <>{parts}</>;
}

const holds = (value: unknown, mark?: string) => !!mark && JSON.stringify(value).toLowerCase().includes(mark.toLowerCase());

function Key({ k, label, mark }: { k: string | number | null; label?: boolean; mark?: string }) {
  if (k === null) return null;
  return (
    <span className={cn("mr-2 text-live after:text-fog after:content-[':']", k === "cache_control" && "font-semibold text-check")}>
      {label || typeof k !== "string" ? String(k) : <Marked text={k} mark={mark} />}
    </span>
  );
}

export function JsonNode({ k = null, value, ...opts }: { k?: string | number | null; value: unknown } & Opts) {
  if (!isObj(value)) return <JsonLeaf k={k} value={value} {...opts} />;
  return <JsonBranch k={k} value={value} {...opts} />;
}

function JsonBranch({ k, value, mark, path, open, label }: { k: string | number | null; value: Record<string, unknown> | unknown[] } & Opts) {
  const [shown, setShown] = useState(() => !!open || holds(value, mark));
  const entries: [string | number, unknown][] = Array.isArray(value) ? value.map((v, i) => [i, v]) : Object.entries(value);
  const json = JSON.stringify(value);
  const breakpoints = json.split('"cache_control"').length - 1;
  const preview = Array.isArray(value) ? "" : PREVIEW_KEYS
    .filter((p) => typeof value[p] === "string" && (value[p] as string).length < 60).slice(0, 2)
    .map((p) => `${p}=${value[p]}`).join("  ");
  return (
    <details open={shown} onToggle={(e) => setShown(e.currentTarget.open)} data-path={path || undefined}
      className="ml-3.5 font-mono text-dense/[1.5]">
      <summary className="cursor-pointer list-none whitespace-nowrap before:inline-block before:w-3 before:text-fog before:content-['▸'] [details[open]>&]:before:content-['▾']">
        <Key k={k} label={label} mark={mark} />
        <span className="mr-2 text-fog">{Array.isArray(value) ? `[${entries.length}]` : `{${entries.length}}`}</span>
        {preview && <span className="mr-2">{preview}</span>}
        {breakpoints > 0 && <span className="mr-2 rounded-sm border border-check px-1 text-check">cache_control ×{breakpoints}</span>}
        <span className="text-fog">{size(json.length)}</span>
      </summary>
      {shown && entries.map(([ck, cv]) => (
        <JsonNode key={ck} k={ck} value={cv} mark={mark} path={childPath(path, ck)} open={open} />
      ))}
    </details>
  );
}

export function JsonLeaf({ k, value, mark, path, label }: { k: string | number | null; value: unknown } & Opts) {
  const [whole, setWhole] = useState(false);
  if (isLongText(value)) {
    const cut = value.length > TEXT_LIMIT && !whole && !holds(value, mark);
    return (
      <div className="ml-[26px] font-mono text-dense/[1.5] [overflow-wrap:anywhere]" data-path={path || undefined}>
        <Key k={k} label={label} mark={mark} />
        <span className="text-fog">{int(value.length)} chars</span>
        <pre className="mt-0.5 mb-1.5 rounded-sm border border-line bg-ink p-2 font-mono text-dense/[1.5] whitespace-pre-wrap [overflow-wrap:anywhere]">
          <Marked text={cut ? value.slice(0, TEXT_LIMIT) : value} mark={mark} />
        </pre>
        {cut && (
          <button type="button" className="mb-2 cursor-pointer text-meta text-lucid hover:underline" onClick={() => setWhole(true)}>
            show all ({int(value.length)} chars)
          </button>
        )}
      </div>
    );
  }
  const text = typeof value === "string" ? JSON.stringify(value) : String(value);
  const cls = value === null ? "text-fog" : value === "<redacted>" ? "text-check" : typeof value === "string" || typeof value === "number" ? "text-lucid" : "text-paper";
  return (
    <div className="ml-[26px] font-mono text-dense/[1.5] [overflow-wrap:anywhere]" data-path={path || undefined}>
      <Key k={k} label={label} mark={mark} />
      <span className={cls} title={value === "<redacted>" ? "A secret, removed at capture" : undefined}><Marked text={text} mark={mark} /></span>
    </div>
  );
}

/** a body with its first level open, the rest on demand (a prompt can hold thousands of nodes); each node and leaf has
 * its path from the body ("messages.1.content.0") */
export function JsonRoot({ k, value, mark }: { k: string; value: unknown; mark?: string }) {
  if (!isObj(value)) return <JsonLeaf k={k} label value={value} mark={mark} />;
  const entries: [string | number, unknown][] = Array.isArray(value) ? value.map((v, i) => [i, v]) : Object.entries(value);
  return (
    <details open className="ml-3.5 font-mono text-dense/[1.5]">
      <summary className="cursor-pointer list-none before:inline-block before:w-3 before:text-fog before:content-['▸'] [details[open]>&]:before:content-['▾']">
        <span className="mr-2 text-live">{k}:</span><span className="text-fog">{Array.isArray(value) ? `[${entries.length}]` : `{${entries.length}}`}</span>
      </summary>
      {entries.map(([ck, cv]) => <JsonNode key={ck} k={ck} value={cv} mark={mark} path={String(ck)} />)}
    </details>
  );
}

/** the headers of one side, a closed drawer above its body; a redacted value marked */
export function Headers({ list, mark, open }: { list: [string, string][] | null | undefined; mark?: string; open?: boolean }) {
  const rows = list ?? [];
  return (
    <details open={open || holds(rows, mark)} className="ml-3.5 font-mono text-dense/[1.5]">
      <summary className="cursor-pointer list-none before:inline-block before:w-3 before:text-fog before:content-['▸'] [details[open]>&]:before:content-['▾']">
        <span className="mr-2 text-live">headers:</span><span className="text-fog">[{rows.length}]</span>
      </summary>
      <table className="mt-0.5 mb-1 ml-3 border-collapse text-meta">
        <tbody>
          {rows.map(([name, v], i) => (
            <tr key={i}>
              <th className="py-px pr-2 text-left align-top font-normal whitespace-nowrap text-fog"><Marked text={name} mark={mark} /></th>
              <td className={cn("py-px [overflow-wrap:anywhere]", v === "<redacted>" && "text-check")}><Marked text={v} mark={mark} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

/** the start line as captured ("POST https://host/path HTTP/1.1"), with a note when it says something about itself */
export function StartLine({ text, note, mark }: { text: string; note?: string | null; mark?: string }) {
  return (
    <div className="my-2 font-mono text-dense [overflow-wrap:anywhere]">
      <Marked text={text} mark={mark} />
      {note && <span className="ml-2 font-sans text-meta text-fog">{note}</span>}
    </div>
  );
}
