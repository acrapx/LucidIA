// Everything about the harness of a session comes from the server with it (`client` of /api/flow): its names, the
// name of its log, how it names its events and MCP tools, where each event comes from and why. The page knows no
// harness: one it was not told about shows its raw event names, with no origin. These are pure functions of it.
/* The flow tree and the harness's knowledge come from the dashboard as JSON: read loosely where the server owns them. */
export type Any = any;
export type Target = { kind: string; name?: string; section?: string; path?: string; key?: string; line?: string };
export type Origin = { by?: string; why?: string; when?: string; from?: string; log?: string; short?: string;
  links?: { rel: string; target: Target | null; note?: string }[]; noStack?: boolean };

export const NEUTRAL = { name: "the harness", short: "harness", log: "the harness's log" };

const plain = (n: number, word: string) => `${new Intl.NumberFormat("fr-FR").format(n)} ${word}${n > 1 ? "s" : ""}`;
export const plural = plain;

/** "{trigger}" -> the value: the texts of the harness's knowledge are filled with the fields of an event */
const fill = (text: string | undefined, vars: Record<string, string>) => (text == null ? text : text.replace(/\{(\w+)\}/g, (m, k) => vars[k] ?? m));

export function knowledge(client: Any) {
  const C = client ?? NEUTRAL;
  /** how the harness calls an event or a part of a request; its raw name otherwise */
  const labelOf = (name: string) => C.labels?.[name] ?? name;
  const isOwnText = (name: string) => name === C.own_text?.event;
  /** the MCP server of a tool, from the name the harness gives it; null for a tool of the harness's own */
  const mcpServer = (tool: string): string | null => {
    const m = C.mcp;
    if (!m || !tool?.startsWith(m.prefix)) return null;
    const raw = tool.slice(m.prefix.length).split(m.separator)[0];
    const alias = Object.entries(m.aliases || {}).find(([a]) => raw.startsWith(a)) as [string, string] | undefined;
    return alias ? alias[1] + raw.slice(alias[0].length).replace(/_/g, " ") : raw;
  };
  /** the tool itself (an MCP tool: its server) */
  const toolTarget = (name: string): Target => { const server = mcpServer(name); return server ? { kind: "mcp_server", name: server } : { kind: "tool", name }; };
  /** what a tool that runs an element of the stack runs (a skill, an agent) */
  const runsTarget = (name: string, target?: string | null): Target | null => {
    const kind = C.tool_runs?.[name];
    return kind && target ? { kind, name: target } : null;
  };
  /** a hook: its script when the log names it; else the value it ran on, else its event */
  const hookTarget = (n: Any): Target | null => {
    const section = (n.trigger || "").split(":")[0];
    const script = n.node === "hook" && n.name && !n.name.startsWith("async ") && n.name !== n.trigger ? n.name : null;
    return script ? { kind: "hook", name: script, section } : (n.trigger || "").includes(":") ? { kind: "hook", name: n.trigger, section }
      : section ? { kind: "hook", section } : null;
  };
  const isHookOutput = (name: string, trigger?: string | null) => !!trigger && !!C.hook_output_event && name === C.hook_output_event;

  /** a link whose target the knowledge names by its kind ("hook", "tool"): the element of this event, else no link */
  const resolve = (links: Any[] | undefined, targets: Record<string, Target | null>) =>
    (links || []).map((l: Any) => ({ ...l, target: typeof l.target === "string" ? targets[l.target] ?? null : l.target }));
  const fromKind = (kind: string, n: Any, targets: Record<string, Target | null>): Origin | null => {
    const o = C.events?.[kind];
    if (!o) return null;
    const vars = { name: n.name, trigger: n.trigger || "its event" };
    return { ...o, by: fill(o.by, vars), why: fill(o.why, vars), when: fill(o.when, vars), from: fill(o.from, vars), links: resolve(o.links, targets) };
  };
  /** a text the harness adds, by its name: its links resolved as an event's are; "one of your hooks" with no event in the
   *  log leads to all the hooks */
  const named = (n: Any): Origin | null => {
    const o = C.origins?.[n.name];
    return o ? { ...o, links: resolve(o.links, { hook: hookTarget(n) ?? { kind: "hook" } }) } : null;
  };
  /** where a harness-side event comes from, and why (the harness's knowledge: origins by event name, events by kind) */
  const originOf = (n: Any): Origin | null => {
    if (isHookOutput(n.name, n.trigger)) return fromKind("hook_output", n, { hook: hookTarget(n) });
    if (n.node === "injection" || n.node === "session") return named(n) ?? fromKind(n.node, n, {});
    if (n.node === "hook") return fromKind(n.name?.startsWith("async ") ? "hook_async" : "hook", n, { hook: hookTarget(n) });
    if (n.node === "prompt" || n.node === "model_turn") return fromKind(n.node, n, {});
    if (n.node === "request") return named(n);
    if (n.node === "tool_call") return fromKind("tool_call", n, { tool: runsTarget(n.name, n.target) ?? toolTarget(n.name) });
    if (n.node === "tool_result") {
      const o = fromKind("tool_result", n, { tool: n.of ? toolTarget(n.of) : null });
      return o && !n.of ? { ...o, links: [], noStack: true } : o;
    }
    return null;
  };

  const KIND_NAMES: Record<string, string> = { mcp_server: "MCP servers", skill: "skills", agent: "agents", tool: "tools", hook: "hooks" };
  const kindName = (kind: string) => (kind === "instructions" ? C.instructions_name ?? "instruction files" : KIND_NAMES[kind] ?? kind);
  const stackName = (t: Target) => (t.name ? `${t.name}${t.key ? ` › ${t.key}` : ""}` : t.section ? `the ${kindName(t.kind)} of ${t.section}` : `your ${kindName(t.kind)}`);

  /** [label, meta] of an event line */
  const describe = (n: Any, size: (x: number | null | undefined) => string, secs: (ms: number | null | undefined) => string): [string, string] => {
    const chars = n.chars == null ? "" : `${size(n.chars)} chars`;
    switch (n.node) {
      case "prompt": return ["your message", chars];
      // a text the harness wrote into your turn has its own label: the harness's labels would also rename your own text
      case "injection": return [`${isOwnText(n.name) ? C.own_text.label : labelOf(n.name)}${n.trigger ? ` on ${n.trigger}` : ""}`, chars];
      case "hook": return [`hook ${n.name}`, [n.trigger && !n.name?.startsWith("async") ? n.trigger : "", secs(n.ms)].filter(Boolean).join(" · ")];
      case "tool_result": return [`${n.ok === false ? "tool error" : "tool result"}${n.of ? ` of ${n.of}` : ""}`, chars];
      case "session": return [`harness record ${n.name}`, ""];
      case "request": return [labelOf(n.name), ""];
      case "model_turn": return [n.name, n.name === "thinking" && !n.chars ? "text withheld" : chars];
      case "tool_call": return [`asks for ${n.name}`, chars];
      default: return [n.name || n.node, chars];
    }
  };

  /** the engine says "client" when only the API contract proves it, and the harness's id when a layer rule resolved a
   * logged injection: both are the harness for a reader; any other layer shares one colour, its name says which */
  const AUTHOR_NAME: Record<string, string> = { human: "you", model: "model", tool: "tool output", mcp: "mcp server", unknown: "?" };
  const authorKey = (a?: string | null) => (!a ? "unknown" : a === "client" || a === C.id ? "client" : a.startsWith("mcp:") ? "mcp" : AUTHOR_NAME[a] ? a : "layer");
  const authorName = (a?: string | null) => {
    const key = authorKey(a);
    return a?.startsWith("mcp:") ? `mcp ${a.slice(4)}` : key === "client" ? C.short : key === "layer" ? a! : AUTHOR_NAME[key];
  };

  return { C, labelOf, isOwnText, mcpServer, toolTarget, runsTarget, hookTarget, isHookOutput, originOf, kindName, stackName, describe, authorKey, authorName };
}
export type Knowledge = ReturnType<typeof knowledge>;

/** a link to an element on the Stack page, in the tab of its kind */
export const stackHref = (target: Target) =>
  `/stack?${new URLSearchParams(Object.entries(target).filter(([, v]) => v) as [string, string][])}`;

/** where a link leads, for its tooltip: one item, the items of one section (the hooks of an event), or a whole kind */
export function stackTitle(target: Target, more: boolean) {
  const what = (target.name || target.path) && `${target.name || target.path}${target.key ? ` (its setting ${target.key})` : ""}`;
  const kinds = `${target.kind.replace("_", " ")}s`;
  const shown = more ? ": where it is declared, its files, what was seen of it" : "";
  if (what) return `${what} on the stack page${shown} (new tab)`;
  if (target.section) return `The ${kinds} declared on ${target.section}, on the stack page${shown.replace("it is", "each is")} (new tab)`;
  return `All the ${kinds} on the stack page (new tab)`;
}

// ---------- numbers as this page writes them ----------
const intFmt = new Intl.NumberFormat("fr-FR");
export const fmt = (n: number | null | undefined) => (n == null ? "∅" : intFmt.format(n));
/** 83889 -> "83.9k": one decimal, so "context = in cache + new" still adds up on screen */
export const size = (n: number | null | undefined) => (n == null ? "∅" : n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));
export const secs = (ms: number | null | undefined) => (ms == null ? "" : ms < 1000 ? `${ms} ms` : ms < 60000 ? `${+(ms / 1000).toFixed(1)} s`
  : `${Math.floor(ms / 60000)} min ${String(Math.round((ms % 60000) / 1000)).padStart(2, "0")}`);
const pad = (n: number) => String(n).padStart(2, "0");
export const time = (iso: string) => { const d = new Date(iso); return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`; };
export const stamp = (iso: string) => `${time(iso)}.${String(new Date(iso).getMilliseconds()).padStart(3, "0")}`;
/** a share reads 0% or 100% only when it is exactly that: near the ends, one decimal */
export const pct = (a: number, b: number) => {
  if (!b) return "∅";
  const p = (a / b) * 100;
  if (p > 0 && p < 1) return `${Math.max(Math.round(p * 10) / 10, 0.1)}%`;
  if (p > 99 && p < 100) return `${Math.min(Math.round(p * 10) / 10, 99.9)}%`;
  return `${Math.round(p)}%`;
};
export const usd = (v: number | null | undefined) => (v == null ? "∅" : v < 0.01 ? `$${v.toFixed(4)}` : `$${v.toFixed(3)}`);
export const money = (v: number | null | undefined) => (v == null ? "∅" : v >= 100 ? `$${v.toFixed(0)}` : v >= 1 ? `$${v.toFixed(2)}` : usd(v));
/** ["Read", "Bash", "Bash"] -> "Read, Bash ×2" */
export const names = (list: string[]) => [...new Set(list)].map((n) => { const k = list.filter((x) => x === n).length; return k > 1 ? `${n} ×${k}` : n; }).join(", ");
/** 90 s -> "1 min 30", 5 h -> "5 h 00", 20 days -> "19.7 days" */
export const span = (ms: number) => (ms < 3600e3 ? secs(ms) : ms < 86400e3 ? `${Math.floor(ms / 3600e3)} h ${pad(Math.floor((ms % 3600e3) / 60e3))}` : `${+(ms / 86400e3).toFixed(1)} days`);
