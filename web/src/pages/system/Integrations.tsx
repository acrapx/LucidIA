// System › Integrations: what LucidIA knows how to read (/api/integrations, integrations.py), by kind (harnesses,
// gateways, providers, local servers, layers). One row per integration: its state, its status, what the database has
// seen of it, the version its reader was checked against, the version on this machine, a verdict. Open: what its
// parser was checked against, the versions seen now, the names it does not understand (and the acknowledgement),
// then what it gets, how to connect it, its limits, the models seen. The traffic the proxy saw is on Stats.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Search } from "@/components/ui/input";
import { Dot, Logo } from "@/components/ui/marks";
import { get, send } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ago, int, when } from "@/lib/format";
import { Fields, SectionTitle } from "@/shell/Shell";
import { Group, Head, Row, type Any } from "./parts";
import type { Ctx } from "./SystemPage";

const ROW: Record<string, string> = { client: "event", gateway: "call", provider: "call", server: "request", layer: "event" };  // one row of the database
const STATUS_WORD: Record<string, string> = { done: "works", partial: "partial", stub: "stub" };
const plural = (n: number, word: string) => `${int(n)} ${word}${n > 1 ? "s" : ""}`;
const TEMPLATE = "16px minmax(120px,1.4fr) 64px minmax(100px,1fr) minmax(120px,1fr) 92px";

/** what LucidIA knows how to read and what it saw of each (Stats reads its `traffic`) */
export const integrationsQuery = { queryKey: ["integrations"], queryFn: () => get<Any>("/api/integrations"), staleTime: 30_000 };

/** what calls for a look now: a newer version not yet acknowledged, the names first seen after the check not acknowledged either */
function alertOf(c: Any) {
  const p = c.live.parser;
  if (!p?.alert) return null;
  const acked = new Set(p.ack?.unknown || []);
  return { newer: p.newer && p.seen?.version !== p.ack?.version, fresh: p.unknown.filter((u: Any) => u.new && !acked.has(u.name)) };
}

/** the version the reader was checked against and the one on this machine, and a verdict: [word, tone, why] */
function verdict(c: Any): [string, "warn" | "ok" | "", string] {
  const l = c.live, p = l.parser, now = l.version_seen, then = c.checked?.version;
  const a = alertOf(c);
  if (a?.newer) return ["to check", "warn", `${now} on this machine, the reader was checked against ${then}: it may miss something. Check ${c.code[0]}, then update the checked version`];
  if (a) return ["to check", "warn", `${plural(a.fresh.length, "name")} first seen after the check that the reader does not understand (listed in its card)`];
  if (c.status === "stub") return ["stub", "", "Nothing of it is read yet"];
  if (!p || !then) return ["no version", "", "Its version is not compared: it is read through its harness, or the card names no version"];
  if (p.ack && (p.newer || p.unknown.some((u: Any) => u.new))) return ["acknowledged", "ok", `Looked at on ${when(p.ack.at)}: no alert until another version or another unknown name shows up`];
  if (!now) return ["unknown", "", "No version seen yet: run the stack scan, or use it through the proxy"];
  return ["up to date", "ok", `${now} on this machine, the reader was checked against ${then}`];
}

/** to check when its reader is behind the machine; a placeholder reads nothing; else active when seen, inactive when not */
export function stateOf(c: Any) {
  if (verdict(c)[1] === "warn") return "problem";
  if (c.status === "stub") return "disabled";
  return c.live.count || c.live.detected ? "active" : "inactive";
}

const TONE: Record<string, string> = { warn: "border-check text-check bg-check/10", ok: "border-live/50 text-live", "": "border-line text-fog" };
const Pill = ({ text, tone = "", title }: { text: string; tone?: string; title?: string }) =>
  <span title={title} className={cn("inline-block rounded-full border px-2 text-meta leading-5 whitespace-nowrap", TONE[tone])}>{text}</span>;

export function IntegrationsTools({ ctx }: { ctx: Ctx }) {
  const queries = useQueryClient();
  const [said, setSaid] = useState<string | null>(null);
  const q = useQuery(integrationsQuery);
  const check = async () => {
    setSaid("checking…");
    const data = await queries.fetchQuery({ ...integrationsQuery, staleTime: 0 }).catch((e) => e as Error);
    queries.invalidateQueries({ queryKey: ["health-summary"] });
    const todo = data instanceof Error ? 0 : data.integrations.filter((c: Any) => verdict(c)[1] === "warn").length;
    setSaid(data instanceof Error ? data.message : todo ? `${todo} to check` : "parsers and versions up to date");
    setTimeout(() => setSaid(null), 4000);
  };
  const cards: Any[] = q.data?.integrations ?? [];
  const real = cards.filter((c) => c.status !== "stub");
  const scans = cards.map((c) => c.live.parser?.installed?.at).filter(Boolean).sort();
  return (
    <>
      <Search placeholder="Find" aria-label="Find an integration" value={ctx.query} onChange={(e) => ctx.setQuery(e.target.value.trim().toLowerCase())}
        title="Keep the integrations whose name, kind or summary contain this text" />
      <span className="text-fog" title={`${cards.length - real.length} placeholders`}>{int(real.length)} read · {int(real.filter((c) => c.live.count || c.live.detected).length)} seen</span>
      <span className="text-fog" title="The versions installed on this machine come from the stack scan">{scans.length ? `scan ${ago(scans.at(-1))}` : "never scanned"}</span>
      <span className="flex-1" />
      <Button onClick={check} title="Read every parser's status again: the versions on this machine against the ones each reader was checked against">{said ?? "Check now"}</Button>
      <Button asChild title="Scan this machine again on the Stack page"><a href="/stack" target="_blank" rel="noopener">Stack</a></Button>
    </>
  );
}

export function IntegrationsBody({ ctx }: { ctx: Ctx }) {
  const q = useQuery(integrationsQuery);
  if (q.error) return <p className="p-4 text-off">{(q.error as Error).message}</p>;
  if (!q.data) return <div className="skeleton" />;
  const d = q.data;
  const query = ctx.query;
  const keep = (c: Any) => !query || [c.name, c.id, c.category, c.summary].some((v) => String(v ?? "").toLowerCase().includes(query));
  return (
    <>
      {d.problems.map((p: string) => <p key={p} className="px-4 py-1 text-dense text-off">Card to fix: {p}</p>)}
      {d.categories.map((cat: Any) => {
        const cards = d.integrations.filter((c: Any) => c.category === cat.id && keep(c))
          .sort((a: Any, b: Any) => ["problem", "active", "inactive", "disabled"].indexOf(stateOf(a)) - ["problem", "active", "inactive", "disabled"].indexOf(stateOf(b)));
        if (!cards.length) return null;
        const todo = cards.filter((c: Any) => stateOf(c) === "problem").length;
        return (
          <Group key={cat.id} title={<span title={cat.what}>{cat.title} <span className="text-dense font-normal text-fog">{int(cards.length)}</span></span>}
            end={todo ? <span className="text-check">{todo} to check</span> : undefined}>
            <Head template={TEMPLATE} titles={["", "Integration", "Status", "Seen in the database", "Integrated → this machine", "Verdict"]} />
            {cards.map((c: Any) => {
              const key = `integration:${c.id}`;
              const [word, tone, why] = verdict(c);
              const l = c.live, newer = alertOf(c)?.newer;
              return (
                <Row key={key} k={key} template={TEMPLATE} selected={ctx.selected === key} onPick={ctx.pick} state={stateOf(c)} title={c.summary}>
                  <Dot state={stateOf(c)} />
                  <span className="flex items-center gap-2 truncate font-semibold"><Logo id={c.id} />{c.name}</span>
                  <span><Pill text={STATUS_WORD[c.status] ?? c.status} title={d.statuses[c.status]} /></span>
                  <span className={cn("truncate text-dense", l.count || l.detected ? "text-live" : "text-fog")}>
                    {l.count ? `● ${plural(l.count, ROW[c.category])} · ${ago(l.last_at)}` : l.detected ? "● found on this machine" : "○ not seen"}</span>
                  <span className="truncate font-mono text-dense text-fog"
                    title={`Integrated: ${c.checked?.version ? `${c.checked.label ?? c.checked.version}, checked on ${when(c.checked.on)}${c.checked.what ? ` (${c.checked.what})` : ""}` : "no version"}\nOn this machine: ${l.version_seen ?? "not seen"}`}>
                    {c.checked?.version ? c.checked.label ?? c.checked.version : "—"} → <span className={newer ? "text-check" : undefined}>{l.version_seen ?? "—"}</span>
                  </span>
                  <span><Pill text={word} tone={tone} title={why} /></span>
                </Row>
              );
            })}
          </Group>
        );
      })}
    </>
  );
}

/** `code` in backticks shown as code, the rest as plain text (never HTML) */
const rich = (text: string) => String(text).split("`").map((part, i) => (i % 2 ? <code key={i} className="rounded-sm bg-ridge px-1 font-mono text-meta">{part}</code> : part));

function Acknowledge({ c }: { c: Any }) {
  const queries = useQueryClient();
  const [problem, setProblem] = useState<string | null>(null);
  const p = c.live.parser;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button size="small" title="Looked at: no alert until another version or another unknown name shows up" onClick={async () => {
        try { await send("POST", `/api/versions/${encodeURIComponent(p.id)}/ack`, undefined, "ack"); setProblem(null); } catch (e) { setProblem((e as Error).message); }
        await Promise.all([queries.invalidateQueries({ queryKey: ["integrations"] }), queries.invalidateQueries({ queryKey: ["health-summary"] })]);
      }}>Acknowledge</Button>
      <span className="text-dense text-fog">Check {p.where}, then update its checked version.</span>
      {problem && <span className="text-dense text-off">{problem}</span>}
    </span>
  );
}

export function integrationInspector(ctx: Ctx, key: string) {
  const id = key.slice("integration:".length);
  const d = ctx.integrations;
  const c = d?.integrations.find((x: Any) => x.id === id || x.live.parser?.id === id);
  if (!c) return null;
  const p = c.live.parser;
  const all: Any[] = p ? (p.seen_all?.length ? p.seen_all : p.seen ? [p.seen] : []) : [];
  const items = (list: string[], steps = false): ReactNode => (
    <ol className={cn("flex flex-col gap-1", steps && list.length > 1 && "list-decimal pl-5")}>{list.map((t, n) => <li key={n} className="text-dense">{rich(t)}</li>)}</ol>
  );
  return {
    title: <span className="inline-flex items-center gap-2"><Logo id={c.id} className="h-5 w-5" />{c.name}</span>,
    body: (
      <>
        <p className="mb-4 text-dense">{c.summary}</p>
        <Fields items={[
          ["State", <span className="inline-flex items-center gap-2"><Dot state={stateOf(c)} />{verdict(c)[0]}</span>],
          ["Verdict", <span className={verdict(c)[1] === "warn" ? "text-check" : undefined}>{verdict(c)[2]}</span>],
          ["Status", d.statuses[c.status] ?? c.status],
          ["Checked against", c.checked?.version ? <span title={c.checked.what ? `Checked on: ${c.checked.what}` : undefined}>{c.checked.label ?? c.checked.version} · {when(c.checked.on)}</span> : "not checked"],
          ["Seen now", p && (all.length ? <span className="flex flex-col">{all.map((v, n) => (
            <span key={n} className={n === 0 && p.newer ? "text-check" : n ? "text-fog" : undefined}>{v.version} · {v.where} · {when(v.at)}{v.count ? ` · ×${v.count}` : ""}</span>
          ))}</span> : <span className="text-fog">nothing seen yet</span>)],
          ["Not understood", p?.unknown.length ? <span className="flex flex-col gap-0.5">{p.unknown.map((u: Any) => (
            <span key={u.name} className="flex flex-wrap items-baseline gap-2">
              <Pill text={u.new ? "new" : "known gap"} tone={u.new ? "warn" : ""} title={u.new ? "First seen after the parser was checked: it does not understand it" : "Already there when the parser was checked: a known gap, never alerted on"} />
              <span className="font-mono text-dense">{u.name} ×{u.count}</span><span className="text-meta text-fog">{u.kind} · since {when(u.first_at)}</span>
            </span>
          ))}</span> : null],
          ["", alertOf(c) ? <Acknowledge c={c} /> : null],
          ["Acknowledged", !alertOf(c) && p?.ack && (p.newer || p.unknown.some((u: Any) => u.new)) ? when(p.ack.at) : null],
          ["Code", <span className="font-mono text-dense">{c.code.join(", ")}</span>],
        ]} />
        {c.captures.length > 0 && <><SectionTitle>Gets</SectionTitle>{items(c.captures)}</>}
        {c.connect.length > 0 && <><SectionTitle>Connect</SectionTitle>{items(c.connect, true)}</>}
        {c.limits.length > 0 && <><SectionTitle>Limits</SectionTitle>{items(c.limits)}</>}
        {c.models?.length > 0 && <>
          <SectionTitle count={int(c.models.length)}>Models seen</SectionTitle>
          <ul>{c.models.map((m: Any) => <li key={m.name} className="flex gap-2 border-b border-line py-1 text-dense"><b>{m.name}</b>{m.version && <span className="font-mono text-fog">{m.version}</span>}<span className="text-fog">{m.summary}</span></li>)}</ul>
        </>}
      </>
    ),
  };
}

export const integrationsCount = (ctx: Ctx): [string, boolean] => {
  const cards: Any[] = ctx.integrations?.integrations ?? [];
  return [cards.length ? int(cards.filter((c) => c.status !== "stub").length) : "", cards.some((c) => stateOf(c) === "problem")];
};
