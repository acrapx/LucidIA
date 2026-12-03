// Level 3, under the lines of a round: its CACHE (two bars, then on opening the memory of a local model, the prompt in
// tokens and the input by origin), what the gateway did (VIA), its COST, its exact COUNT by the provider.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { get, send } from "@/lib/api";
import { Drawer, Explain, KindTag, Note, SeqLink } from "./bits";
import { BlockItem, PseudoItem, blockText } from "./items";
import { fmt, pct, plural, secs, size, time, usd, type Any } from "./knowledge";
import { heldChain, replyPart } from "./sent";
import { attributionQuery, useFlow, type Flow } from "./state";
import { PlainBadge, SrcBadge, WireRow } from "./wire";

// What a call computed and its provider reports as computed: not stored, or kept all the same (a local server keeps
// its slot whole, nothing reported as written). "unreported": the provider says nothing of what it keeps.
export const newName = (keeps?: string) => (keeps === "all" ? "new, kept" : keeps === "unreported" ? "computed" : "new, not stored");
const keepsUnsaid = (keeps?: string) => keeps === "all" || keeps === "unreported";
const SPLIT: [string, string][] = [["read", "already in cache"], ["write", "new, stored"], ["uncached", "new, not stored"], ["output", "output"]];
const ZONES: [string, string][] = [["read", "already in cache"], ["write", "new, stored"], ["uncached", "new, not stored"]];
const zoneNames = (list: [string, string][], keeps?: string): [string, string][] => list.map(([k, name]) => [k, k === "uncached" ? newName(keeps) : name]);

/** the cache split of one call as two bars: the context the model read, and what the call cost (output included).
 * In volume the cache read is nearly everything, so the new part only shows on the price bar. Hovering a zone lights
 * it in the input by origin, once open. */
export function CacheBars({ c }: { c: Any }) {
  const [zone, setZone] = useState<string | null>(null);
  const split = zoneNames(SPLIT, c.cache_keeps);
  const paint = (k: string) => (k === "uncached" && keepsUnsaid(c.cache_keeps) ? "write" : k);  // computed and kept: new (amber), not lost (red)
  const tokens: Record<string, number> = { read: c.cache_read, write: c.cache_write, uncached: c.uncached, output: c.out };
  const bar = (title: string, values: Record<string, number>, show: (v: number) => string, hint?: string) => {
    const total = split.reduce((a, [k]) => a + (values[k] || 0), 0) || 1;
    return (
      <div className="dw-bar-row">
        <span className="dw-bar-title" title={hint}>{title}</span>
        <span className="dw-bar">{split.map(([k, name]) => {
          const v = values[k] || 0;
          if (!v) return null;
          return <span key={k} className={`dw-fill ${paint(k)}`} data-zone={k} style={{ width: `${Math.max((v / total) * 100, 1)}%` }}
            title={`${name}: ${show(v)} (${pct(v, total)})`}>{v / total > 0.09 ? `${show(v)} · ${pct(v, total)}` : ""}</span>;
        })}</span>
      </div>
    );
  };
  const bars = (
    <div className="dw-bars" onMouseOver={(e) => setZone((e.target as HTMLElement).closest<HTMLElement>("[data-zone]")?.dataset.zone ?? null)} onMouseLeave={() => setZone(null)}>
      {bar(`context ${fmt(c.context)} tok`, { read: c.cache_read, write: c.cache_write, uncached: c.uncached }, (v) => `${size(v)} tok`,
        `Everything the model read on this call: ${fmt(c.context)} tokens, as reported by the API. Output not included.`)}
      {c.cost && bar("API price", c.cost, usd)}
      <div className="dw-bar-legend">{split.map(([k, name]) => (k === "write" && keepsUnsaid(c.cache_keeps) && !tokens[k] ? null : (
        <span key={k} data-zone={k}><i className={`dw-fill ${paint(k)}`} />{name}: {fmt(tokens[k] || 0)} tok{c.cost ? ` · ${usd(c.cost[k])}` : ""}</span>
      )))}</div>
    </div>
  );
  if (!c.captured) return <div className="dw-cache flex gap-2 px-2"><b className="dw-kind">CACHE</b>{bars}</div>;
  return (
    <Drawer cls="dw-part dw-cache-dw" head={<><span className="dw-step-time" /><KindTag kind="CACHE" />{bars}</>}>
      {() => <CacheView c={c} zone={zone} />}
    </Drawer>
  );
}

/** CACHE, opened: the memory the model kept for this call by kind (a local model), the prompt in tokens, the input by origin */
function CacheView({ c, zone }: { c: Any; zone: string | null }) {
  const q = useQuery(attributionQuery(c.seq));
  if (q.error) return <div className="dw-error">{(q.error as Error).message}</div>;
  if (!q.data) return <div className="text-fog">loading…</div>;
  const a = q.data;
  return (
    <>
      {a.cache?.memory && <MemoryTable m={a.cache.memory} call={a.call} />}
      {a.cache?.layout && <PromptRuler lay={a.cache.layout} rule={a.cache.rule} />}
      <OriginsView a={a} zone={zone} />
    </>
  );
}

// ---------- the prompt in tokens ----------
// The prompt of a call as the model read it, in tokens (read from the local server after the call): a ruler of its
// parts, the part taken back from the cache under it, and the marks: where the cache stopped (exact) and, for a model
// that resumes only at checkpoints, where the server saved one (expected, from its rules).
const PART_CLASS: Record<string, string> = { user: "p-user", assistant: "p-model", tool: "p-tool", system: "p-system" };
const visible = (text: string) => text.replace(/\n/g, "↵");
function PromptRuler({ lay, rule }: { lay: Any; rule: Any }) {
  const n = lay.tokens || 1;
  const at = (t: number) => `${(t / n) * 100}%`;
  const cut = lay.marks.find((m: Any) => m.kind === "cache")?.at ?? 0;
  const fresh = rule?.keeps === "all" ? "write" : "uncached";  // computed and kept: amber; computed and not kept: red
  const resumes = rule?.stops === "checkpoint";
  const what = (m: Any) => (m.kind === "cache" ? (resumes ? "cache stopped here: the checkpoint it resumed from" : "cache stopped here") : `checkpoint saved here (expected: ${m.why})`);
  const rules = lay.checkpoint_rules;
  return (
    <div className="my-2">
      <div className="dw-bar-title">prompt in tokens</div>
      <div className="dw-ruler">
        {lay.parts.map((p: Any, i: number) => (
          <span key={i} className={`dw-rseg ${PART_CLASS[p.label] ?? "p-template"}`} style={{ width: at(p.end - p.start) }}
            title={`${p.label}${p.message != null ? ` (message ${p.message})` : ""}: tokens ${fmt(p.start)} to ${fmt(p.end)} (${fmt(p.end - p.start)})`}>
            {(p.end - p.start) / n > 0.1 ? p.label : ""}
          </span>
        ))}
        {lay.marks.map((m: Any, i: number) => <span key={`m${i}`} className={`dw-rmark ${m.kind}${m.certain ? "" : " expected"}`} style={{ left: at(m.at) }} title={`token ${fmt(m.at)}: ${what(m)}`} />)}
      </div>
      <div className="dw-ruler-cache">
        {([["read", cut, "taken back from the cache"], [fresh, n - cut, "computed on this call"]] as [string, number, string][]).map(([z, s, name]) => s
          ? <span key={z} className={`dw-fill ${z}`} style={{ width: at(s) }} title={`${name}: ${fmt(s)} tokens`} /> : null)}
      </div>
      <div className="dw-ruler-scale"><span>0</span><span>{fmt(n)} tokens</span></div>
      <div className="dw-rmarks">{lay.marks.map((m: Any, i: number) => (
        <div key={i} className={`dw-rmark-line ${m.kind}${m.certain ? "" : " expected"}`}>
          <span className="dw-rmark-at">token {fmt(m.at)}</span><span className="dw-rmark-what">{what(m)}</span>
          <code className="dw-excerpt"><span className="b">{visible(m.before)}</span><span className="cut">│</span><span>{visible(m.after)}</span></code>
        </div>
      ))}</div>
      <Explain text={`The prompt as the model read it: ${fmt(n)} tokens, rendered with the model's template and cut into tokens by the server right after the call. A part starts where its text starts: the role markers of the template stay with the part before.`
        + (rules ? ` Checkpoint positions are expected from the server's rules (micro-batch of ${fmt(rules.n_ubatch)} tokens, its default), not reported by it.` : "")} />
    </div>
  );
}

const MEMORY: Record<string, string> = { kv: "KV cache, attention", window: "KV cache, sliding window", state: "recurrent state" };
const MEMORY_HINT: Record<string, string> = {
  kv: "A key and a value per token of the context, in each attention layer: taken back from the cache up to where the reuse stopped, computed for the rest.",
  window: "A key and a value per token, but each of these layers keeps only the last tokens of its window: older ones are overwritten.",
  state: "A state of fixed size in each recurrent layer, whatever the length of the context. It cannot be cut back at any token: the server takes back a copy saved at a checkpoint, then updates it with the new tokens.",
};
const bytes = (n: number | null | undefined) => (n == null ? "?" : n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(2)} GiB` : n >= 2 ** 20 ? `${(n / 2 ** 20).toFixed(1)} MiB`
  : n >= 1024 ? `${(n / 1024).toFixed(1)} KiB` : `${Math.round(n)} B`);

/** one row per kind of memory: its layers, its size per token (or fixed), how much it held once the prompt was read,
 * how much was taken back from the cache and how much computed */
function MemoryTable({ m, call }: { m: Any; call: Any }) {
  const read = call.cache_read_tokens || 0, fresh = (call.tokens_in || 0) + (call.cache_creation_tokens || 0);
  const rows = m.memories.map((r: Any) => {
    const layers = `${r.layers} / ${m.layers}`;
    if (r.kind === "state") return [MEMORY.state, layers, "fixed", bytes(r.held), r.restored ? "copy from a checkpoint" : "started from zero", "updated by the new tokens", MEMORY_HINT.state];
    if (r.kind === "window") return [MEMORY.window, layers, bytes(r.per_token), bytes(r.held), `last ${fmt(r.window)} tokens kept`, "", MEMORY_HINT.window];
    return [MEMORY[r.kind] ?? r.kind, layers, bytes(r.per_token), bytes(r.held), `${fmt(read)} tok · ${bytes(r.reused)}`, `${fmt(fresh)} tok · ${bytes(r.computed)}`, MEMORY_HINT[r.kind]];
  });
  const types = m.memories.map((r: Any) => `${MEMORY[r.kind] ?? r.kind} in ${r.dtype} (${r.dtype_source})`).join(", ");
  return (
    <div className="my-2">
      <table className="dw-cost"><tbody>
        <tr className="head">{["memory", "layers", "per token", "after the prompt", "taken back", "computed"].map((h, i) => (i ? <td key={h}>{h}</td> : <th key={h}>{h}</th>))}</tr>
        {rows.map((r: string[], i: number) => <tr key={i} title={r[6]}>{r.slice(0, 6).map((v, j) => (j ? <td key={j}>{v}</td> : <th key={j}>{v}</th>))}</tr>)}
        {m.memories.length > 1 && m.held != null && <tr className="total"><th>total</th><td /><td /><td>{bytes(m.held)}</td><td /><td /></tr>}
      </tbody></table>
      <Explain text={`${m.architecture} model, ${m.layers} layers, read from the ${m.source}. Stored as: ${types}.${m.unknown.length ? ` Not worked out: ${m.unknown.join(", ")}.` : ""}`} />
    </div>
  );
}

// ---------- the input of a call by origin ----------
// Each block of the input by origin (who put it there, in which part of the request), split by what the cache did
// with it. Tokens are the engine's estimates per block, scaled so each zone adds up to what the API reported; what no
// block accounts for is "not identified". Hovering an origin (a row or a segment) lights it everywhere in the view.
type Src = { key: string; k: string; a: string; label: string };
function sourceOf(F: Flow, b: Any): Src {
  const a = F.K.authorKey(b.author);
  if (b.section === "tools") return { key: `tools ${b.author}`, k: "tools", a, label: a === "mcp" ? `tools of ${b.author.slice(4)}` : "tool definitions" };
  if (b.section === "system") return { key: "system", k: "system", a, label: "system prompt" };
  const label = ({ human: "your messages", model: "model replies", tool: "tool results" } as Record<string, string>)[a]
    ?? (a === "mcp" ? `output of ${b.author.slice(4)}` : `added by ${a === "client" ? F.K.C.short : b.author}`);
  return { key: `messages ${b.author}`, k: "messages", a, label };
}

async function inputParts(F: Flow, a: Any) {
  const here = a.call.seq, parts: { b: Any; zone: string }[] = [];
  if (a.delta) {
    const { steps } = await heldChain(F, a);
    for (const st of steps) {
      if (st.reply) parts.push({ b: replyPart(F, st.replyOf, st.reply, here), zone: "read" });
      parts.push(...st.blocks.map((b: Any) => ({ b, zone: "read" })));
    }
    if (a.held_reply_tokens) parts.push({ b: replyPart(F, a.previous, a.held_reply_tokens, here), zone: "write" });
  }
  parts.push(...a.blocks.filter((b: Any) => b.in_context && ZONES.some(([z]) => z === b.cache)).map((b: Any) => ({ b: { ...b, seq: here, shapeEv: a.record?.shape_event ?? null }, zone: b.cache })));
  return parts;
}

/** the chip of a block in the cache detail, as in the request as sent: the line of the round it was built from */
function OriginBadge({ b, ctx }: { b: Any; ctx: { x: Any; k: number } }) {
  const F = useFlow();
  if (b.pseudo) return b.event != null ? <SrcBadge ev={b.event} author="model" ctx={ctx} /> : <PlainBadge text="API" why="Held by the API: in no request" />;
  if (b.section === "tools" || b.section === "system") return b.shapeEv != null ? <SrcBadge ev={b.shapeEv} author="client" ctx={ctx} /> : <PlainBadge text="wire" why={`In no line of ${F.K.C.log}: only in the request.`} />;
  const parts = (b.parts || []).filter((p: Any) => p.event != null);
  if (b.event == null && parts.length) return <SrcBadge ev={parts[0].event} author={parts[0].layer || "client"} ctx={ctx} />;
  return <SrcBadge ev={b.event} author={b.author} ctx={ctx} target={blockText(b.seq, b)} />;
}

function OriginsView({ a, zone }: { a: Any; zone: string | null }) {
  const F = useFlow();
  const q = useQuery({ queryKey: ["input-parts", a.call.seq], queryFn: () => inputParts(F, a), staleTime: Infinity });
  const [lit, setLit] = useState<{ key: string; zone: string } | null>(null);
  if (a.missing) return <Note>{a.missing}</Note>;
  if (a.cache.certainty === "unknown") return <Note>The provider does not report which blocks it took back from the cache: no split by origin.</Note>;
  if (!q.data) return q.error ? <div className="dw-error">{(q.error as Error).message}</div> : <div className="text-fog">loading…</div>;
  const parts = q.data;
  const call = a.call, cost = call.cost, names = zoneNames(ZONES, a.cache.rule?.keeps);
  const reported: Record<string, number> = { read: call.cache_read_tokens || 0, write: call.cache_creation_tokens || 0, uncached: call.tokens_in || 0 };
  const found: Record<string, number> = { read: 0, write: 0, uncached: 0 };
  parts.forEach((p) => { found[p.zone] += p.b.tokens || 0; });
  // scaled to the API's count, unless the blocks found fall short of it (a chain not known in full): then as estimated
  const scale = Object.fromEntries(ZONES.map(([z]) => [z, found[z] && found[z] >= reported[z] * 0.98 ? reported[z] / found[z] : 1]));
  type Row = { src: Src; read: number; write: number; uncached: number; blocks: { b: Any; zone: string }[] };
  const rows = new Map<string, Row>();
  const add = (src: Src, z: string, t: number, b?: Any) => {
    if (!rows.has(src.key)) rows.set(src.key, { src, read: 0, write: 0, uncached: 0, blocks: [] });
    const r = rows.get(src.key)!;
    (r as Any)[z] += t;
    if (b) r.blocks.push({ b, zone: z });
  };
  parts.forEach((p) => add(sourceOf(F, p.b), p.zone, (p.b.tokens || 0) * scale[p.zone], p.b));
  for (const [z] of ZONES) {
    const rest = reported[z] - found[z] * scale[z];
    if (rest >= 1) add({ key: "unknown", k: "none", a: "none", label: "not identified" }, z, rest);
  }
  const rate = (z: string) => (cost && reported[z] ? cost[z] / reported[z] : 0);
  const input = reported.read + reported.write + reported.uncached || 1;
  const list = [...rows.values()].map((r) => ({ ...r, tokens: r.read + r.write + r.uncached, usd: ZONES.reduce((s, [z]) => s + (r as Any)[z] * rate(z), 0) }))
    .sort((x, y) => y.tokens - x.tokens);
  const ctx = F.rounds.get(call.seq) ?? { x: null, k: 0 };
  const zonesOf = (r: Any) => ZONES.filter(([z]) => r[z] >= 0.5).map(([z]) => z);
  // what is lit: an origin (all its parts), one zone of it, or (hovered on the cache bars) one zone across every origin
  const hl = lit ?? (zone && ZONES.some(([k]) => k === zone) ? { key: "*", zone } : null);
  const on = (key: string, z: string | null, zones?: string[]) => !!hl && (hl.key === "*" ? (z === hl.zone || !!zones?.includes(hl.zone)) : key === hl.key && (!hl.zone || !z || z === hl.zone));
  const hover = (e: React.MouseEvent) => {
    const n = (e.target as HTMLElement).closest<HTMLElement>("[data-origin]");
    setLit(n ? { key: n.dataset.origin!, zone: n.dataset.zone ?? "" } : null);
  };
  const seg = (src: Src, z: string | null, extra: string, style?: React.CSSProperties, title?: string, zones?: string[]) => (
    <span className={cn("dw-oseg", extra, on(src.key, z, zones) && "on")} data-a={src.a} data-k={src.k} data-origin={src.key} data-zone={z ?? undefined} style={style} title={title} />
  );
  return (
    <div className={cn("dw-origins", hl && "hl")} onMouseOver={hover} onMouseLeave={() => setLit(null)}>
      {names.map(([z, name]) => !reported[z] ? null : (
        <div key={z} className="dw-bar-row">
          <span className="dw-bar-title" data-zone={z}><i className={`dw-fill ${z} mr-1 inline-block h-2.5 w-2.5 p-0 align-[-1px]`} />{name} · {size(reported[z])}</span>
          <span className="dw-bar">{list.map((r) => (r as Any)[z] < 0.5 ? null : <span key={r.src.key} className="contents">
            {seg(r.src, z, "", { width: `${Math.max(((r as Any)[z] / reported[z]) * 100, 0.4)}%` },
              `${r.src.label}: ${fmt(Math.round((r as Any)[z]))} tok, ${pct((r as Any)[z], reported[z])} of ${name}${cost ? ` · ${usd((r as Any)[z] * rate(z))}` : ""}`)}</span>)}</span>
        </div>
      ))}
      <div className="dw-bar-legend dw-olegend">{list.map((r) => (
        <span key={r.src.key} data-origin={r.src.key} title={`${r.src.label}: ≈${fmt(Math.round(r.tokens))} tokens, ${pct(r.tokens, input)} of the input (estimated per block)`}>
          <i className={cn("dw-oseg mr-1", on(r.src.key, null, zonesOf(r)) && "on")} data-a={r.src.a} data-k={r.src.k} />{r.src.label}: ≈{size(Math.round(r.tokens))} tok
        </span>
      ))}</div>
      <div className="dw-orow-head"><span /><span>origin</span><span>in cache</span><span>new, stored</span><span>{a.cache.rule?.keeps === "all" ? "new, kept" : "not stored"}</span><span>API price</span></div>
      {list.map((r) => {
        const cells = (
          <>
            <i className={cn("dw-oseg", on(r.src.key, null, zonesOf(r)) && "on")} data-a={r.src.a} data-k={r.src.k} data-origin={r.src.key} />
            <span className="dw-label">{r.src.label}</span>
            {ZONES.map(([z]) => <span key={z} className={`dw-onum ${z}`}>{(r as Any)[z] >= 0.5 ? size(Math.round((r as Any)[z])) : "·"}</span>)}
            <span className="dw-onum">{cost ? usd(r.usd) : ""}</span>
          </>
        );
        const title = `${pct(r.tokens, input)} of the input${r.blocks.length ? `, ${plural(r.blocks.length, "block")}: open to list them` : ""}`;
        if (!r.blocks.length) return <div key={r.src.key} className={cn("dw-orow-flat", on(r.src.key, null, zonesOf(r)) && "on")} data-origin={r.src.key} title={title}>{cells}</div>;
        return (
          <div key={r.src.key} data-origin={r.src.key} title={title}>
            <Drawer cls={cn("dw-orow", on(r.src.key, null, zonesOf(r)) && "on")} head={cells}>
              {() => names.flatMap(([z, name]) => {
                const mine = r.blocks.filter((x) => x.zone === z);
                if (!mine.length) return [];
                return [
                  <div key={z} className={`dw-ozone ${z}`} data-origin={r.src.key} data-zone={z}>{name} · {size(Math.round((r as Any)[z]))} tok</div>,
                  ...mine.map(({ b }, i) => (
                    <div key={`${z}${i}`} data-origin={r.src.key} data-zone={z}>
                      <WireRow badges={<OriginBadge b={b} ctx={ctx} />}>{b.pseudo ? <PseudoItem b={b} /> : <BlockItem b={b} seq={b.seq} />}</WireRow>
                    </div>
                  )),
                ];
              })}
            </Drawer>
          </div>
        );
      })}
    </div>
  );
}

// ---------- the gateway a call went through ----------
export const gatewayName = (F: Flow, c: Any) => F.gateways.get(c.gateway)?.name ?? c.gateway;
const vendorName = (F: Flow, c: Any) => F.vendors.get(c.vendor) ?? c.vendor;

/** what the gateway did to the call, as small tags on the head of its round */
export function GatewayTags({ c }: { c: Any }) {
  const F = useFlow();
  if (!c.gateway) return null;
  const title = [`went through ${gatewayName(F, c)}`, c.gateway_model ? `asked for: ${c.gateway_model}` : null, c.model ? `answered by: ${c.model}${c.vendor ? ` (${vendorName(F, c)})` : ""}` : null,
    c.gateway_overhead_ms != null ? `time it added: ${secs(c.gateway_overhead_ms)}` : null].filter(Boolean).join("\n");
  return (
    <>
      <span className="gateway-tag" title={title}>via {gatewayName(F, c)}</span>
      {c.gateway_cache_hit && <span className="dw-tag" title="Answered from the gateway's own cache: no provider was called">from its cache</span>}
      {c.gateway_retries > 0 && <span className="dw-tag">{c.gateway_retries} {c.gateway_retries === 1 ? "retry" : "retries"}</span>}
      {c.gateway_fallbacks > 0 && <span className="dw-tag">{c.gateway_fallbacks} {c.gateway_fallbacks === 1 ? "fallback" : "fallbacks"}</span>}
    </>
  );
}

/** one sentence on the VIA line: what was asked for and what answered, the time it added, its price */
export const viaGist = (F: Flow, c: Any) => [c.gateway_model && c.gateway_model !== c.model ? `${c.gateway_model} → ${c.model ?? "?"}` : c.model ?? "",
  c.vendor ? vendorName(F, c) : null, c.gateway_overhead_ms != null ? `+${secs(c.gateway_overhead_ms)}` : null, c.gateway_cost != null ? usd(c.gateway_cost) : null].filter(Boolean).join(" · ");

/** the gateway's side of one call: asked for and answered by, where it went, its price against LucidIA's, the time it
 * added, its retries and its cache; then the rest of what it says, as it names it */
export function ViaView({ c }: { c: Any }) {
  const F = useFlow();
  const g = F.gateways.get(c.gateway) ?? { name: c.gateway, labels: {} };
  const detail = c.gateway_detail ?? {};
  const rows: [string, string, string?][] = [];
  const add = (label: string, value: unknown, title?: string) => { if (value != null && value !== "") rows.push([label, String(value), title]); };
  add("asked for", c.gateway_model, "the model the harness named: often an alias the gateway maps to a deployment");
  add("answered by", c.model ? `${c.model}${c.vendor ? ` · ${vendorName(F, c)}` : ""}` : null, "the model in the response, and the provider the gateway routed to");
  for (const key of ["api_base", "model_id", "model_group"]) add(g.labels[key] ?? key, detail[key]);
  const own = c.cost?.total;
  add(`price by ${g.name}`, c.gateway_cost != null ? usd(c.gateway_cost) : null, "from the gateway's own price list: a header of the answer, or the usage of a stream when it puts it there");
  add("price by LucidIA", own != null ? usd(own) : null, "from LucidIA's price list (settings, model prices)");
  if (c.gateway_cost != null && own != null && Math.abs(c.gateway_cost - own) > 1e-9) {
    const gap = c.gateway_cost - own;
    add("difference", `${gap > 0 ? "+" : "−"}${usd(Math.abs(gap))} (${own ? `${gap > 0 ? "+" : "−"}${Math.abs(Math.round((gap / own) * 100))} %` : "no LucidIA price"})`,
      "two price lists, two versions of the same call: a model priced differently, or a cache count read differently");
  }
  add("time it added", c.gateway_overhead_ms != null ? secs(c.gateway_overhead_ms) : null, "its own work (routing, keys, logging), not the provider's time");
  add("its whole time", detail.response_duration_ms != null ? secs(detail.response_duration_ms) : null);
  add("seen by the harness", c.ms != null ? secs(c.ms) : null, "from the request leaving to the whole response received");
  add("retries", c.gateway_retries, "times it tried again behind this call");
  add("fallbacks", c.gateway_fallbacks, "other models it fell back to behind this call");
  add("answered from its cache", c.gateway_cache_hit ? "yes: no provider was called" : null);
  add("its call id", c.gateway_call_id, "find the call in its logs and its pages");
  const shown = new Set(["api_base", "model_id", "model_group", "response_duration_ms"]);
  for (const [key, value] of Object.entries(detail)) if (!shown.has(key)) add(g.labels[key] ?? key, typeof value === "object" ? JSON.stringify(value) : value);
  return (
    <>
      <table className="dw-cost"><tbody>{rows.map(([l, v, t]) => <tr key={l}><th title={t}>{l}</th><td>{v}</td></tr>)}</tbody></table>
      <Explain text={`What ${g.name} says of this call: the request as sent and the response are the ones the harness exchanged with it. Its own calls to the provider are not seen.`} />
    </>
  );
}

export function CostView({ c }: { c: Any }) {
  const F = useFlow();
  const cost = c.cost;
  if (!cost && c.gateway_cost != null) return <p className="text-dense text-fog">No price known for the model {c.model} in LucidIA's lists. {gatewayName(F, c)} reports {usd(c.gateway_cost)} for this call.</p>;
  if (!cost) return <p className="text-dense text-fog">{c.context == null ? "No token count reported for this call." : `No price known for the model ${c.model}.`}</p>;
  const input = c.context || 0, base = input ? cost.no_cache / input : 0;  // $ per input token at the base price
  const rate = (value: number, t: number) => (t && base ? `×${+(value / t / base).toFixed(2)} input price` : "");
  const row = (cells: string[], cls?: string) => <tr className={cls}>{cells.map((v, i) => (i ? <td key={i}>{v}</td> : <th key={i}>{v}</th>))}</tr>;
  return (
    <>
      <table className="dw-cost"><tbody>
        {row(["", "tokens", "price", ""], "head")}
        {row(["already in cache, read again", fmt(c.cache_read || 0), usd(cost.read), rate(cost.read, c.cache_read)])}
        {row(["new, stored in the cache", fmt(c.cache_write || 0), usd(cost.write), rate(cost.write, c.cache_write)])}
        {row([newName(c.cache_keeps), fmt(c.uncached || 0), usd(cost.uncached), rate(cost.uncached, c.uncached)])}
        {row(["output", fmt(c.out || 0), usd(cost.output), ""])}
        {row(["total", "", usd(cost.total), ""], "total")}
      </tbody></table>
      <Explain text={`Without any cache the same input would cost ${usd(cost.no_cache)} instead of ${usd(cost.read + cost.write + cost.uncached)}.`
        + (cost.write_1h_known ? "" : " Cache writes are priced as 5 min writes: their 1 h share is unknown for this call.")} />
      {c.gateway_cost != null && <Explain text={`${gatewayName(F, c)} reports ${usd(c.gateway_cost)} for this call, from its own price list; LucidIA works out ${usd(cost.total)} from its own (settings, model prices).`} />}
    </>
  );
}

// ---------- exact token counts (on demand) ----------
// What the provider's counting endpoint says of a round, beside what its usage reported: the whole context rebuilt
// (a thread the provider holds is followed back call by call), counted on a click, kept.
const gapText = (counted: number | null | undefined, reported: number | null | undefined) => {
  if (counted == null || reported == null) return "";
  const gap = counted - reported;
  return `${gap > 0 ? "+" : ""}${fmt(gap)}${reported ? ` (${gap > 0 ? "+" : ""}${(100 * gap / reported).toFixed(1)}%)` : ""}`;
};
const gapClass = (counted: number | null | undefined, reported: number | null | undefined) => (counted != null && reported && Math.abs(counted - reported) / reported > 0.02 ? "dw-count-gap" : "");

function CountResult({ r, again }: { r: Any; again: () => void }) {
  const lines: [string, number, number][] = [["already in cache: the input of the round before", r.reported.read, r.counted.before],
    ["new: the reply before, and what this round adds", r.reported.added, r.counted.added], ["total context", r.reported.total, r.counted.total]];
  return (
    <>
      <table className="dw-cost dw-count"><tbody>
        <tr className="dw-count-head"><th /><td>reported (usage)</td><td>counted (count_tokens)</td><td>gap</td></tr>
        {lines.map(([name, reported, counted]) => counted == null && name !== "total context" ? null : (
          <tr key={name} className={name === "total context" ? "total" : undefined}><th>{name}</th><td>{reported != null ? fmt(reported) : ""}</td>
            <td>{counted != null ? fmt(counted) : ""}</td><td className={gapClass(counted, reported)}>{gapText(counted, reported)}</td></tr>
        ))}
      </tbody></table>
      {r.setup != null && <Explain text={`Of it, the setup (system prompt and tool definitions): ${fmt(r.setup)} tokens.`} />}
      <Explain text={`Context rebuilt from ${plural(r.chain.length, "call")} of the thread (${plural(r.messages, "message")}), counted ${new Date(r.at).toLocaleString("fr-FR")} with ${r.credentials}.`
        + (r.counted.before == null ? " The first call of its thread: no round before it to compare the cache with." : "")} />
      {r.notes?.length > 0 && <ul className="ml-4 list-disc text-dense text-fog">{r.notes.map((n: string, i: number) => <li key={i}>{n}</li>)}</ul>}
      <button type="button" className="dw-view-btn" title="Ask the provider again (the result replaces this one)" onClick={again}>count again</button>
    </>
  );
}

export function CountView({ c }: { c: Any }) {
  const queries = useQueryClient();
  const key = ["count-round", c.seq];
  const kept = useQuery({ queryKey: key, queryFn: () => get<Any>(`/api/count/round/${c.seq}`) });
  const ask = useMutation({
    mutationFn: (force: boolean) => send<Any>("POST", `/api/count/round/${c.seq}${force ? "?force=true" : ""}`, undefined, "count"),
    onSuccess: (d) => queries.setQueryData(key, d),
  });
  if (ask.isPending) return <p className="text-dense text-fog">counting… (a few requests to the provider)</p>;
  if (ask.error) return <><div className="dw-error">{(ask.error as Error).message}</div><button type="button" className="dw-view-btn" onClick={() => ask.mutate(true)}>try again</button></>;
  if (kept.error) return <div className="dw-error">{(kept.error as Error).message}</div>;
  const count = kept.data?.count;
  if (!kept.data) return <div className="text-fog">loading…</div>;
  if (count?.counted?.total != null && count.setup != null) return <CountResult r={count} again={() => ask.mutate(true)} />;
  return (
    <>
      <Explain text="Ask the provider to count this round exactly: its whole context is rebuilt and sent to its counting endpoint with the credentials of this machine (free, a few requests). The result is compared with what the usage reported, zone by zone, and kept." />
      <button type="button" className="dw-view-btn" onClick={() => ask.mutate(false)}>count this round</button>
    </>
  );
}

/** the rounds of the session counted so far (the toolbar's button counts the others): reported, counted, gap */
export function SessionCounts({ data }: { data: Any }) {
  const counted = data.rounds.filter((r: Any) => r.counted?.total != null);
  if (!data.rounds.some((r: Any) => r.counted || r.error)) return null;
  const gaps = counted.map((r: Any) => (r.reported.total ? (r.counted.total - r.reported.total) / r.reported.total : 0));
  const worst = gaps.length ? Math.max(...gaps.map(Math.abs)) : 0;
  return (
    <Drawer id="counts" cls="dw-round dw-count-card mb-2" head={<><b className="dw-round-name">exact token counts</b>
      <span className="dw-words">{counted.length} of {plural(data.rounds.length, "round")} counted{counted.length ? ` · largest gap ${(100 * worst).toFixed(1)}%` : ""}{data.left ? ` · ${data.left} left` : ""}</span></>}>
      {() => (
        <table className="dw-cost dw-count"><tbody>
          <tr className="dw-count-head"><th>round</th><td>reported</td><td>counted</td><td>gap</td></tr>
          {data.rounds.map((r: Any) => (
            <tr key={r.seq}><th><SeqLink seq={r.seq} /><span className="text-fog"> {time(r.at)}</span></th>
              <td>{r.reported.total != null ? fmt(r.reported.total) : ""}</td><td>{r.counted ? fmt(r.counted.total) : r.error ? "failed" : "not counted"}</td>
              <td className={r.counted ? gapClass(r.counted.total, r.reported.total) : undefined}>{r.counted ? gapText(r.counted.total, r.reported.total) : r.error || ""}</td></tr>
          ))}
        </tbody></table>
      )}
    </Drawer>
  );
}
