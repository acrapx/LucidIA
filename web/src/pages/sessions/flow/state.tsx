// The state one session shares across its drawers: the harness's knowledge, where each line is, which drawers are
// open (so a chip, a link from Stack or an extension can open an exchange, its round and a line, and outline it), the
// model filter, how the request of a round is shown, the attributions already asked for.
import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import { get } from "@/lib/api";
import { knowledge, type Any, type Knowledge } from "./knowledge";
import { indexLines, whereIs, type LineAt, type RoundAt } from "./tree";

export type Wire = "off" | "sent" | "raw";
/** a line asked to be shown with what of its text went into the request (goToLine) */
export type Sent = { ev: number; target: Any };

export type Flow = {
  id: string; flow: Any; K: Knowledge;
  lines: Map<number, LineAt>; rounds: Map<number, RoundAt>; xNum: Map<Any, number>; xIndex: Map<Any, number>;
  gateways: Map<string, Any>; vendors: Map<string, string>;
  isOpen: (id: string) => boolean; setOpen: (id: string, open: boolean) => void; closeAll: () => void;
  model: string | null; pickModel: (m: string | null) => void;
  wire: Wire; setWire: (w: Wire) => void;
  sent: Sent | null;
  attribution: (seq: number) => Promise<Any>;
  goToLine: (ev: number, target?: Any) => Promise<void>;
  showEvent: (seq: number) => Promise<void>;
  roundName: (seq: number | null | undefined, here: number) => string;
};

const FlowContext = createContext<Flow | null>(null);
export const useFlow = () => useContext(FlowContext)!;

/** the blocks of a call and where each comes from (/api/attribution): one query, read by every drawer that needs it */
export const attributionQuery = (seq: number) => ({ queryKey: ["attribution", seq], queryFn: () => get<Any>(`/api/attribution/${seq}`), staleTime: Infinity });

const readWire = (): Wire => { try { return ({ 1: "sent", sent: "sent", raw: "raw" } as Record<string, Wire>)[localStorage.getItem("lucidia.session.wire") ?? ""] ?? "off"; } catch { return "off"; } };

/** wait for an element the next renders draw (a drawer opened, its content loaded): up to 3 s */
export async function waitFor<T>(find: () => T | null | undefined, ms = 3000): Promise<T | null> {
  const end = performance.now() + ms;
  for (;;) {
    const found = find();
    if (found) return found;
    if (performance.now() > end) return null;
    await new Promise((r) => requestAnimationFrame(r));
  }
}

export function flash(node: Element) {
  node.classList.remove("dw-flash");
  void (node as HTMLElement).offsetWidth;  // restart the animation
  node.classList.add("dw-flash");
}

export function FlowProvider({ id, flow, children }: { id: string; flow: Any; children: ReactNode }) {
  const queries = useQueryClient();
  const [open, setOpenSet] = useState<Set<string>>(() => new Set());
  const [model, setModel] = useState<string | null>(null);
  const [wire, setWireState] = useState<Wire>(readWire);
  const [sent, setSent] = useState<Sent | null>(null);

  const K = useMemo(() => knowledge(flow.client), [flow.client]);
  const { lines, rounds } = useMemo(() => indexLines(flow.exchanges), [flow.exchanges]);
  const { xNum, xIndex } = useMemo(() => {
    const num = new Map<Any, number>(), index = new Map<Any, number>();
    let i = 0;
    flow.exchanges.forEach((x: Any, n: number) => { index.set(x, n); if (x.node !== "opening") num.set(x, x.prompt ? ++i : 0); });
    return { xNum: num, xIndex: index };
  }, [flow.exchanges]);
  const gateways = useMemo(() => new Map<string, Any>((flow.sources?.gateways ?? []).map((g: Any) => [g.id, g])), [flow.sources]);
  const vendors = useMemo(() => new Map<string, string>((flow.sources?.vendors ?? []).map((v: Any) => [v.id, v.name])), [flow.sources]);

  const setOpen = useCallback((key: string, on: boolean) => setOpenSet((s) => {
    if (s.has(key) === on) return s;
    const next = new Set(s);
    if (on) next.add(key); else next.delete(key);
    return next;
  }), []);
  const openAll = useCallback((keys: string[]) => setOpenSet((s) => (keys.every((k) => s.has(k)) ? s : new Set([...s, ...keys]))), []);

  const attribution = useCallback((seq: number) => queries.fetchQuery(attributionQuery(seq)), [queries]);

  const roundName = useCallback((seq: number | null | undefined, here: number) => {
    const at = seq != null ? rounds.get(seq) : null;
    if (!at) return seq == null ? "the round before" : `call #${seq}`;
    return at.x === rounds.get(here)?.x ? `round ${at.k}` : `round ${at.k} of exchange ${xNum.get(at.x) || "?"}`;
  }, [rounds, xNum]);

  /** show the line of a log entry: open its exchange and its round, scroll to it, make it blink, open it and mark
   * in its text what went into the request */
  const goToLine = useCallback(async (ev: number, target: Any = null) => {
    const at = lines.get(ev);
    if (!at) return;
    openAll([`x:${xIndex.get(at.x)}`, `r:${at.c.seq}`]);
    const line = await waitFor(() => document.querySelector<HTMLElement>(`[data-round-seq="${at.c.seq}"] .dw-view [data-ev~="${ev}"]`));
    if (!line) return;
    line.scrollIntoView({ block: "center", behavior: "smooth" });
    flash(line);
    setSent({ ev, target });
    if (line.dataset.id) setOpen(line.dataset.id, true);
  }, [lines, xIndex, openAll, setOpen]);

  /** one line of the session opened in place: its message, its round, the line outlined. The model filter, if one is
   * set, is lifted first: the line may be in a round it hides. */
  const showEvent = useCallback(async (seq: number) => {
    setModel(null);
    const at = whereIs(flow, seq);
    if (!at) return;
    const x = flow.exchanges[at.x];
    const calls = x.children.filter((c: Any) => c.node === "call");
    // its round: the call it hangs under; what runs with your message shows in the first round, what runs at the end in the last
    const round = at.call ?? (at.part === "prompt" ? calls[0]?.seq : at.part === "end" ? calls.at(-1)?.seq : null);
    const keys = [`x:${at.x}`];
    if (round != null) {
      keys.push(`r:${round}`);
      if (!calls.some((c: Any) => c.seq === round)) keys.push(`side:${at.x}`);
    }
    openAll(keys);
    const scope = await waitFor(() => document.querySelector<HTMLElement>(round != null ? `[data-round-seq="${round}"]` : `[data-id="x:${at.x}"]`));
    if (!scope) return;
    let line: HTMLElement | null = null;
    for (let depth = 0; depth < 4 && !line; depth += 1) {  // a line inside a closed fold: the fold that lists it says so (data-ev)
      line = await waitFor(() => scope.querySelector<HTMLElement>(`[data-ev~="${seq}"][data-id="ev:${seq}"]`), 400);
      if (line) break;
      const fold = scope.querySelector<HTMLElement>(`details[data-ev~="${seq}"]:not([open])`);
      if (!fold?.dataset.id) break;
      setOpen(fold.dataset.id, true);
    }
    const target = line ?? scope;
    document.querySelectorAll(".dw-target").forEach((d) => d.classList.remove("dw-target"));
    target.classList.add("dw-target");
    target.scrollIntoView({ block: "center" });
  }, [flow, openAll, setOpen]);

  const value: Flow = {
    id, flow, K, lines, rounds, xNum, xIndex, gateways, vendors,
    isOpen: (key) => open.has(key), setOpen, closeAll: () => setOpenSet(new Set()),
    model, pickModel: (m) => setModel((cur) => (cur === m ? null : m)),
    wire, setWire: (w) => { setWireState(w); try { localStorage.setItem("lucidia.session.wire", w); } catch { /* this page only */ } },
    sent, attribution, goToLine, showEvent, roundName,
  };
  return <FlowContext.Provider value={value}>{children}</FlowContext.Provider>;
}
