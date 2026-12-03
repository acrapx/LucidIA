// System › Prices: the API prices every cost is computed with (each provider's list, fixed), updated from the
// provider's price page.
import { ExternalLink } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Logo } from "@/components/ui/marks";
import { send } from "@/lib/api";
import { NONE, int } from "@/lib/format";
import { Fields, SectionTitle } from "@/shell/Shell";
import { Group, Head, Row, type Any } from "./parts";
import type { Ctx } from "./SystemPage";

const PRICE_FIELDS: [string, string][] = [["input", "Input"], ["cache_write", "Cache write 5 min"], ["cache_write_1h", "Cache write 1 h"], ["cache_read", "Cache read"], ["output", "Output"]];
const priceFmt = new Intl.NumberFormat("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 3 });
const dollars = (v: number | null | undefined) => (v == null ? NONE : `$${priceFmt.format(v)}`);
const TEMPLATE = `16px minmax(200px,2fr) ${PRICE_FIELDS.map(() => "minmax(90px,1fr)").join(" ")}`;

export function PricesBody({ ctx }: { ctx: Ctx }) {
  return <>{ctx.sys.prices.map((p: Any) => <Provider key={p.provider} p={p} ctx={ctx} />)}</>;
}

function Provider({ p, ctx }: { p: Any; ctx: Ctx }) {
  const [busy, setBusy] = useState(false);
  const update = async () => {
    setBusy(true);
    try {
      await send("POST", `/api/prices/${encodeURIComponent(p.provider)}/update`, undefined, "prices");
      await ctx.sys.refresh(["prices"]);
      ctx.pick(`provider:${p.provider}`);
    } catch (e) { ctx.show({ title: p.title, body: <p className="text-off">{(e as Error).message}</p> }); }
    setBusy(false);
  };
  return (
    <Group title={<span className="inline-flex items-center gap-2"><Logo id={p.provider} />{p.title}</span>}
      end={<>
        <span className="text-fog">{int(p.rows.length)} · {p.checked ?? NONE} · {p.from === "page" ? "page" : "shipped"}</span>
        <a href={String(p.url).replace(/\.md$/, "")} target="_blank" rel="noopener" title={`Open ${p.title}'s price page`} className="text-lucid"><ExternalLink size={13} /></a>
        <Button size="small" disabled={!p.updatable || busy} onClick={update} title={`Read ${p.title}'s price page again and keep what it gives`}>{busy ? "Reading…" : "Update"}</Button>
      </>}>
      <Head template={TEMPLATE} titles={["", "Model", ...PRICE_FIELDS.map(([, t]) => `#${t} /MTok`)]} />
      {p.rows.map((m: Any) => {
        const key = `price:${p.provider}:${m.model}`;
        return (
          <div key={key}>
            <Row k={key} template={TEMPLATE} selected={ctx.selected === key} onPick={ctx.pick} title={`${m.name || m.model}: click for its prices in full`}>
              <span /><span className="truncate font-semibold" title={m.model}>{m.name || m.model}</span>
              {PRICE_FIELDS.map(([f]) => <span key={f} className="text-right text-dense">{dollars(m[f])}</span>)}
            </Row>
            {m.above && (
              <div className="grid min-h-8 items-center gap-3 border-b border-line px-4 pl-9" style={{ gridTemplateColumns: TEMPLATE }}>
                <span /><span className="truncate text-fog">› over {int(m.above.tokens)} tok</span>
                {PRICE_FIELDS.map(([f]) => <span key={f} className="text-right text-dense text-fog">{dollars(m.above[f])}</span>)}
              </div>
            )}
          </div>
        );
      })}
    </Group>
  );
}

function Changes({ p }: { p: Any }) {
  const c = p.changes;
  if (!c) return null;
  const list: string[] = [...c.changed.map((x: Any) => `${x.name}: ${x.what.join(", ")}`), ...c.added.map((n: string) => `${n}: new`), ...c.removed.map((n: string) => `${n}: gone`)];
  return (
    <>
      <SectionTitle count={int(list.length)}>Last update</SectionTitle>
      <ul>{(list.length ? list : ["no change"]).map((l) => <li key={l} className="border-b border-line py-1 text-dense">{l}</li>)}</ul>
    </>
  );
}

export function priceInspector(ctx: Ctx, key: string) {
  const [kind, provider, ...rest] = key.split(":");
  const p = ctx.sys.prices.find((x: Any) => x.provider === provider);
  if (!p) return null;
  if (kind === "provider") return { title: p.title, body: p.changes ? <Changes p={p} /> : <p className="text-fog">no change</p> };
  const m = p.rows.find((x: Any) => x.model === rest.join(":"));
  if (!m) return null;
  return {
    title: m.name || m.model,
    body: (
      <>
        <Fields items={[["Id", <span className="font-mono">{m.model}</span>], ["Provider", p.title],
          ...PRICE_FIELDS.map(([f, t]) => [t, dollars(m[f])] as [string, string]),
          ...(m.above ? [[`Over ${int(m.above.tokens)} tok`, PRICE_FIELDS.map(([f]) => dollars(m.above[f])).join(" · ")] as [string, string]] : []),
          ["Checked", p.checked], ["From", p.from]]} />
        <Changes p={p} />
      </>
    ),
  };
}

export const pricesCount = (ctx: Ctx): [string, boolean] => [int(ctx.sys.prices.reduce((n: number, p: Any) => n + p.rows.length, 0)), false];
