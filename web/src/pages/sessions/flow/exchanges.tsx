// Level 1: one exchange (what you typed and the final answer, in full, with its figures), or a mark where the session
// opened again; its rounds inside.
import { Markdown, Plain } from "@/components/Markdown";
import { cn } from "@/lib/cn";
import { Drawer, Note, StackRef } from "./bits";
import { EventItem } from "./items";
import { pct, plural, secs, size, span, time, usd, type Any, type Target } from "./knowledge";
import { RoundDrawer } from "./rounds";
import { useFlow } from "./state";
import { sideCalls } from "./tree";

/** one side of an exchange: who, what it is, then the text in full, in a field that scrolls; a click inside it reads
 * (selects, scrolls), it does not fold the card. A web link still opens. */
function Turn({ cls, who, what, text, placeholder }: { cls: "you" | "model"; who: string; what: string; text?: string | null; placeholder: string }) {
  return (
    <div className={`dw-turn ${cls}`}>
      <div className="dw-who"><b>{who}</b><span>{what}</span></div>
      {text ? (
        <div className="dw-says dw-answer" onClick={(e) => {
          e.preventDefault();
          const link = (e.target as HTMLElement).closest("a[href]") as HTMLAnchorElement | null;
          if (link) window.open(link.href, "_blank", "noopener");
        }}>{cls === "model" ? <Markdown text={text} /> : <Plain text={text} />}</div>
      ) : <div className="dw-says none">{placeholder}</div>}
    </div>
  );
}

const costOf = (calls: Any[]) => calls.reduce((a, c) => a + (c.cost?.total || 0), 0);

/** the models of a set of calls, most calls first, each a chip with its count; a click shows only their rounds */
export function ModelChips({ calls }: { calls: Any[] }) {
  const F = useFlow();
  const counts = new Map<string, number>();
  calls.forEach((c) => c.model && counts.set(c.model, (counts.get(c.model) || 0) + 1));
  return (
    <span className="flex flex-wrap gap-1">
      {[...counts].sort((a, b) => b[1] - a[1]).map(([model, n]) => (
        <button key={model} type="button" className={cn("dw-model-chip", F.model != null && (F.model === model ? "on" : "off"))}
          title={`${plural(n, "call")} to ${model}\nclick: show only the rounds of this model (again: all)`}
          onClick={(e) => { e.preventDefault(); e.stopPropagation(); F.pickModel(model); }}>{model}<span className="text-fog">×{n}</span></button>
      ))}
    </span>
  );
}

function Figures({ x, rounds }: { x: Any; rounds: Any[] }) {
  const measured = rounds.filter((c) => c.context != null);
  const sent = measured.reduce((a, c) => a + c.context, 0), read = measured.reduce((a, c) => a + (c.cache_read || 0), 0);
  const side = sideCalls(x);
  const priced = [...rounds, ...side].some((c) => c.cost);
  const total = costOf(rounds) + costOf(side);
  const parts = rounds.length || side.length ? [plural(rounds.length, "round"), side.length ? `+ ${side.length} beside` : "", secs(x.ms), sent ? `${pct(read, sent)} of the context read from cache` : ""]
    : [x.added ? `${size(x.added)} chars added to the context` : "", x.aside ? plural(x.aside, "hook or harness record") : ""];
  return (
    <div className="dw-figs">
      <span>{parts.filter(Boolean).join(" · ")}</span>
      {priced && <span className="dw-x-cost" title={`API price of this exchange: ${usd(total)}\n${plural(rounds.length, "round")}: ${usd(costOf(rounds))}${side.length ? `\n${plural(side.length, "call")} outside the conversation: ${usd(costOf(side))}` : ""}`}>{usd(total)}</span>}
      <ModelChips calls={[...rounds, ...side]} />
      <span className="dw-time">{x.at ? time(x.at) : ""}</span>
    </div>
  );
}

/** the extensions an exchange used: the skills, agents, MCP servers and tools it called, each with how many times and
 * a link to its item on the Stack page, then the hook runs that went with it (names on hover) */
const EXT_KINDS: [string, string][] = [["skill", "skills"], ["agent", "agents"], ["mcp_server", "mcp"], ["tool", "tools"]];
function ExtensionsLine({ x }: { x: Any }) {
  const { K } = useFlow();
  const used = new Map<string, { target: Target; n: number }>(), hooks = new Map<string, number>(), seen = new Set<Any>();
  const walk = (n: Any) => {
    if (!n || seen.has(n)) return;
    seen.add(n);
    if (n.node === "tool_call" && n.name) {
      const target = K.runsTarget(n.name, n.target) ?? K.toolTarget(n.name);
      const key = `${target.kind}:${target.name}`;
      used.set(key, { target, n: (used.get(key)?.n || 0) + 1 });
    } else if (n.node === "hook" && n.name && !n.name.startsWith("async ")) hooks.set(n.name, (hooks.get(n.name) || 0) + 1);
    (n.children || []).forEach(walk);
  };
  walk(x.prompt);
  (x.children || []).forEach(walk);
  if (!used.size && !hooks.size) return null;
  const runs = [...hooks.values()].reduce((a, b) => a + b, 0);
  return (
    <div className="dw-ext">
      {EXT_KINDS.map(([kind, title]) => {
        const mine = [...used.values()].filter((u) => u.target.kind === kind).sort((a, b) => b.n - a.n);
        return mine.length ? (
          <span key={kind}><span className="dw-ext-kind">{title}</span>
            {mine.map((u) => <StackRef key={u.target.name} text={`${u.target.name}${u.n > 1 ? ` ×${u.n}` : ""}`} target={u.target} cls="dw-ext-chip" />)}</span>
        ) : null;
      })}
      {hooks.size > 0 && <span><span className="dw-ext-kind">hooks</span>
        <span className="dw-ext-chip" title={[...hooks].sort((a, b) => b[1] - a[1]).map(([name, n]) => `${name}${n > 1 ? ` ×${n}` : ""}`).join("\n")}>{plural(runs, "hook run")}</span></span>}
    </div>
  );
}

export function ExchangeCard({ x, index }: { x: Any; index: number }) {
  const F = useFlow();
  const rounds = x.children.filter((c: Any) => c.node === "call");
  const models = new Set([...rounds, ...sideCalls(x)].map((c: Any) => c.model).filter(Boolean));
  const num = F.xNum.get(x) ?? 0;
  return (
    <div hidden={F.model != null && !models.has(F.model)}>
      <Drawer id={`x:${index}`} cls="dw-x" head={
        <>
          <span className="dw-x-num">{x.prompt ? String(num) : ""}</span>
          <div className="min-w-0 flex-1">
            {x.prompt ? <Turn cls="you" who="YOU" what="your message" text={x.text} placeholder="(empty message)" />
              : <Turn cls="you" who="YOU" what="no message" placeholder={`${F.K.C.name} called the model again with no new message of yours, after the session opened again`} />}
            <Turn cls="model" who="MODEL" what="final answer" text={x.answer}
              placeholder={rounds.length ? "(no final answer: the loop is still running, or was interrupted)" : `(no reply in ${F.K.C.log} yet)`} />
            <Figures x={x} rounds={rounds} />
            <ExtensionsLine x={x} />
          </div>
        </>
      }>
        {() => <ExchangeBody x={x} index={index} rounds={rounds} />}
      </Drawer>
    </div>
  );
}

function ExchangeBody({ x, index, rounds }: { x: Any; index: number; rounds: Any[] }) {
  const F = useFlow();
  // without a message of yours, what was added since the session opened again goes with this exchange
  const loose = x.children.filter((c: Any) => !["prompt", "call", "side_calls", "end"].includes(c.node));
  const side = x.children.find((c: Any) => c.node === "side_calls");
  const out = [
    ...loose.map((e: Any, i: number) => <EventItem key={`l${e.seq ?? i}`} n={e} />),
    ...(x.prompt && !rounds.length ? [x.prompt, ...(x.prompt.children || [])].map((e: Any, i: number) => <EventItem key={`p${e.seq ?? i}`} n={e} />) : []),
    ...rounds.map((c, i) => <RoundDrawer key={c.seq ?? i} c={c} title={`Round ${i + 1}/${rounds.length}`} x={x} k={i + 1} n={rounds.length}
      prevTools={i ? (rounds[i - 1].children || []).filter((o: Any) => o.node === "tool_call").map((o: Any) => o.name) : []} />),
  ];
  if (side) {
    const priced = side.children.filter((c: Any) => c.cost);
    const models = new Set(side.children.map((c: Any) => c.model).filter(Boolean));
    out.push(
      <div key="side" hidden={F.model != null && !models.has(F.model)}>
        <Drawer id={`side:${index}`} cls="dw-round dw-side" head={<><b className="dw-round-name">{plural(side.children.length, "call")} outside the conversation</b>
          <span className="dw-words">auxiliary (titles, summaries), or reply not in {F.K.C.log} yet</span>
          <span className="dw-meta">{priced.length ? usd(priced.reduce((a: number, c: Any) => a + c.cost.total, 0)) : ""}</span></>}>
          {() => side.children.map((c: Any, i: number) => <RoundDrawer key={c.seq ?? i} c={c} title="call" x={null} />)}
        </Drawer>
      </div>,
    );
  }
  return out.length ? <>{out}</> : <p className="text-dense text-fog">Nothing recorded for this message.</p>;
}

/** where the session opened: new, resumed, cleared, compacted; a thin mark between two exchanges */
export function OpeningCard({ x, index }: { x: Any; index: number }) {
  const F = useFlow();
  const o = F.K.C.opening || {};
  const reason = x.source ? o.sources?.[x.source] ?? x.source : "session start";
  const hooks = x.children.filter((c: Any) => c.node === "hook").length;
  const words = [x.source ? `${o.trigger ? `${o.trigger}:` : ""}${x.source}` : "", hooks ? plural(hooks, "hook run") : "",
    x.since_ms != null ? `${span(x.since_ms)} after the line before` : "first line of the session",
    x.until_ms != null ? `your next message ${span(x.until_ms)} later` : "no message after it"].filter(Boolean);
  return (
    <Drawer id={`x:${index}`} cls="dw-open" head={<div className="dw-open-line"><b className="dw-open-name">SESSION OPENS</b><span className="dw-open-why">{reason}</span>
      <span className="dw-meta">{words.join(" · ")}</span><span className="dw-time">{new Date(x.at).toLocaleString("fr-FR")}</span></div>}>
      {() => (
        <>
          {o.why && <Note>{o.why}</Note>}
          {x.children.map((e: Any, i: number) => <EventItem key={e.seq ?? i} n={e} />)}
          <Note>What {F.K.C.name} adds to the context from here (environment, lists, instruction files...) goes with your next message: see its first round.</Note>
        </>
      )}
    </Drawer>
  );
}
