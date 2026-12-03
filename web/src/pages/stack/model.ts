// Stack's words and categories: what an element is decides where it is (IA/PLAN_REFONTE.md, page 1).
// Everything comes from /api/stack: states and reasons are the server's (analysis/states.py).
import { ago, when } from "@/lib/format";

export type Item = {
  family: string; group: string; kind: string; section?: string | null; name: string; version?: string | null;
  state?: string | null; state_reason?: string | null; status?: string | null; scope?: string | null; summary?: string | null;
  paths?: string[]; sources?: string[]; last_used?: string | null; layer?: string | null; uses?: number | null;
  contents?: string[]; detail?: Record<string, unknown> & { client?: string; tokens?: number; unseen?: boolean; rules?: unknown[];
    aliases?: string[]; version_seen?: string; failed?: number; seen?: { failed?: number }; description?: string };
};
export type Stack = {
  families: { id?: string; groups: { title: string; items: Item[] }[] }[];
  clients?: Record<string, { name: string; hooks?: { guards?: string[] } }>;
  home?: string; scan?: { at?: string } | null;
};

const KINDS: Record<string, [string, string]> = {
  client: ["harness", "Harnesses"], interface: ["interface", "Interfaces"], layer: ["layer", "Layers"],
  mcp_server: ["MCP server", "MCP servers"], tool: ["tool", "Tools"], toolset: ["toolset", "Toolsets"], hook: ["hook", "Hooks"],
  skill: ["skill", "Skills"], agent: ["agent", "Agents"], command: ["slash command", "Slash commands"], plugin: ["plugin", "Plugins"],
  marketplace: ["plugin marketplace", "Plugin marketplaces"], status_line: ["status line", "Status line"],
  instructions: ["instruction file", "Instruction files"], context_part: ["part", "Parts"], total: ["total", "Total"],
  settings_file: ["settings file", "Settings files"], variable: ["variable", "Variables"], permission_rules: ["permission rules", "Permissions"],
  // provider and gateway items are what the proxy saw of a server or a gateway: its traffic
  model: ["model", "Models"], runtime: ["server", "Servers"], provider: ["traffic", "Traffic"], gateway: ["traffic", "Traffic"],
  setting: ["setting", "Settings"], cpu: ["CPU", "CPU"], gpu: ["GPU", "GPU"], memory: ["memory", "Memory"], host: ["host", "Host"],
};
const plain = (k: string) => String(k || "").replace(/_/g, " ");
export const kindOne = (k: string) => KINDS[k]?.[0] ?? plain(k);
export const kindMany = (k: string) => KINDS[k]?.[1] ?? plain(k);
export const EXTENSIONS = ["mcp_server", "tool", "toolset", "hook", "skill", "agent", "command", "plugin", "marketplace", "status_line"];
export const SUB_ORDER = ["client", "gateway", "runtime", "provider", "total", "context_part", "instructions", "settings_file", "variable",
  "permission_rules", "model", "setting", ...EXTENSIONS];
export const STATES: [string, string][] = [["all", "All"], ["problem", "To check"], ["active", "Active"], ["inactive", "Inactive"], ["disabled", "Disabled"]];
export const STATE_ORDER: Record<string, number> = { problem: 0, active: 1, inactive: 2, disabled: 3 };

export const harnessOf = (i: Item) => i.detail?.client || (String(i.group).startsWith("request_") ? i.group.slice(8) : i.group);
/** declared or present on this machine (a scan, a harness's log): what Stack lists; seen by the proxy only is traffic */
export const declared = (i: Item) => (i.sources ?? []).some((s) => s !== "api");
export const rulesOf = (i: Item) => (Array.isArray(i.detail?.rules) ? i.detail!.rules! : []).map((r) => (typeof r === "string" ? r : JSON.stringify(r)));

export const kindText = (i: Item) => kindOne(i.kind) + (i.section && !String(i.section).toLowerCase().startsWith(String(i.kind)) ? ` ${i.section}` : "");
export const statusText = (i: Item) => (i.state === "problem" ? i.state_reason || i.status || "" : i.status || i.scope || "");

// the periods of "Last used"
const DAY_MS = 86_400_000;
const age = (i: Item) => (i.last_used ? Date.now() - new Date(i.last_used).getTime() : null);
export const PERIODS: [string, string, (i: Item) => boolean][] = [
  ["24h", "last 24 h", (i) => age(i) != null && age(i)! <= DAY_MS],
  ["7d", "last 7 days", (i) => age(i) != null && age(i)! <= 7 * DAY_MS],
  ["30d", "last 30 days", (i) => age(i) != null && age(i)! <= 30 * DAY_MS],
  ["older", "over 30 days", (i) => age(i) != null && age(i)! > 30 * DAY_MS],
  ["never", "never", (i) => !i.last_used && !!i.detail?.unseen],
  ["unknown", "not known", (i) => !i.last_used && !i.detail?.unseen],
];
export const periodOf = (i: Item) => PERIODS.find(([, , test]) => test(i))?.[0] ?? "unknown";

/** a column: its title, how it draws, the value it sorts and filters on (none: sorted only by its number) */
export type Col = { title: string; cell: "version" | "kind" | "last" | "status" | "summary" | "source" | "tokens" | "scope" | "harness";
  value: (i: Item) => string | number; filter?: "text" | "choice" | "when"; width: string };

export const COLS: Record<string, Col> = {
  version: { title: "Version", cell: "version", value: (i) => i.version || "", filter: "text", width: "minmax(110px,1.4fr)" },
  kind: { title: "Kind", cell: "kind", value: kindText, filter: "choice", width: "minmax(110px,1.4fr)" },
  // Stack says what exists; how much it is used is Stats'. Only when it was last used, "never" when the logs show it unused.
  last: { title: "Last used", cell: "last", value: (i) => i.last_used || "", filter: "when", width: "120px" },
  status: { title: "Status", cell: "status", value: statusText, filter: "choice", width: "minmax(110px,1.4fr)" },
  summary: { title: "Value", cell: "summary", value: (i) => i.summary || "", filter: "text", width: "minmax(110px,1.4fr)" },
  source: { title: "Source", cell: "source", value: (i) => (i.paths ?? [])[0] || "", filter: "text", width: "minmax(110px,1.4fr)" },
  tokens: { title: "Tokens", cell: "tokens", value: (i) => i.detail?.tokens ?? -1, width: "minmax(110px,1.4fr)" },
  scope: { title: "Scope", cell: "scope", value: (i) => i.scope || "", filter: "choice", width: "minmax(110px,1.4fr)" },
};
export const NAME_COL: Col = { title: "Name", cell: "summary", value: (i) => i.name, filter: "text", width: "minmax(200px,2fr)" };

export type Category = {
  id: string; name: string; pick: (i: Item, s: Stack) => boolean; group: (i: Item) => string; cols: Col[];
  types?: boolean; sub?: boolean; safeguards?: boolean;
};

const guards = (i: Item, s: Stack) => s.clients?.[harnessOf(i)]?.hooks?.guards ?? [];
export const CATEGORIES: Category[] = [
  { id: "harnesses", name: "Harnesses", pick: (i) => i.kind === "client", group: () => "Harnesses", cols: [COLS.version, COLS.last, COLS.status] },
  { id: "interfaces", name: "Interfaces", pick: (i) => i.kind === "interface", group: harnessOf, cols: [COLS.version, COLS.last, COLS.status] },
  { id: "layers", name: "Layers", pick: (i) => i.kind === "layer", group: harnessOf, cols: [COLS.version, COLS.last, COLS.status] },
  { id: "extensions", name: "Extensions", pick: (i) => EXTENSIONS.includes(i.kind), group: harnessOf, types: true, sub: true, cols: [COLS.kind, COLS.last, COLS.status] },
  { id: "sent", name: "Sent to the model", pick: (i) => ["context_part", "total", "instructions"].includes(i.kind), group: harnessOf, sub: true, cols: [COLS.tokens, COLS.summary] },
  { id: "environment", name: "Environment", pick: (i) => i.family === "environment" && i.kind !== "permission_rules", group: harnessOf, sub: true, cols: [COLS.summary, COLS.source, COLS.scope] },
  // What can stop the harness: its permission rules, and the hooks that run where a tool call can be refused (the
  // harness's knowledge: hooks.guards, PreToolUse and PermissionRequest for Claude Code).
  { id: "safeguards", name: "Safeguards", pick: (i, s) => i.kind === "permission_rules" || (i.kind === "hook" && guards(i, s).includes(i.section ?? "")),
    group: harnessOf, sub: true, safeguards: true, cols: [COLS.kind, COLS.last, COLS.status] },
  { id: "models", name: "Models", pick: (i) => ["providers", "stores"].includes(i.family) && declared(i), group: (i) => i.group, sub: true, cols: [COLS.summary, COLS.last, COLS.status] },
  { id: "gateways", name: "Gateways", pick: (i) => i.family === "gateways" && declared(i), group: (i) => i.group, sub: true, cols: [COLS.summary, COLS.last, COLS.status] },
  { id: "machine", name: "Machine", pick: (i) => i.family === "machine", group: () => "This machine", cols: [COLS.summary, COLS.status] },
];

export const keyOf = (i: Item) => [i.family, i.group, i.kind, i.section || "", i.name].join("\u0000");
export const lastText = (i: Item) => (i.last_used ? ago(i.last_used) : i.detail?.unseen ? "never" : "");
export const lastTitle = (i: Item) => (i.last_used ? when(i.last_used) : "");
export const itemQuery = (i: Item) => new URLSearchParams({ group: i.group, kind: i.kind, name: i.name, section: i.section || "" });

/** the items of /api/stack, with a model on disk taking the last use of the same model seen in the calls
 * (gemma4 is gemma4:latest for Ollama) */
export function itemsOf(data: Stack): Item[] {
  const items = data.families.flatMap((f) => f.groups.flatMap((g) => g.items.map((i) => ({ ...i }))));
  const norm = (n: string) => String(n).toLowerCase().replace(/:latest$/, "");
  const seen = new Map<string, string>();
  for (const i of items) if (i.kind === "model" && !declared(i) && i.last_used) {
    const prev = seen.get(norm(i.name));
    seen.set(norm(i.name), prev && prev > i.last_used ? prev : i.last_used);
  }
  for (const i of items) if (i.kind === "model" && declared(i) && !i.last_used && seen.has(norm(i.name))) i.last_used = seen.get(norm(i.name));
  return items;
}

/** a harness, a server or a gateway by its name: the server's group titles and the harnesses LucidIA reads */
export function groupNames(data: Stack) {
  const names: Record<string, string> = {};
  for (const f of data.families) for (const g of f.groups) for (const i of g.items) if (!names[i.group] && !g.title.includes("·")) names[i.group] = g.title;
  for (const [id, c] of Object.entries(data.clients ?? {})) names[id] = c.name;
  return names;
}
