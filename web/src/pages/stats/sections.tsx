// The sections of Stats, in the order a reader asks: when do I work, where does the money go, which sessions, how fast,
// with which tools, how full is the context, where could I save, the records, then what the proxy saw. Each from its
// part of /api/stats (analysis/stats.py) or /api/integrations (the traffic). How a figure is counted is in the tooltip
// of its ⓘ, never written on the page.
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Segmented, Switch } from "@/components/ui/marks";
import { int } from "@/lib/format";
import { Bars, Chart, Heatmap, Legend, None, serie, Split, ZONE, type Line } from "./charts";
import { Block, compact, decimals, dur, Grid, Kpis, millis, plural, price, RowLink, Section, SessionLink, share, stamp, Table, type Any } from "./parts";

const day = (iso: string) => iso.slice(5);
const shareOf = (part: number | null | undefined, whole: number | null | undefined) => share(whole && part != null ? part / whole : null);
/** a model id without its gateway prefix and date suffix, for a narrow column: "mistral/mistral-large-latest" → "mistral-large-latest" */
const shortModel = (m: string) => m.split("/").at(-1)!.replace(/-\d{8}$/, "");
/** the last folder of a path, the whole path in the tooltip */
const folder = (p: string | null | undefined) => (p ? <span title={p}>{p.replace(/\/+$/, "").split("/").at(-1)}</span> : null);

//#### [activity] ####
type Measure = "cost" | "prompts" | "active" | "calls";
const MEASURES: { id: Measure; label: string }[] = [
  { id: "cost", label: "Price" }, { id: "prompts", label: "Messages" }, { id: "active", label: "Time at work" }, { id: "calls", label: "Model calls" },
];

export function Activity({ d }: { d: Any }) {
  const [measure, setMeasure] = useState<Measure>("cost");
  const u = d.usage, sp = u.split, c = d.cost;
  const models: string[] = [...new Set<string>(c.daily.flatMap((r: Any) => Object.keys(r.by_model)))];
  const color = (m: string) => serie(models.indexOf(m));
  const byDay: Record<string, Any> = Object.fromEntries(c.daily.map((r: Any) => [r.day, r]));
  const columns = u.days.map((r: Any) => ({
    label: day(r.day),
    parts: measure === "cost" ? Object.entries(byDay[r.day]?.by_model ?? {}).map(([m, v]) => ({ value: v as number, color: color(m), name: shortModel(m) }))
      : [{ value: measure === "prompts" ? r.prompts : measure === "active" ? r.active_s / 60 : r.calls, color: serie(measure === "active" ? 6 : 0) }],
  }));
  const y = measure === "cost" ? price : measure === "active" ? (v: number) => `${decimals(v, 0)} min` : (v: number) => int(Math.round(v));
  return (
    <Section id="activity" title="Activity">
      <Block title="Per day" end={<Segmented label="What to show per day" value={measure} options={MEASURES} onChange={setMeasure} />}
        why={measure === "active" ? "Every gap under 5 minutes between two events of a session, credited to the day it ended on" : measure === "cost" ? "The provider's API list price, by model" : undefined}>
        {u.days.length ? <>
          <Chart kind="columns" height={200} y={y} columns={columns} />
          {measure === "cost" && <Legend items={models.map((m) => [shortModel(m), color(m)])} />}
        </> : <None />}
      </Block>
      <Grid>
        <Block title="Calls by weekday and hour" why="Local time. A cell: the model calls sent in that hour of the week"><Heatmap matrix={u.heatmap} unit="call" /></Block>
        <Block title="Where the time at work goes" why="Rough: calls the agent runs in parallel (subagents) are not counted twice, but hooks and tools that overlap a reply are">
          <Split parts={[
            { label: "waiting for the model", value: sp.model_s, color: serie(0), text: dur(sp.model_s) },
            { label: "tools", value: sp.tools_s, color: serie(1), text: dur(sp.tools_s) },
            { label: "hooks", value: sp.hooks_s, color: serie(2), text: dur(sp.hooks_s) },
            { label: "you, mostly", value: sp.other_s, color: serie(7), text: dur(sp.other_s) },
          ]} />
          <div className="mt-4">
            <Kpis items={[
              ["time per message", dur(u.turns.duration_p50_s), `p95 ${dur(u.turns.duration_p95_s)}`, "Median, from the message you typed to the agent's last answer"],
              ["model rounds per message", decimals(u.turns.rounds_avg), `max ${int(u.turns.rounds_max)}`, "Average of the main loop's calls between two messages you typed"],
            ]} />
          </div>
        </Block>
      </Grid>
    </Section>
  );
}

//#### [spending] ####
export function Spending({ d }: { d: Any }) {
  const c = d.cost, t = c.tokens, total = c.cost.total;
  const zones: [string, keyof typeof ZONE][] = [["cache read", "read"], ["cache write", "write"], ["uncached", "uncached"], ["output", "output"]];
  return (
    <Section id="spending" title="Spending">
      <Kpis items={[
        ["API price", price(total), null, "The provider's API list price (System › Prices), per cache status: not what a plan or a subscription bills"],
        ["without the cache", price(c.no_cache + c.cost.output), null, "Every input token at the base price"],
        ["saved by the cache", price(c.saving), c.saving != null && c.no_cache ? `${share(c.saving / c.no_cache)} of the input price` : null],
        ...(c.calls_unpriced ? [["calls without a price", int(c.calls_unpriced), "no price row for their model", "On a model with no price row (System › Prices): not in the price"]] as [string, string, string, string][] : []),
      ]} />
      <Grid>
        <Block title="By provider" why="Who ran the model, and the gateway the call went through">
          <Table rows={c.providers} cols={[
            { h: "provider", get: (r: Any) => r.provider },
            { h: "via", get: (r: Any) => r.via ?? "direct" },
            { h: "calls", num: true, get: (r: Any) => int(r.calls) },
            { h: "cache hit", num: true, get: (r: Any) => share(r.hit) },
            { h: "price", num: true, get: (r: Any) => (r.unpriced === r.calls ? <span title="No price row for its models">∅</span> : price(r.cost)) },
            { h: "share", num: true, get: (r: Any) => shareOf(r.cost, total) },
          ]} />
        </Block>
        <Block title="By harness" why="The harness whose session the call belongs to, as its log says. ∅: a call no harness log tells of">
          <Table rows={c.harnesses} cols={[
            { h: "harness", get: (r: Any) => r.harness ?? <span className="text-fog" title="Calls whose session no harness log read by LucidIA tells of">no log read</span> },
            { h: "calls", num: true, get: (r: Any) => int(r.calls) },
            { h: "output", num: true, get: (r: Any) => compact(r.output) },
            { h: "price", num: true, get: (r: Any) => (r.unpriced === r.calls ? null : price(r.cost)) },
            { h: "share", num: true, get: (r: Any) => shareOf(r.cost, total) },
          ]} />
        </Block>
      </Grid>
      <Block title="By model">
        <Table rows={c.models} cols={[
          { h: "model", get: (r: Any) => <span title={r.model}>{r.model ? shortModel(r.model) : null}</span> },
          { h: "provider", get: (r: Any) => r.provider },
          { h: "calls", num: true, get: (r: Any) => int(r.calls) },
          { h: "uncached in", num: true, get: (r: Any) => compact(r.tokens_in) },
          { h: "cache read", num: true, get: (r: Any) => compact(r.read) },
          { h: "cache write", num: true, get: (r: Any) => compact(r.write) },
          { h: "output", num: true, get: (r: Any) => compact(r.output) },
          { h: "price", num: true, get: (r: Any) => (r.unpriced === r.calls ? <span title="No price row for this model">∅</span> : price(r.cost)) },
          { h: "share", num: true, get: (r: Any) => shareOf(r.cost, total) },
        ]} />
      </Block>
      <Grid>
        <Block title="Input and output, by cache status" why="Top: shares of the tokens. Bottom: shares of the price. A token read from the cache costs a fraction of one written. Tokens are the provider's own counts; a value it did not give is ∅, never 0">
          <div className="flex flex-col gap-4">
            <div><div className="mb-1 text-meta text-fog">tokens</div><Split parts={zones.map(([label, z]) => ({ label, value: t[z], color: ZONE[z], text: compact(t[z]) }))} /></div>
            <div><div className="mb-1 text-meta text-fog">price</div><Split parts={zones.map(([label, z]) => ({ label, value: c.cost[z], color: ZONE[z], text: price(c.cost[z]) }))} /></div>
          </div>
        </Block>
        <Block title="By kind of call" why="The role the harness gives the call: main loop, titles and summaries (auxiliary), subagents, compaction of the context">
          <Table rows={c.classes} cols={[
            { h: "kind", get: (r: Any) => r.class },
            { h: "calls", num: true, get: (r: Any) => int(r.calls) },
            { h: "output", num: true, get: (r: Any) => compact(r.output) },
            { h: "price", num: true, get: (r: Any) => price(r.cost) },
            { h: "share", num: true, get: (r: Any) => shareOf(r.cost, total) },
          ]} />
        </Block>
      </Grid>
    </Section>
  );
}

//#### [sessions] ####
type Order = "cost" | "first" | "active";
const ORDERS: { id: Order; label: string }[] = [{ id: "cost", label: "Dearest" }, { id: "first", label: "Latest" }, { id: "active", label: "Longest work" }];
const SHOWN = 25;

export function Sessions({ d }: { d: Any }) {
  const u = d.usage;
  const [order, setOrder] = useState<Order>("cost");
  const [auto, setAuto] = useState(false);
  const [all, setAll] = useState(false);
  const rows = (u.sessions as Any[]).filter((s) => auto || s.prompts)
    .sort((a, b) => (order === "first" ? b.first.localeCompare(a.first) : (b[order === "cost" ? "cost" : "active_s"] ?? -1) - (a[order === "cost" ? "cost" : "active_s"] ?? -1)));
  const tools = (
    <span className="flex items-center gap-3">
      {u.sessions_auto > 0 && (
        <label className="flex cursor-pointer items-center gap-2" title={`${plural(u.sessions_auto, "session")} with no message typed (a hook, a script, a scheduled job): ${price(u.sessions_auto_cost)}`}>
          <Switch checked={auto} onCheckedChange={setAuto} />{plural(u.sessions_auto, "automatic session")}
        </label>
      )}
      <Segmented label="Order" value={order} options={ORDERS} onChange={setOrder} />
    </span>
  );
  return (
    <Section id="sessions" title="Sessions">
      <Block title={plural(u.sessions_typed, "session")} end={tools} why="The sessions where you typed at least one message">
        <Table rows={all ? rows : rows.slice(0, SHOWN)} cols={[
          { h: "session", get: (r: Any) => <SessionLink r={r} /> },
          { h: "started", get: (r: Any) => stamp(r.first) },
          { h: "work", num: true, get: (r: Any) => dur(r.active_s), title: "Gaps under 5 minutes between two of its events" },
          { h: "messages", num: true, get: (r: Any) => int(r.prompts) },
          { h: "tools", num: true, get: (r: Any) => int(r.tool_calls) },
          { h: "price", num: true, get: (r: Any) => price(r.cost) },
          { h: "cache hit", num: true, get: (r: Any) => share(r.hit) },
          { h: "max context", num: true, get: (r: Any) => compact(r.max_context) },
          { h: "harness", get: (r: Any) => [r.harness, r.interface].filter(Boolean).join(" · ") || null },
          { h: "project", get: (r: Any) => folder(r.project) },
          { h: "models", get: (r: Any) => (r.models.length ? <span title={r.models.join("\n")}>{r.models.slice(0, 2).map(shortModel).join(", ")}{r.models.length > 2 ? ` +${r.models.length - 2}` : ""}</span> : null) },
        ]} />
        {rows.length > SHOWN && (
          <div className="mt-2"><Button onClick={() => setAll(!all)}>{all ? `First ${SHOWN}` : `All ${int(rows.length)}`}</Button></div>
        )}
      </Block>
    </Section>
  );
}

//#### [speed] ####
export function Speed({ d }: { d: Any }) {
  const p = d.speed;
  return (
    <Section id="speed" title="Speed">
      <Kpis items={[
        ["latency p50", dur(p.latency.p50), `p95 ${dur(p.latency.p95)}`, "Whole call, request sent to last byte received. The time to the first token is not stored for a provider's API"],
        ["slowest call", dur(p.latency.max)],
        ["output tok/s", decimals(p.tps_p50, 0), null, "Median of output tokens over the whole call, the wait for the first token included. Calls under 20 output tokens are left out"],
        ["calls in error", share(p.error_share, 1), p.errors[0] ? `mostly ${p.errors[0].status}` : null, "Model calls the provider or the gateway answered with an error"],
      ]} />
      <Grid>
        <Block title="Latency of a call" why="Seconds, request sent to last byte received">
          <Chart kind="columns" columns={p.buckets.map((b: Any) => ({ label: b.label.replace(" s", ""), parts: [{ value: b.calls, color: serie(0) }] }))} />
        </Block>
        <Block title="Latency against output tokens">
          {p.scatter.points.length ? <>
            <Chart kind="dots" height={220} y={(v) => `${decimals(v, 0)} s`} x={(v) => `${compact(v)} out`}
              dots={p.scatter.points.map(([out, lat, m]: number[]) => ({ x: out, y: lat, color: serie(m), title: `${p.scatter.models[m]}: ${int(out)} tokens out in ${dur(lat)}` }))} />
            <Legend items={p.scatter.models.map((m: string, i: number) => [shortModel(m), serie(i)])} />
          </> : <None />}
        </Block>
      </Grid>
      <Block title="By model" why="A local server gives its own prefill and generation times; a provider's API, only the whole call">
        <Table rows={p.models} cols={[
          { h: "model", get: (r: Any) => <span title={r.model}>{shortModel(r.model)}</span> },
          { h: "calls", num: true, get: (r: Any) => int(r.calls) },
          { h: "latency p50", num: true, get: (r: Any) => dur(r.p50) },
          { h: "p95", num: true, get: (r: Any) => dur(r.p95) },
          { h: "slowest", num: true, get: (r: Any) => dur(r.max) },
          { h: "output tok/s", num: true, get: (r: Any) => decimals(r.tps_p50, 0), title: "Median of output tokens over the whole call, the wait for the first token included: under the speed the model streams at. Calls under 20 output tokens are left out" },
          { h: "slowest 10%", num: true, get: (r: Any) => decimals(r.tps_p10, 0), title: "Output tokens/s that 9 calls in 10 beat" },
          ...(p.local ? [
            { h: "generation tok/s", num: true, get: (r: Any) => decimals(r.gen_tps, 0), title: "From the server's own timings" },
            { h: "prefill tok/s", num: true, get: (r: Any) => decimals(r.prefill_tps, 0), title: "Prompt tokens computed per second, from the server's own timings" },
          ] : []),
        ]} />
      </Block>
      <Grid>
        <Block title="By kind of call">
          <Table rows={p.classes} cols={[
            { h: "kind", get: (r: Any) => r.class }, { h: "calls", num: true, get: (r: Any) => int(r.calls) },
            { h: "p50", num: true, get: (r: Any) => dur(r.p50) }, { h: "p95", num: true, get: (r: Any) => dur(r.p95) }, { h: "slowest", num: true, get: (r: Any) => dur(r.max) },
          ]} />
        </Block>
        <Block title="Errors" why="Model calls only, by the status of the answer">
          <Table rows={p.errors} cols={[{ h: "status", get: (r: Any) => String(r.status) }, { h: "calls", num: true, get: (r: Any) => int(r.calls) }]} />
        </Block>
      </Grid>
    </Section>
  );
}

//#### [tools] ####
export function Tools({ d }: { d: Any }) {
  const t = d.tools, o = d.overview;
  const pairs = (rows: [string, number][], color: string, path = false) => <Bars color={color} rows={rows.map(([k, v]) => ({ label: k, value: v, path }))} />;
  return (
    <Section id="tools" title="Tools">
      <Kpis items={[
        ["tool calls", int(o.tool_calls)],
        ["per message", decimals(o.prompts ? o.tool_calls / o.prompts : null), null, "Tool calls for each message you typed"],
        ["by subagents", share(t.subagent_share)],
        ["hook time", dur(t.hook_time_s), null, "Sum of the runs the harness timed (an asynchronous hook is not)"],
        ["tool results", `${compact(t.result_chars)} chars`, null, "What went back to the model"],
      ]} />
      <Block title="Tools">
        <Table rows={t.tools} cols={[
          { h: "tool", get: (r: Any) => r.name },
          { h: "kind", get: (r: Any) => r.kind || "" },
          { h: "calls", num: true, get: (r: Any) => int(r.calls) },
          { h: "failed", num: true, get: (r: Any) => (r.errors ? `${int(r.errors)} (${share(r.error_rate)})` : "0") },
          { h: "p50", num: true, get: (r: Any) => dur(r.p50), title: "Time the tool ran, as the harness reports it with the next call" },
          { h: "p95", num: true, get: (r: Any) => dur(r.p95) },
          { h: "total time", num: true, get: (r: Any) => dur(r.total_s || null) },
          { h: "result size", num: true, get: (r: Any) => `${compact(r.chars_avg && Math.round(r.chars_avg))} chars`, title: "Average size of what it returned" },
        ]} />
      </Block>
      <Grid>
        <Block title="Skills and agents run">
          <Bars rows={[...t.skills.map(([k, v]: [string, number]) => ({ label: `skill · ${k}`, value: v })), ...t.agents.map(([k, v]: [string, number]) => ({ label: `agent · ${k}`, value: v, color: serie(2) }))]} />
        </Block>
        <Block title="Calls by MCP server">
          <Table rows={t.servers} cols={[
            { h: "server", get: (r: Any) => r.server }, { h: "calls", num: true, get: (r: Any) => int(r.calls) },
            { h: "tools", num: true, get: (r: Any) => int(r.tools) }, { h: "failed", num: true, get: (r: Any) => int(r.errors) },
          ]} />
        </Block>
      </Grid>
      <Grid>
        <Block title="Files read most">{pairs(t.files_read, serie(6), true)}</Block>
        <Block title="Files edited most">{pairs(t.files_edited, serie(1), true)}</Block>
      </Grid>
      <Grid>
        <Block title="Programs run" why="The program each part of a command runs (a && b | c: a, b and c). cd, export and variable assignments are not counted">{pairs(t.commands, serie(1))}</Block>
        <Block title="File types touched">{pairs(t.extensions, serie(4))}</Block>
      </Grid>
      <Block title="Hooks" why="Sorted by the time they added. Only the runs the harness timed count">
        <Table rows={t.hooks.slice(0, 12)} cols={[
          { h: "hook", get: (r: Any) => r.name },
          { h: "runs", num: true, get: (r: Any) => int(r.runs) },
          { h: "failed", num: true, get: (r: Any) => int(r.failed) },
          { h: "average", num: true, get: (r: Any) => millis(r.avg_ms), title: "Over the runs that were timed (an asynchronous hook is not)" },
          { h: "p95", num: true, get: (r: Any) => millis(r.p95_ms) },
          { h: "total", num: true, get: (r: Any) => dur(r.total_s || null) },
        ]} />
      </Block>
    </Section>
  );
}

//#### [context] ####
export function Context({ d }: { d: Any }) {
  const c = d.context, q = c.quota, f = c.fill;
  const win = Math.max(0, ...c.series.map((r: Any) => r.window || 0));
  const quota = q.latest ? q.points.map(([t, u5, u7]: [string, number, number | null]) => [new Date(t).getTime(), u5, u7] as const) : [];
  const quotaLines: Line[] = q.latest ? [{ label: "5 hours", color: serie(0), points: quota.map((p: Any) => [p[0], p[1]]) }] : [];
  if (quota.some((p: Any) => p[2] != null)) quotaLines.push({ label: "7 days", color: serie(1), points: quota.filter((p: Any) => p[2] != null).map((p: Any) => [p[0], p[2]]) });
  const authors: string[] = c.composition?.authors ?? [];
  const authorColor = (a: string) => serie(authors.indexOf(a));
  return (
    <Section id="context" title="Context and quota">
      <Kpis items={[
        ["context fill p50", share(f.p50), `p95 ${share(f.p95)} · max ${share(f.max)}`, `Share of the window, over ${plural(f.calls, "call")}`],
        ["calls over 80% full", int(f.over_80), `${int(f.over_half)} over half`],
        ["compactions", int(c.compactions.length)],
        ...(q.latest ? [
          ["5-hour quota used", share(q.latest.u5), stamp(q.latest.at), "Read from the rate-limit headers of each response: the share of the window already used"],
          ["7-day quota used", share(q.latest.u7), q.latest.reset ? `resets ${stamp(q.latest.reset)}` : null],
        ] as [string, string, string | null, string?][] : []),
      ]} />
      {quotaLines.length > 0 && (
        <Block title="Quota used over time">
          <Chart kind="lines" y={(v) => share(v)} x={(v) => stamp(new Date(v).toISOString())} gap={6 * 36e5} lines={quotaLines}
            yMax={Math.max(1, ...quota.map((p: Any) => Math.max(p[1], p[2] || 0)))} />
          <Legend items={quotaLines.map((l) => [l.label, l.color])} />
        </Block>
      )}
      {c.series.length > 0 && (
        <Block title="Context size, round after round" why="The six sessions with the biggest context. A red ring: a compaction, the context shrinks right after">
          <Chart kind="lines" height={220} y={compact} x={(v) => `round ${Math.round(v)}`} hline={win ? { y: win, label: `window ${compact(win)}` } : undefined}
            lines={c.series.map((r: Any, i: number) => ({ label: r.label, color: serie(i), points: r.points.map(([k, size, mark]: [number, number, string]) => [k, size, mark === "compaction" ? "compaction" : undefined]) }))} />
          <Legend items={c.series.map((r: Any, i: number) => [r.label, serie(i)])} />
        </Block>
      )}
      <Grid>
        {c.composition && (
          <Block title="The first request of a session, by author" why="Estimated tokens, by who put each block there. The first request is the only one that carries the whole context: the next ones continue a thread the provider keeps">
            <Chart kind="columns" y={compact} columns={c.composition.rows.map((r: Any) => ({ label: r.label, parts: authors.map((a) => ({ value: r.tokens[a] || 0, color: authorColor(a), name: a })) }))} />
            <Legend items={authors.map((a) => [a, authorColor(a)])} />
          </Block>
        )}
        {c.compactions.length > 0 && (
          <Block title="Compactions">
            <Table rows={c.compactions} cols={[
              { h: "when", get: (r: Any) => stamp(r.at) },
              { h: "before", num: true, get: (r: Any) => `${compact(r.before)} tok` },
              { h: "after", num: true, get: (r: Any) => `${compact(r.after)} tok` },
              { h: "took", num: true, get: (r: Any) => dur(r.latency_s) },
              { h: "price", num: true, get: (r: Any) => price(r.cost) },
              { h: "row", num: true, get: (r: Any) => <RowLink seq={r.seq} /> },
            ]} />
          </Block>
        )}
      </Grid>
    </Section>
  );
}

//#### [savings] ####
export function Savings({ d }: { d: Any }) {
  const e = d.efficiency, w = d.whatif, g = w.downgrade;
  return (
    <Section id="savings" title="Savings">
      <Kpis items={[
        ["cache written, never read", compact(e.cache_wasted), `${price(e.wasted_surcharge)} more than uncached`, "Tokens written to the cache and not read again before they expired. A write counts as read again when a later call of the same kind in the session read at least what it held, within its lifetime (5 minutes, 1 hour when written so)"],
        ["pauses that emptied the cache", int(e.expired.count), e.expired.count ? `${compact(e.expired.tokens)} tok · +${price(e.expired.extra_cost)}` : null, "Tokens written again after a pause longer than the cache's lifetime, and what that cost over reading them"],
        ...(g ? [["side calls on a dearer model", int(g.calls), `${price(g.saving)} less on ${Object.values(g.targets).join(", ")}`,
          `Calls outside the main loop (${Object.entries(g.by_class).map(([k, n]) => `${n} ${k}`).join(", ")}) that ran on a dearer model than the cheapest one already in use. Whether it would answer as well is not tested`]] as [string, string, string, string][] : []),
      ]} />
      <Grid>
        <Block title="Tokens written to the cache">
          <Split parts={[
            { label: "read again", value: e.cache_reused, color: serie(6), text: compact(e.cache_reused) },
            { label: "too recent", value: e.cache_pending, color: serie(7), text: compact(e.cache_pending) },
            { label: "never read", value: e.cache_wasted, color: "var(--color-off)", text: compact(e.cache_wasted) },
          ]} />
        </Block>
        <Block title="Sessions that used the cache least" why="Sessions of at least three calls">
          <Table rows={e.lowest_hit} cols={[
            { h: "session", get: (r: Any) => <SessionLink r={r} /> },
            { h: "calls", num: true, get: (r: Any) => int(r.calls) },
            { h: "cache hit", num: true, get: (r: Any) => share(r.hit) },
            { h: "price", num: true, get: (r: Any) => price(r.cost) },
          ]} />
        </Block>
      </Grid>
      {w.vendors.length > 0 && (
        <Grid>
          {w.vendors.map((v: Any) => (
            <Block key={v.title} title={`Same tokens, other ${v.title} models`} end={`${plural(v.calls, "call")} · ${price(v.actual)}`}
              why="Same tokens, same cache use, the model's own prices. Capabilities are not compared: a cheaper model is not the same answer, only a cheaper bill">
              <Bars fmt={price} rows={v.options.map((o: Any) => ({
                label: o.name + (o.used ? " (used)" : ""), value: o.cost, color: o.used ? serie(0) : serie(7), title: `${o.name}: ${price(o.cost)} for the same tokens`,
                text: `${price(o.cost)} · ${o.delta === 0 ? "as run" : `${o.delta > 0 ? "+" : "−"}${price(Math.abs(o.delta))}`}`,
              }))} />
            </Block>
          ))}
        </Grid>
      )}
    </Section>
  );
}

//#### [records] ####
const UNIT: Record<string, (v: number) => string> = { $: price, s: dur, tokens: compact, characters: compact };

export function Records({ d }: { d: Any }) {
  return (
    <Section id="records" title="Records">
      {!d.records.length && <None />}
      <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
        {d.records.map((r: Any) => (
          <div key={r.label} className="flex flex-col gap-1 rounded-sm border border-line bg-slate/40 px-4 py-3">
            <span className="text-dense text-fog">{r.label}</span>
            <span className="text-title font-semibold">{UNIT[r.unit] ? UNIT[r.unit](r.value) : `${decimals(r.value, 0)} ${r.unit}`}</span>
            {r.detail && <span title={r.detail} className="truncate font-mono text-meta text-fog">{r.detail}</span>}
            <RowLink seq={r.seq} />
          </div>
        ))}
      </div>
    </Section>
  );
}

//#### [traffic] ####
/** what the proxy saw on the wire (hosts, harness versions, SDK, betas, auth, request types): everything stored, not the period */
export function Traffic({ traffic }: { traffic: Any }) {
  return (
    <Section id="traffic" title="Proxy traffic, all time">
      {!traffic?.groups?.length && <None />}
      <Grid>
        {traffic?.groups?.map((g: Any) => (
          <Block key={g.title} title={g.title} end={g.summary} why="Everything the proxy stored, whatever the period">
            <Table rows={g.items} cols={[
              { h: "name", wrap: true, get: (i: Any) => <span title={i.summary ?? undefined}>{i.name}</span> },
              { h: "version", get: (i: Any) => i.version && <span className="font-mono">{i.version}</span> },
              { h: "seen", num: true, get: (i: Any) => (i.uses == null ? null : int(i.uses)) },
              { h: "last", num: true, get: (i: Any) => stamp(i.last_used) },
            ]} />
          </Block>
        ))}
      </Grid>
    </Section>
  );
}
