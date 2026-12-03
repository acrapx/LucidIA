// The network map on the page: drawn at its frame's width (netmap.ts), fed the traffic every few seconds; a click on
// a box leads where it says (onGo), the edge between THIS MACHINE and INTERNET is dragged to share the width (onNet).
// Hovering an interface or a harness lights the way its calls take and dims the rest. `fly`: each call's price and
// tokens rise where it reached its model.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import "./netmap.css";
import { arrivalPoint, arrivalText, colorOf, flightSvg, nameOf, netDiagram, trafficSvg, type Diagram, type MapInput } from "./netmap";

const POLL = 2000;  // how often the traffic is asked (Running.tsx): a call is shown that long after it ended, at its pace
const SPACING = 900;  // ms between two prices rising from the same place: about a line apart (netmap.css: net-fly)

/** the way hovered lit, the rest dimmed; null: everything as drawn */
function paint(el: HTMLElement, keep: Set<string> | null) {
  const svg = el.querySelector<SVGSVGElement>(".net-map");
  if (!svg) return;
  svg.classList.toggle("net-focus", !!keep);
  svg.querySelectorAll<SVGElement>("[data-node], [data-seg]").forEach((x) => {
    x.classList.toggle("net-hl", !!keep?.has(x.dataset.node ?? x.dataset.seg ?? ""));
  });
}

export function NetMap({ input, traffic, fly, onGo, onNet }: {
  input: MapInput; traffic: any; fly: boolean; onGo: (target: string) => void; onNet: (w: number | null) => void;
}) {
  const holder = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [net, setNet] = useState<number | undefined>(input.size.net);  // the internet's width while dragged
  const last = useRef<Diagram | null>(null);
  const flown = useRef<Set<number> | null>(null);  // the calls whose price was shown (null: the first answer, shown none)
  const lit = useRef<Set<string> | null>(null);  // the boxes and lines of the way hovered
  const free = useRef(new Map<string, number>());  // per place a price rises from: when the next one may start
  useEffect(() => setNet(input.size.net), [input.size.net]);

  useLayoutEffect(() => {
    const el = holder.current;
    if (!el) return;
    const watch = new ResizeObserver(() => setWidth(el.clientWidth));
    watch.observe(el);
    setWidth(el.clientWidth);
    return () => watch.disconnect();
  }, []);

  // the drawing: again only when what it shows or the room it has changes
  const diagram = useMemo(() => (width ? netDiagram({ ...input, size: { ...input.size, ...(net ? { net } : {}) }, width, packetColor: (id) => colorOf(input.live, id) }) : null),
    [input, width, net]);
  useLayoutEffect(() => {
    if (!holder.current || !diagram) return;
    // the same drawing: kept as it is (the prices rising on it, the way hovered)
    if (last.current?.svg !== diagram.svg) {
      holder.current.innerHTML = diagram.svg;  // built as text by netDiagram, every value escaped (escXml)
      if (lit.current) paint(holder.current, lit.current);
    }
    last.current = diagram;
  }, [diagram]);

  // the calls of the last seconds, on the lines they took; the interfaces and layers that were active, lit
  useEffect(() => {
    const el = holder.current;
    if (!el || !diagram) return;
    const layer = el.querySelector("#net-traffic");
    if (layer) layer.innerHTML = trafficSvg(input.live, traffic, diagram.segs);
    if (lit.current) paint(el, lit.current);  // the activity just drawn takes the hovered way's light
    el.querySelectorAll<SVGGElement>("[data-iface]").forEach((g) => {
      const [hid, i] = (g.dataset.iface ?? "").split(":");
      g.classList.toggle("net-iface-on", !!traffic?.interfaced?.[hid]?.includes(i));
    });
    el.querySelectorAll<SVGGElement>(".net-layer").forEach((g) => {
      const [hid, l] = (g.dataset.layer ?? "").split(":");
      g.classList.toggle("net-layer-on", !!traffic?.layered?.[hid]?.[l]);
    });
  }, [traffic, diagram, input.live]);

  // each call that ended since the last answer: its price and tokens rise from where it reached its model, at the pace
  // the calls came (a call that ended 1.5 s before the answer shows 0.5 s after it). The first answer shows none.
  useEffect(() => {
    const layer = holder.current?.querySelector("#net-fly");
    const arrivals: any[] = traffic?.arrivals ?? [];
    if (!layer || !diagram || !traffic) return;
    if (!flown.current) { flown.current = new Set(arrivals.map((a) => a.seq)); return; }
    const fresh = arrivals.filter((a) => !flown.current!.has(a.seq));
    fresh.forEach((a) => flown.current!.add(a.seq));
    if (!fly || !fresh.length) return;
    const now = performance.now();
    for (const a of [...fresh].sort((x, y) => Date.parse(x.end) - Date.parse(y.end))) {
      const p = arrivalPoint(input.live, a, diagram.segs), text = arrivalText(a);
      if (!p || !text) continue;
      // calls reaching the same place close together: each waits for the one before to have risen a line
      const wanted = now + Math.min(POLL, Math.max(0, POLL - (Date.now() - Date.parse(a.end))));
      const start = Math.max(wanted, free.current.get(String(p)) ?? 0);
      free.current.set(String(p), start + SPACING);
      layer.insertAdjacentHTML("beforeend", flightSvg(p, text, colorOf(input.live, a.harness), start - now));
      const g = layer.lastElementChild;
      g?.querySelector("text")?.addEventListener("animationend", () => g.remove(), { once: true });
    }
  }, [traffic, diagram, fly, input.live]);
  useEffect(() => { if (!fly) holder.current?.querySelector("#net-fly")?.replaceChildren(); }, [fly]);

  // hovering (or focusing) an interface or a harness: the way its calls take, the rest dimmed
  useEffect(() => {
    const el = holder.current;
    if (!el || !diagram) return;
    const light = (target: EventTarget | null) => {
      const node = (target as Element | null)?.closest?.("[data-node^='i:'], [data-node^='h:']") as HTMLElement | null;
      const id = node?.dataset.node ?? "";
      const ids = diagram.routes[id.split(":")[1] ?? ""];
      if (!ids) { lit.current = null; paint(el, null); return; }
      // an interface lights itself, not the harness's other interfaces
      lit.current = new Set(ids.filter((k) => !id.startsWith("i:") || !k.startsWith("i:") || k === id));
      paint(el, lit.current);
    };
    const over = (e: Event) => light(e.target);
    const leave = () => light(null);
    el.addEventListener("pointerover", over);
    el.addEventListener("pointerleave", leave);
    el.addEventListener("focusin", over);
    el.addEventListener("focusout", leave);
    return () => {
      el.removeEventListener("pointerover", over); el.removeEventListener("pointerleave", leave);
      el.removeEventListener("focusin", over); el.removeEventListener("focusout", leave);
    };
  }, [diagram]);

  // a click on a box leads where its data-go says (Enter too); the edge between the zones is dragged
  useEffect(() => {
    const el = holder.current;
    if (!el) return;
    const go = (e: Event) => {
      const target = (e.target as Element).closest?.("[data-go]") as HTMLElement | null;
      if (target?.dataset.go) onGo(target.dataset.go);
    };
    const key = (e: KeyboardEvent) => { if (e.key === "Enter") go(e); };
    const down = (e: PointerEvent) => {
      if (!(e.target as Element).closest?.("[data-split]") || !last.current) return;
      e.preventDefault();
      const svg = el.querySelector<SVGSVGElement>(".net-map");
      const scale = last.current.W / (svg?.clientWidth || 1);  // drawing units per screen pixel
      const x0 = e.clientX, we0 = last.current.WE;
      let we = we0;
      const move = (m: PointerEvent) => { we = Math.round(Math.min(640, Math.max(140, we0 - (m.clientX - x0) * scale))); setNet(we); };
      const up = () => {
        document.removeEventListener("pointermove", move);
        document.removeEventListener("pointerup", up);
        document.body.classList.remove("dragging");
        onNet(we);
      };
      document.body.classList.add("dragging");
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up);
    };
    const dbl = (e: MouseEvent) => { if ((e.target as Element).closest?.("[data-split]")) { setNet(undefined); onNet(null); } };
    el.addEventListener("click", go);
    el.addEventListener("keydown", key);
    el.addEventListener("pointerdown", down);
    el.addEventListener("dblclick", dbl);
    return () => { el.removeEventListener("click", go); el.removeEventListener("keydown", key); el.removeEventListener("pointerdown", down); el.removeEventListener("dblclick", dbl); };
  }, [onGo, onNet]);

  return (
    <>
      <div ref={holder} className="net-holder min-h-60" />
      <Legend live={input.live} traffic={traffic} />
    </>
  );
}

/** what each kind of line goes to, a line's state, each harness's colour */
function Legend({ live, traffic }: { live: any; traffic: any }) {
  const key = (cls: string, text: string, color?: string) => (
    <span key={`${cls}:${text}`} className={`net-key ${cls}`}><i style={color ? { background: color, color } : undefined} />{text}</span>
  );
  const harnesses = (live?.clients ?? []).filter((c: any) => c.state !== "not installed");
  const others = Object.keys(traffic?.names ?? {}).filter((x) => !harnesses.some((c: any) => c.id === x));
  return (
    <div className="net-legend">
      {[["net-cloud", "provider"], ["net-gw", "gateway"], ["net-local", "local server"], ["net-data", "database"], ["net-iface", "interface"]].map(([c, t]) => key(c, t))}
      <span className="net-key-sep" />
      {[["net-ready", "open"], ["net-live", "in use"], ["net-still", "source stopped"], ["net-broken", "broken"], ["net-dead", "off"]].map(([c, t]) => key(c, t))}
      <span className="net-key-sep" />
      {harnesses.map((c: any) => key("net-pkt-key", c.name, colorOf(live, c.id)))}
      {others.map((x) => key("net-pkt-key", nameOf(live, traffic, x), colorOf(live, x)))}
      {key("net-pkt-key", "unknown", colorOf(live, null))}
      {key("net-pkt-key", "pages", getComputedStyle(document.documentElement).getPropertyValue("--pkt-reads").trim())}
    </div>
  );
}
