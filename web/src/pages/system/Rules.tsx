// System › Rules: the request types (by provider) and the layer rules (by layer), edited in the inspector.
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input, Search } from "@/components/ui/input";
import { Logo, Segmented } from "@/components/ui/marks";
import { send } from "@/lib/api";
import { NONE, int, when } from "@/lib/format";
import { Empty, Fields } from "@/shell/Shell";
import { Group, Head, Row, type Any } from "./parts";
import type { Ctx } from "./SystemPage";

type Kind = {
  name: string; url: string; groupBy: (r: Any) => string; label: (r: Any) => string; count: (r: Any) => number;
  template: string; titles: string[]; cells: (r: Any) => React.ReactNode[]; form: [string, string][]; empty: Record<string, string>;
};
const cell = "truncate text-dense";
export const RULE_KINDS: Record<string, Kind> = {
  labels: { name: "Request types", url: "/api/labels", groupBy: (r) => r.vendor, label: (r) => r.label, count: (r) => r.calls,
    template: "16px minmax(140px,1fr) 72px minmax(200px,2fr) 80px minmax(160px,2fr)", titles: ["", "Type", "Method", "Path", "#Calls", "Why"],
    cells: (r) => [<span className={`${cell} font-mono text-fog`}>{r.method}</span>, <span className={`${cell} font-mono`} title={r.path}>{r.path}</span>,
      <span className="text-right text-dense">{int(r.calls)}</span>, <span className={`${cell} text-fog`} title={r.description}>{r.description}</span>],
    form: [["vendor", "Provider"], ["method", "Method"], ["path", "Path"], ["label", "Type"], ["description", "Why"]],
    empty: { vendor: "", method: "*", path: "", label: "", description: "" } },
  layers: { name: "Layers", url: "/api/layers", groupBy: (r) => r.layer, label: (r) => r.name, count: (r) => r.events,
    template: "16px minmax(140px,1fr) 120px 96px minmax(200px,2fr) 80px minmax(160px,2fr)", titles: ["", "Name", "Harness", "Event", "Path", "#Events", "Why"],
    cells: (r) => [<span className={`${cell} text-fog`}>{r.client}</span>, <span className={`${cell} font-mono text-fog`}>{r.event}</span>,
      <span className={`${cell} font-mono`} title={r.path}>{r.path || NONE}</span>, <span className="text-right text-dense">{int(r.events)}</span>,
      <span className={`${cell} text-fog`} title={r.description}>{r.description}</span>],
    form: [["client", "Harness"], ["event", "Event"], ["name", "Name"], ["path", "Path"], ["layer", "Layer"], ["description", "Why"]],
    empty: { client: "*", event: "*", name: "*", path: "", layer: "", description: "" } },
};
const rulesOf = (ctx: Ctx) => (ctx.keep.rules === "layers" ? ctx.sys.layers : ctx.sys.labels);
const which = (ctx: Ctx) => (ctx.keep.rules === "layers" ? "layers" : "labels");

export function RulesTools({ ctx }: { ctx: Ctx }) {
  return (
    <>
      <Segmented label="Rules" value={which(ctx)} onChange={(v) => { ctx.setKeep({ rules: v }); ctx.pick(null); }}
        options={Object.entries(RULE_KINDS).map(([k, v]) => ({ id: k, label: v.name, count: (k === "labels" ? ctx.sys.labels : ctx.sys.layers).length }))} />
      <Search placeholder="Find" aria-label="Find a rule" value={ctx.query} onChange={(e) => ctx.setQuery(e.target.value.trim().toLowerCase())}
        title="Keep the rules whose fields contain this text" />
      <span className="flex-1" />
      <Button title="Add a rule: its fields open in the panel on the right" onClick={() => ctx.pick(`rule:${which(ctx)}:new`)}>+ Rule</Button>
    </>
  );
}

export function RulesBody({ ctx }: { ctx: Ctx }) {
  const kind = RULE_KINDS[which(ctx)];
  const list = rulesOf(ctx).filter((r: Any) => !ctx.query || Object.values(r).some((v) => String(v ?? "").toLowerCase().includes(ctx.query)));
  if (!list.length) return <Empty>{ctx.query ? "Nothing matches" : "No rule"}</Empty>;
  const groups = new Map<string, Any[]>();
  for (const r of list) { const g = kind.groupBy(r); if (!groups.has(g)) groups.set(g, []); groups.get(g)!.push(r); }
  return (
    <>
      {[...groups].map(([name, rs]) => (
        <Group key={name} title={<span className="inline-flex items-center gap-2"><Logo id={name} />{name}<span className="text-dense font-normal text-fog">{int(rs.length)}</span></span>}>
          <Head template={kind.template} titles={kind.titles} />
          {rs.map((r) => {
            const key = `rule:${which(ctx)}:${r.id}`;
            return (
              <Row key={key} k={key} template={kind.template} selected={ctx.selected === key} onPick={ctx.pick} title="Click: edit or delete this rule">
                <span /><span className="truncate font-semibold" title={kind.label(r)}>{kind.label(r)}</span>
                {kind.cells(r).map((c, i) => <span key={i} className="contents">{c}</span>)}
              </Row>
            );
          })}
        </Group>
      ))}
    </>
  );
}

function RuleForm({ ctx, which: w, rule }: { ctx: Ctx; which: string; rule: Any | null }) {
  const kind = RULE_KINDS[w];
  const [values, setValues] = useState<Record<string, string>>(() => ({ ...kind.empty, ...Object.fromEntries(kind.form.map(([k]) => [k, String(rule?.[k] ?? kind.empty[k] ?? "")])) }));
  const [problem, setProblem] = useState<string | null>(null);
  const submit = async () => {
    try {
      const body = Object.fromEntries(kind.form.map(([k]) => [k, values[k].trim()]));
      const saved = await send<Any>(rule ? "PUT" : "POST", rule ? `${kind.url}/${rule.id}` : kind.url, body);
      await ctx.sys.refresh(["rules"]);
      ctx.pick(`rule:${w}:${saved.id}`);
    } catch (e) { setProblem((e as Error).message); }
  };
  const remove = async () => {
    if (!rule || !confirm(`Delete the rule "${kind.label(rule) || rule.layer}"?`)) return;
    try { await send("DELETE", `${kind.url}/${rule.id}`); await ctx.sys.refresh(["rules"]); ctx.pick(null); } catch (e) { setProblem((e as Error).message); }
  };
  return (
    <>
      <form className="mb-4 grid grid-cols-[112px_1fr] items-center gap-x-3 gap-y-2" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        {kind.form.map(([k, label], i) => (
          <label key={k} className="contents">
            <span className="text-fog">{label}</span>
            <Input autoFocus={i === 0} spellCheck={false} aria-label={k} value={values[k]} onChange={(e) => setValues((v) => ({ ...v, [k]: e.target.value }))} />
          </label>
        ))}
        <button type="submit" hidden />
      </form>
      <div className="mt-3 mb-4 flex gap-2">
        <Button variant="primary" title="Save this rule: it applies at once to every call or event" onClick={submit}>{rule ? "Save" : "Add"}</Button>
        {rule && <Button variant="danger" title="Delete this rule" onClick={remove}>Delete</Button>}
      </div>
      {problem && <p className="text-dense text-off">{problem}</p>}
      {rule && <Fields items={[["Matches", int(kind.count(rule))], ["Updated", rule.updated_at && when(rule.updated_at)], ["Id", String(rule.id)]]} />}
    </>
  );
}

export function ruleInspector(ctx: Ctx, key: string) {
  const [, w, id] = key.split(":");
  const kind = RULE_KINDS[w];
  if (!kind) return null;
  const rule = id === "new" ? null : (w === "layers" ? ctx.sys.layers : ctx.sys.labels).find((r: Any) => String(r.id) === id);
  if (id !== "new" && !rule) return null;
  return { title: rule ? kind.label(rule) || `#${rule.id}` : `New · ${kind.name}`, body: <RuleForm key={key} ctx={ctx} which={w} rule={rule} /> };
}

export const rulesCount = (ctx: Ctx): [string, boolean] => [int(ctx.sys.labels.length + ctx.sys.layers.length), false];
