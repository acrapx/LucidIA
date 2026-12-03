// The network map of System › Running (IA/PLAN_REFONTE.md, page 2): the harnesses, LucidIA's proxy and its listeners,
// the gateways, the local model servers, the providers, and LucidIA's own programs, with the calls of the last
// seconds running on the lines they took. Everything it draws is given to it (no page state): the proxy's settings,
// /api/connections, /api/runtime, /api/map/harnesses, /api/traffic. SVG built as text: every value written into it
// goes through escXml. The layout is a pure function (netDiagram); NetMapView (NetMap.tsx) puts it on the page.
/* The shapes below come from the dashboard as JSON; they are read loosely (any) where the server owns them. */
type Any = any;

export const RUNNING = ["running", "unhealthy"];
export const isGateway = (s: Any) => s.kind === "gateway";
export type ListenerRow = { id: string; key: string; name: string; s?: Any };
// The listeners in the order of the map and of their switches: forward, the gateways, the local servers.
export const listenerRows = (servers: Any[]): ListenerRow[] => [{ id: "forward", key: "forward_enabled", name: "forward" },
  ...[...servers.filter(isGateway), ...servers.filter((s) => !isGateway(s))].map((s) => ({ id: s.id, key: s.enabled_key, name: s.name, s }))];
// A way to reach the model (core/connect.py: paths) as [route, watched]: "litellm+lucidia" -> ["litellm", true].
export const wayParts = (path: string): [string, boolean] => (path === "lucidia" ? ["direct", true] : [path.split("+")[0], path.endsWith("+lucidia")]);
// A harness's routing state in the four states of the pages.
export const CONN_STATE: Record<string, string> = { connected: "active", off: "inactive", "not installed": "inactive", elsewhere: "problem", error: "problem", unreadable: "problem" };
// The address a listener of the proxy is open on: what the running proxy holds, else what the settings make it open.
export function listenAddr(r: ListenerRow, v: Any, rt: Any) {
  const port = r.id === "forward" ? v.forward_port : v[r.s.port_key];
  const held = rt?.lucidia?.find((p: Any) => p.id === "proxy")?.ports.find((q: Any) => q.port === Number(port));
  const host = held?.binds?.[0] ?? (r.id === "forward" ? "127.0.0.1" : String(v.reverse_host).trim());
  return `${host}:${port}`;
}
export const exposedAddr = (addr: string) => !/^(127\.|\[::1\])/.test(addr);
const OPEN_TIP = "every interface";
// What a click on a box of the map does, said on hover.
const GO_TIP: Record<string, string> = { settings: "Click: change its settings", routing: "Click: change how it reaches its model", data: "Click: see it in Data",
  prices: "Click: the prices of its models", running: "Click: its detail" };
export const goTip = (go: string) => GO_TIP[go.split(":")[0]] ?? "";
// A gateway's consumers drawn at most, the most recent first (the others are in its logs), and how long one stays lit
// after its last call.
const CONSUMERS_MAX = 6;
const CONSUMER_RECENT_MS = 2 * 60_000;
/** what a consumer's box says on hover: who it is, how much it called the gateway, which way, from where */
const consumerTip = (k: Any, gateway: string) => [
  `${k.name}${k.program && k.program !== k.name ? ` (${k.program})` : ""}: seen in ${gateway}'s logs, the last 30 days`,
  `${k.calls} call${k.calls > 1 ? "s" : ""} ${k.through_lucidia ? "through LucidIA's listener: in Explorer and Sessions"
    : `straight to ${gateway}: not through LucidIA, so not in Explorer (point its address at LucidIA's listener)`}`
  + `${k.sessions ? `, ${k.sessions} session${k.sessions > 1 ? "s" : ""}` : ""}`,
  k.interface?.length ? `reached from: ${k.interface.join(", ")}` : "",
  `key: ${k.key === "key not listed" ? `not in ${gateway}'s list of keys (its master key, or a key deleted since)` : k.key}`,
  k.from?.length ? `from: ${k.from.join(", ")}` : "",
  k.models?.length ? `models asked: ${k.models.slice(0, 6).join(", ")}${k.models.length > 6 ? ` +${k.models.length - 6}` : ""}` : "",
  k.spend ? `spent, as ${gateway} counts it: $${k.spend.toFixed(2)}` : "",
  k.last_at ? `the last: ${k.last_at}` : "",
].filter(Boolean).join("\n");
// Where a program runs: this machine (host, a container, a VM) or another one (remote: only its API answers).
const PLACE: Record<string, string> = { host: "host", container: "container", vm: "VM", remote: "remote" };
export const placeWord = (w: Any) => (!w ? "" : w.kind === "container" ? (w.engine ?? "container") : PLACE[w.kind] ?? w.kind);
export const placeTip = (w: Any) => (w ? [w.how, w.pid ? `pid ${w.pid}` : "", w.user ? `user ${w.user}` : "", w.forwarded?.ip ? `container address ${w.forwarded.ip}` : "",
  w.found_by ? `found by: ${w.found_by}` : ""].filter(Boolean).join("\n") : "");

// ---------- the map ----------
// Columns, left to right, each in its own frame: the interfaces each harness was reached from, the harnesses, the
// proxy with one listener per row (forward, the gateways, the local servers), the gateways, the local servers (and the
// other ports of this machine a gateway sends to), the internet (each provider the forward listener reached, with the
// models called there, and each place a gateway sends to). Under them, LucidIA's own: collector, database, dashboard.
// A program pointed at a reverse listener is not drawn: the listener is where it comes in. The map takes its frame's
// width.
// Every model a gateway routes is written in the box of the place it goes to.
//
// Straight lines, whatever the number of boxes: every box and every point a line leaves or reaches sits on a 12 px
// grid, so a line is either perfectly straight (it leaves at the height of a free point of the box it goes to) or
// bends by a whole step of the grid at least, never by a few pixels. Lines never merge: each has its own trunk in the
// gap it crosses, its own point on each box, its own arrow. A watched harness runs into its listener; a harness that
// is not watched rises to its own lane above the frames, runs right and drops onto the top of its destination.
//
// A line is plain and 2 px wide, its points on whole pixels: drawn at its own size, never scaled, it stays sharp. Its
// state: live (a harness is set to take it: lit), ready (on, what it starts from runs), still (on, its start does not
// run now: faint), dead (turned off: dotted), broken (taken, cannot work now: red, dashed). Under the lines, the
// activity of the last seconds in its harness's color. A box: lit (runs: green address), idle and off (grey), bad
// (should run and does not: red). Each box and line carries its id (data-node, data-seg): a harness's route lists the
// ones its calls go through, lit when it or one of its interfaces is hovered (NetMap.tsx).
export const escXml = (s: unknown) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const cut = (s: unknown, n: number) => (String(s).length > n ? `${String(s).slice(0, n - 1)}…` : String(s));
type Pt = [number, number];
export const dPath = (pts: Pt[]) => pts.map(([x, y], i) => `${i ? "L" : "M"}${x} ${y}`).join(" ");
// n positions between a and b, at most `max` apart, centered.
const spread = (n: number, a: number, b: number, max = 16) => {
  const s = n > 1 ? Math.min(max, (b - a) / (n - 1)) : 0;
  const start = (a + b) / 2 - (s * (n - 1)) / 2;
  return Array.from({ length: n }, (_, i) => Math.round(start + i * s));
};
const groupBy = <T>(list: T[], key: (x: T) => string) => list.reduce((m, x) => ((m[key(x)] ??= []).push(x), m), {} as Record<string, T[]>);
// A place's models, one per line: the ones added in the gateway's web interface (not in its config file) marked "+ui".
const modelLines = (d: Any): string[] => d.aliases.map((a: string) => (d.added?.includes(a) ? `${a} +ui` : a));

export type MapInput = {
  v: Any; dashPort: number | null; live: Any; rt: Any; harn: Any; servers: Any[];
  size: { w: number; h: number; net?: number };
};
export type Diagram = { svg: string; segs: Record<string, Pt[][]>; routes: Record<string, string[]>; W: number; height: number; WE: number };

export function netDiagram({ v, dashPort, live, rt, width = 0, harn = {}, size = { w: 1, h: 48 }, servers = [], packetColor }:
  MapInput & { width: number; packetColor: (id: string) => string }): Diagram {
  const layers: Any[] = harn.layers ?? [], interfaces: Any[] = harn.interfaces ?? [];
  const running = !!live && RUNNING.includes(live.proxy);
  const listening = live?.listening ?? {};
  const svc: Record<string, Any> = Object.fromEntries((rt?.lucidia ?? []).map((p: Any) => [p.id, p]));
  const prog: Record<string, Any> = Object.fromEntries((rt?.programs ?? []).map((p: Any) => [p.id, p]));
  const up = (id: string) => prog[id]?.state === "running";
  const progState = (id: string) => (!prog[id] ? "" : prog[id].state === "unhealthy" ? "bad" : up(id) ? "lit" : "off");
  // The boxes' size is the viewer's (the size controls above the map): their height (48, 72 or 96, so that their middle
  // stays on the grid) and a factor on every column's width.
  const U = 12, B = size.h, MID = B / 2, GAP = 24, AH = 10, P = 14, M = 16;  // grid, box height and middle, between rows, arrow, frame padding, margin
  // each column's box width (f: interfaces, e: the internet), set once the gaps are known: fitted to the frame's width
  // so the map is drawn at its own size, never scaled (a scaled line is blurred)
  let WA = 0, WB = 0, WC = 0, WD = 0, WF = 0, WE = 0;
  // a box lists at most this many models: the others are counted on a last line, all of them in its tooltip
  const MAXL = B >= 72 ? 5 : 3;
  const snap = (y: number) => Math.ceil(y / U) * U;
  const segs: Record<string, Pt[][]> = {};

  // A box: its title, its address (sub), then one line per model it serves (`lines`). Its height is on the grid.
  // `notes`: what is not known of it, in place of its lines (a gateway whose routes are not read)
  // Its text, title to last line, is centered on the box's height (`area`: the height it is centered on, from the top,
  // when the bottom of the box holds something else: a harness's layer chips).
  // `go`: where a click on it leads ("settings:proxy:forward_port", "routing:harness:claude_code", "data:kept:lucidia.sqlite").
  // `node`: its id in the routes a harness lights (routes below): "h:claude_code", "L:forward", "G:litellm", "net"...
  const box = (x: number, y: number, w: number, h: number, role: string, title: string, sub: string,
    { flow = "", state = "", node = "", tip = "", lines = [] as string[], notes = [] as string[], area = h, go = "" } = {}) => {
    const tch = Math.floor((w - 22) / 7.4), sch = Math.floor((w - 22) / 6.7);
    const more = lines.length > MAXL ? lines.length - MAXL + 1 : 0;
    // the baselines, from the title's: 16 px to the next kind of line, 12 between two models
    const rows: [string, string][] = [["net-title", cut(title, tch)], ...(sub ? [["net-sub", cut(sub, sch)] as [string, string]] : []),
      ...(more ? lines.slice(0, MAXL - 1) : lines).map((l) => ["net-model", `› ${cut(l, sch - 2)}`] as [string, string]),
      ...(more ? [["net-model net-more", `+ ${more} more`] as [string, string]] : []),
      ...notes.map((l) => ["net-note", cut(l, sch)] as [string, string])];
    const base: number[] = [];
    rows.forEach(([cls], i) => base.push(!i ? 0 : base[i - 1] + (cls.split(" ")[0] === rows[i - 1][0].split(" ")[0] ? U : 16)));
    // the block runs from the title's cap height (10 px above its baseline) to 3 px under the last baseline
    const top = y + (area - (base[base.length - 1] + 13)) / 2 + 10;
    const cls = `net-node net-${role}${flow ? ` net-flow-${flow}` : ""}${state ? ` net-${state}` : ""}${go ? " net-go" : ""}`;
    const said = [tip, more ? lines.map((l) => `› ${l}`).join("\n") : "", go ? goTip(go) : ""].filter(Boolean).join("\n");
    return `<g class="${cls}"${node ? ` data-node="${escXml(node)}"` : ""}${go ? ` data-go="${escXml(go)}" tabindex="0" role="link"` : ""}>`
      + `${said ? `<title>${escXml(said)}</title>` : ""}`
      + `<rect class="net-card" x="${x}" y="${y}" width="${w}" height="${h}" rx="8"/>`
      + `<rect class="net-bar" x="${x}" y="${y + 8}" width="3" height="${h - 16}" rx="1.5"/>`
      + rows.map(([c, text], i) => `<text class="${c}" x="${x + 14}" y="${Math.round(top + base[i])}">${escXml(text)}</text>`).join("")
      + "</g>";
  };
  const boxH = (lines = 0) => B + Math.min(lines, MAXL) * U;
  const frame = (x: number, y: number, w: number, h: number, label: string, cls: string) => `<g class="net-frame net-frame-${cls}"><rect class="net-frame-box" x="${x}" y="${y}" width="${w}" height="${h}" rx="12"/>`
    + `<text class="net-frame-label" x="${x + 14}" y="${y + 19}">${escXml(label)}</text></g>`;
  // A line through its points, its arrow at the end: the path stops at the arrow's base, on its axis, and the arrow's
  // tip touches the box. Every point is a whole pixel and every leg horizontal or vertical: a 2 px line stays sharp.
  // `seg`: the id calls run on (see traffic below) and its id in the routes a harness lights.
  const link = (raw: number[][], flow: string, state = "ready", { label = "", seg = "" } = {}) => {
    const pts: Pt[] = raw.map(([x, y]) => [Math.round(x), Math.round(y)] as Pt)
      .filter((p, i, a) => !i || p[0] !== a[i - 1][0] || p[1] !== a[i - 1][1]);
    if (seg) (segs[seg] ??= []).push(pts);
    const [ax, ay] = pts[pts.length - 2], [bx, by] = pts[pts.length - 1], len = Math.hypot(bx - ax, by - ay);
    const drawn: Pt[] = len > AH ? [...pts.slice(0, -1), [Math.round(bx - ((bx - ax) / len) * AH), Math.round(by - ((by - ay) / len) * AH)]] : pts;
    return `<g class="net-link net-${flow} net-${state}"${seg ? ` data-seg="${escXml(seg)}"` : ""}>`
      + `<path d="${dPath(drawn)}" marker-end="url(#net-arrow-${["dead", "broken"].includes(state) ? state : flow})"/>`
      + (label ? `<text class="net-label" x="${Math.round((pts[0][0] + pts[1][0]) / 2)}" y="${pts[0][1] - 8}" text-anchor="middle">${escXml(label)}</text>` : "")
      + "</g>";
  };
  // The arrow: a plain head whose base sits where the line stops, its tip on the box (a stem under it covers the gap a
  // dashed or dotted line could leave).
  const marker = (flow: string) => `<marker id="net-arrow-${flow}" viewBox="-3 -5 13 10" refX="0" refY="0" markerWidth="13" markerHeight="10"`
    + ` markerUnits="userSpaceOnUse" orient="auto"><path d="M-3,-1 H0 V-5 L10,0 L0,5 V1 H-3 z" class="net-head net-${flow}"/></marker>`;
  const onState = (runs: boolean) => (runs ? "ready" : "still");
  // The points of a box's side lines can leave from or reach: every step of the grid inside it.
  const tracks = (top: number, h: number) => Array.from({ length: h / U - 1 }, (_, i) => top + U * (i + 1));
  // Where lines come into one side of a box: a line that leaves at the height of a free point goes in there, straight;
  // the others take the free points left (coming from above: the upper ones; from below: the lower ones), ordered so
  // that they do not cross each other. `taken`: points already used on that side.
  type Line = Any;
  const land = (group: Line[], top: number, h: number, taken: number[] = []) => {
    const used = new Set(taken);
    for (const l of [...group].sort((a, b) => a.src - b.src)) {
      if (tracks(top, h).includes(l.src) && !used.has(l.src)) { l.ty = l.src; l.straight = true; used.add(l.src); }
    }
    const rest = group.filter((l) => !l.straight);
    const free = tracks(top, h).filter((t) => !used.has(t));
    const above = rest.filter((l) => l.src < top + h / 2).sort((a, b) => a.src - b.src);
    const below = rest.filter((l) => l.src >= top + h / 2).sort((a, b) => a.src - b.src);
    above.forEach((l, i) => { l.ty = free[Math.min(above.length - 1 - i, free.length - 1)]; });
    below.forEach((l, i) => { l.ty = free[Math.max(free.length - below.length + i, 0)]; });
  };

  // What there is to draw: the listeners, the harnesses and their ways, where the gateways send their models.
  const rows = listenerRows(servers);
  const byId: Record<string, ListenerRow> = Object.fromEntries(rows.map((r) => [r.id, r]));
  const isOn = (r: ListenerRow) => !r.key || v[r.key] !== false;
  const lstate = (r: ListenerRow) => (!isOn(r) ? "off" : !running ? "idle" : listening[r.id] === false ? "bad" : "lit");
  const known: Any[] = live ? live.clients.filter((c: Any) => c.state !== "not installed") : [];
  // One box per harness, one line per way its calls take. A harness's ways: the one LucidIA set it to (its path), then
  // the ones a gateway's own logs show it taking besides (capture/stack/gateways.py: consumers), a project's settings
  // pointing it straight at the gateway for one. A consumer no harness on this machine is: one box per harness or
  // program, its ways under it (through LucidIA's listener, or straight to the gateway), CONSUMERS_MAX per gateway,
  // the most recent first. Its keys, calls and addresses are in its box's tooltip.
  const extra = new Map<Any, Map<string, Any[]>>();  // box -> path -> the consumers taking it
  const add = (c: Any, path: string, k: Any) => {
    const paths = extra.get(c) ?? new Map<string, Any[]>();
    extra.set(c, paths);
    paths.set(path, [...(paths.get(path) ?? []), k]);
  };
  const others: Any[] = [];
  for (const g of live?.gateways ?? []) {
    const boxes = new Map<string, Any>();
    for (const k of g.consumers ?? []) {
      const path = k.through_lucidia ? `${g.id}+lucidia` : g.id;
      const c = k.harness && known.find((x) => x.id === k.harness);
      if (c) { if (c.path !== path) add(c, path, { ...k, gateway: g.name }); continue; }
      const who = k.harness ?? k.name;
      if (!boxes.has(who)) boxes.set(who, { id: `k-${g.id}-${k.id}`, name: k.name, state: "connected", consumer: true, gateway: g.name });
      add(boxes.get(who), path, { ...k, gateway: g.name });
    }
    const last = (c: Any) => [...extra.get(c)!.values()].flat().reduce((m, k) => (String(k.last_at) > m ? String(k.last_at) : m), "");
    others.push(...[...boxes.values()].sort((a, b) => last(b).localeCompare(last(a))).slice(0, CONSUMERS_MAX));
  }
  const harnesses: Any[] = [...known, ...others];
  // a way: the box, [route, watched], the line's id (`h:<id>` for the path LucidIA set, `h:<id>>path` for one seen in
  // a gateway's logs: trail() lights it with the calls LucidIA captured on it), the consumers seen taking it
  type Way = { c: Any; way: [string, boolean]; seg: string; seen: Any[] };
  const ways: Way[] = harnesses.flatMap((c): Way[] => [
    ...(c.path && !c.consumer ? [{ c, way: wayParts(c.path), seg: `h:${c.id}`, seen: [] }] : []),
    ...[...(extra.get(c)?.entries() ?? [])].map(([path, seen]) => ({ c, way: wayParts(path), seg: `h:${c.id}>${path}`, seen }))])
    .filter(({ way: [route] }) => route === "direct" || byId[route]);
  const waysOf = (c: Any) => ways.filter((w) => w.c === c);
  const taking = (test: (route: string, watched: boolean) => boolean) => ways.some((w) => test(...w.way));
  const gwRows = rows.filter((r) => r.s && isGateway(r.s)), srvRows = rows.filter((r) => r.s && !isGateway(r.s));
  const gwOf = (id: string) => (live?.gateways ?? []).find((x: Any) => x.id === id);
  const kindOf = (d: Any) => (d.kind === "provider" ? "net" : d.kind === "listener" && byId[d.server] ? "back"
    : d.kind === "server" && byId[d.server] ? "srv" : "other");
  const dests: Any[] = gwRows.flatMap((r) => (gwOf(r.id)?.destinations ?? []).map((d: Any, n: number) => ({ r, d, n, kind: kindOf(d) })));
  // A gateway whose routes are not read (no admin key, a key it refuses, it does not answer): said in its box, no line
  // leaves it. Its routes come from its admin API only.
  const unread = (r: ListenerRow): string[] => {
    const g = gwOf(r.id);
    if (!g || g.routes) return [];
    return !g.key ? ["no admin key:", "routes not read"] : g.running ? ["key refused:", "routes not read"] : [];
  };
  const right = (r: ListenerRow) => [...dests.filter((x) => x.r === r && x.kind === "net"), ...dests.filter((x) => x.r === r && (x.kind === "srv" || x.kind === "other"))];
  // The models a local server is sent through a gateway: written in its box.
  const served: Record<string, string[]> = {};
  for (const x of dests.filter((y) => y.kind === "srv" || y.kind === "back")) (served[x.d.server] ??= []).push(...x.d.aliases);

  // Column 1: the harnesses. A harness's box also holds the layers seen on top of it (LifeOS on Claude Code...), one
  // chip each under its name. Left of it, in their own column, the interfaces it was reached from (a terminal, VS
  // Code, a desktop app...), one pill each, 24 px apart from its middle down: its box is tall enough for each one's
  // line to come in straight.
  const LAYER_STEP = 2 * U, IFACE_STEP = 2 * U, STACK = U;  // STACK: between two boxes stacked level with one listener
  const layersOf = (c: Any) => (c ? layers.filter((l) => l.harness === c.id) : []);
  const ifacesOf = (c: Any) => (c ? interfaces.filter((i) => i.harness === c.id) : []);
  // its ways leave its right side the same way, one every WAY_STEP from its middle down
  const WAY_STEP = 2 * U;
  const harnessH = (c: Any) => {
    const k = ifacesOf(c).length, n = waysOf(c).length;
    return snap(Math.max(B + layersOf(c).length * LAYER_STEP, k ? MID + (k - 1) * IFACE_STEP + U : 0, n ? MID + (n - 1) * WAY_STEP + U : 0));
  };
  const withIfaces = interfaces.some((i) => harnesses.some((c) => c.id === i.harness));
  // The providers the forward listener reached (their API host, the models called there), from the database: one box
  // each on the internet, its line straight from the listener. None seen yet: one box for them all.
  const providers: Any[] = harn.providers ?? [];
  const stackSpan = (heights: number[]) => (heights.length ? heights.slice(0, -1).reduce((n, h) => n + h + STACK, 0) + MID : 0);

  // Height: the lanes on top, then the frames, then one row per listener, as tall as its tallest need. Each harness a
  // listener takes is drawn level with it, one under the other, the listener as tall as they are: their lines run
  // straight. The places a gateway or the forward listener sends to on the internet are stacked level with it, the
  // same way: straight lines again. How far down the last one's line runs: the boxes above it, then its middle.
  const lanesN = ways.filter(({ way: [, watched] }) => !watched).length;
  const LANE0 = 44, LANE_GAP = 10;
  const FT = snap(Math.max(72, LANE0 + lanesN * LANE_GAP + 14));  // the frames' top
  const ROW0 = FT + 3 * U;
  const into: Record<string, Any[]> = {};
  // a harness is drawn level with the listener of its first watched way; its other ways bend to theirs
  const placed = new Set<Any>();
  for (const { c, way: [route, watched] } of ways) {
    if (watched && !placed.has(c)) { placed.add(c); (into[route === "direct" ? "forward" : route] ??= []).push(c); }
  }
  const netSpan = (r: ListenerRow) => stackSpan(netStack(r));
  const rowH: Record<string, number> = {}, rowY: Record<string, number> = {};
  const hy = new Map<Any, number>();
  // the boxes a row stacks on the internet, top to bottom: the row starts no higher than the internet's next free
  // place, so its stack starts level with it
  const netStack = (r: ListenerRow) => (r.id === "forward" ? providers.map((p) => boxH(p.models.length))
    : right(r).filter((x) => x.kind === "net").map((x) => boxH(x.d.aliases.length)));
  let yL = ROW0, yH = ROW0, yI = ROW0;
  for (const r of rows) {
    const hs = into[r.id] ?? [], server = !!r.s && !isGateway(r.s), net = netStack(r);
    const top = Math.max(yL, hs.length ? yH : 0, net.length ? yI : 0);
    if (net.length) yI = top + net.reduce((n, h) => n + h + STACK, -STACK) + GAP;
    let span = 0;
    for (const c of hs) { hy.set(c, top + span); span += harnessH(c) + STACK; }
    const incoming = ways.filter(({ way: [route, watched] }) => watched && (route === "direct" ? "forward" : route) === r.id).length;
    const needs = [B, U * (incoming + 1), span - STACK, netSpan(r) + U];
    if (r.s && isGateway(r.s)) needs.push(U * (right(r).length + 1), boxH(unread(r).length));
    if (server) {
      needs.push(boxH((served[r.id] ?? []).length));
      needs.push(U * (dests.filter((x) => x.kind === "srv" && x.d.server === r.id).length + 2));
    }
    rowH[r.id] = snap(Math.max(...needs));
    rowY[r.id] = top;
    if (hs.length) yH = top + span - STACK + GAP;
    yL = top + rowH[r.id] + GAP;
  }
  // the harnesses no listener takes: under the others
  for (const c of live ? harnesses : []) if (!hy.has(c)) { hy.set(c, yH); yH += harnessH(c) + GAP; }
  const hBottom = live && harnesses.length ? yH - GAP : ROW0 + B;
  const main = (id: string) => rowY[id] + MID;  // the point a row's straight lines run on: its boxes' middle
  const lastRow = yL - GAP;
  const hrows = live ? harnesses.map((c) => ({ c, y: hy.get(c)!, h: harnessH(c) })).sort((a, b) => a.y - b.y) : [{ c: null, y: ROW0, h: B }];
  // a gateway is its own color, a local server its own: the lines going to one take it
  const flowTo = (route: string) => (route === "direct" ? "cloud" : isGateway(byId[route].s) ? "gw" : "local");

  // The lines of column 1: into a listener (watched harnesses) or up to a lane (the others).
  const c1: Line[] = [];
  for (const { c, y } of hrows) {
    waysOf(c).forEach((w, i) => {
      const [route, watched] = w.way;
      const target = route === "direct" ? null : byId[route].s;
      const needs = route === "direct" ? "forward" : route;
      const broken = (watched && (!running || listening[needs] === false)) || (target && prog[route] && !up(route));
      const line = { src: y + MID + i * WAY_STEP, flow: flowTo(route), st: broken ? "broken" : "live", opts: { seg: w.seg } };
      if (watched) c1.push({ ...line, kind: "in", target: needs });
      else c1.push({ ...line, kind: "lane", route, target });
    });
  }
  const ins = c1.filter((l) => l.kind === "in");
  for (const [t, group] of Object.entries(groupBy(ins, (l) => l.target))) land(group, rowY[t], rowH[t]);

  // Width: each gap wide enough for the trunks it carries; the boxes at their width (the size controls' factor), down
  // to 80 % of it when the frame is narrow; the rest of the frame's width shared out between the gaps, so the map is
  // airy and drawn at its frame's width. Narrower than that: drawn at its own width, and the frame scrolls.
  // the trunks: column 1's lanes and the lines that bend into a listener (the straight ones need none), what leaves
  // the gateways for this machine, for the internet (straight when its place is level with it: counted all the same)
  const n1 = c1.filter((l) => l.kind === "lane").length + ins.filter((l) => !l.straight).length;
  const n3 = dests.filter((x) => x.kind === "srv" || x.kind === "other").length, n4 = dests.filter((x) => x.kind === "net").length;
  const need = [Math.max(56, n1 * 16 + 2 * P + 32), 48, Math.max(48, n3 * 16 + 2 * P + 24), Math.max(64, n4 * 12 + 2 * P + 16)];
  const GF = 64;  // between the interfaces' column and the harnesses': their frames well apart, the arrows readable
  const BASE = { a: 170, b: 176, c: 160, d: 180, f: 112, e: 156 };
  const boxes = (k: number) => Math.round(k * size.w * (BASE.a + BASE.b + BASE.c + BASE.d + (withIfaces ? BASE.f : 0)))
    + Math.round(size.net ?? k * size.w * BASE.e);
  const margins = M + P + (withIfaces ? GF : 0) + P + 8 + need.reduce((a, b) => a + b, 0);
  const k = Math.min(1, Math.max(0.8, (width - margins) / boxes(1)));
  [WA, WB, WC, WD, WF] = [BASE.a, BASE.b, BASE.c, BASE.d, BASE.f].map((w) => Math.round(w * k * size.w));
  WE = Math.round(size.net ?? BASE.e * k * size.w);  // the internet: the viewer's width when dragged at the edge between the zones
  const fixed = M + P + (withIfaces ? WF + GF : 0) + WA + WB + WC + WD + WE + P + 8;
  const W = Math.max(Math.round(width), fixed + need.reduce((a, b) => a + b, 0));
  const free = W - fixed - need.reduce((a, b) => a + b, 0);
  const gap = need.map((n, i) => n + Math.floor(free * [0.3, 0.2, 0.25, 0.25][i]));
  const X: Record<string, number> = { f: M + P };
  X.a = withIfaces ? X.f + WF + GF : X.f;
  X.b = X.a + WA + gap[0]; X.c = X.b + WB + gap[1]; X.d = X.c + WC + gap[2]; X.e = X.d + WD + gap[3];
  const machineRight = X.e - P - 12;  // the right edge of THIS MACHINE; the internet's zone starts after it
  const nodes: string[] = [], links: string[] = [];

  // Column 1's trunks: the lanes on the left (the farthest destination on the top lane), then the lines that bend into
  // a listener, the highest listener first. A straight line needs none.
  const laneDest = (l: Line) => (!l.target ? { x: X.e, w: WE, top: ROW0, key: "net" }
    : isGateway(l.target) ? { x: X.c, w: WC, top: rowY[l.route], key: l.route } : { x: X.d, w: WD, top: rowY[l.route], key: l.route });
  const lanes = c1.filter((l) => l.kind === "lane").map((l) => Object.assign(l, { dest: laneDest(l) }))
    .sort((a, b) => b.dest.x - a.dest.x || a.src - b.src);
  const bends = ins.filter((l) => !l.straight).sort((a, b) => rowY[a.target] - rowY[b.target] || a.src - b.src);
  const xs1 = spread(lanes.length + bends.length, X.a + WA + P + 16, X.b - P - 16, 18);
  [...lanes, ...bends].forEach((l, i) => { l.x = xs1[i]; });
  lanes.forEach((l, i) => { l.lane = LANE0 + i * LANE_GAP; });
  for (const group of Object.values(groupBy(lanes, (l) => l.dest.key))) {
    const xs = spread(group.length, group[0].dest.x + 28, group[0].dest.x + group[0].dest.w - 28, 14).reverse();
    group.forEach((l, i) => { l.tx = xs[i]; });
  }
  for (const l of ins) {
    links.push(link(l.straight ? [[X.a + WA, l.src], [X.b, l.ty]] : [[X.a + WA, l.src], [l.x, l.src], [l.x, l.ty], [X.b, l.ty]], l.flow, l.st, l.opts));
  }
  for (const l of lanes) {
    links.push(link([[X.a + WA, l.src], [l.x, l.src], [l.x, l.lane], [l.tx, l.lane], [l.tx, l.dest.top]], l.flow, l.st, l.opts));
  }

  // Column 1's boxes.
  for (const { c, y, h } of hrows) {
    if (!c) { nodes.push(box(X.a, y, WA, B, "client", live ? "no harness" : "harnesses", live ? "" : "loading…")); continue; }
    // what the gateways' logs say of its calls: one paragraph per way and key
    const seen: Any[] = waysOf(c).flatMap((w) => w.seen);
    const seenTip = seen.map((k) => consumerTip(k, k.gateway)).join("\n\n");
    if (c.consumer) {
      // lit while its last call is recent (the gateway's logs are read once a minute at most)
      const recent = seen.some((k) => k.last_at && Date.now() - new Date(k.last_at).getTime() < CONSUMER_RECENT_MS);
      const keys = [...new Set(seen.map((k) => (k.key === "key not listed" ? "unlisted" : k.key)))];
      nodes.push(box(X.a, y, WA, h, "client net-consumer", c.name, keys.length > 1 ? `${keys.length} keys` : `key: ${keys[0]}`,
        { node: `h:${c.id}`, tip: seenTip, state: recent ? "lit" : "" }));
      continue;
    }
    const model = c.model && c.path && c.path !== "direct" && c.path !== "lucidia" ? c.model : "";
    // its layer chips at the bottom of its box, its name centered in what is left above them
    const chips = layersOf(c).length * LAYER_STEP;
    nodes.push(box(X.a, y, WA, h, "client", c.name, model,
      { state: CONN_STATE[c.state] === "problem" ? "bad" : !c.path ? "idle" : "", node: `h:${c.id}`,
        tip: [c.detail ?? "", seen.length ? `Also seen in a gateway's logs:\n${seenTip}` : ""].filter(Boolean).join("\n\n"),
        area: h - chips + (chips ? 4 : 0), go: `routing:harness:${c.id}` }));
    layersOf(c).forEach((l, i) => {
      const cy = y + h - chips + i * LAYER_STEP;
      nodes.push(`<g class="net-layer" data-layer="${escXml(`${c.id}:${l.layer}`)}" data-node="h:${escXml(c.id)}" style="color:${escXml(packetColor(c.id))}">`
        + `<title>${escXml(`${l.name}: a layer on top of ${c.name} (its hooks, skills, its own logs)\n${l.events} events seen, the last ${l.last_at}`)}</title>`
        + `<rect x="${X.a + 12}" y="${cy}" width="${WA - 24}" height="18" rx="9"/>`
        + `<text class="net-layer-name" x="${X.a + 24}" y="${cy + 12.5}">◆ ${escXml(cut(l.name, 16))}</text>`
        + `<text class="net-layer-kind" x="${X.a + WA - 22}" y="${cy + 12.5}" text-anchor="end">layer</text></g>`);
    });
    // its interfaces, each a pill with its own straight line into the harness's left side
    ifacesOf(c).forEach((i, n) => {
      const cy = y + MID + n * IFACE_STEP, key = escXml(`${c.id}:${i.id}`);
      links.push(link([[X.f + WF, cy], [X.a, cy]], "iface", "ready", { seg: `i:${c.id}:${i.id}` }).replace('class="net-link', `data-iface="${key}" class="net-iface-line net-link`));
      nodes.push(`<g class="net-iface net-go" data-iface="${key}" data-node="i:${key}" data-go="${escXml(`routing:harness:${c.id}`)}" tabindex="0" role="link"><title>${escXml(`${c.name} reached from ${i.name}: ${i.sessions} session${i.sessions > 1 ? "s" : ""} in the last 30 days, the last ${i.last_at}\nHover: the way its calls take\n${goTip("routing")}`)}</title>`
        + `<rect x="${X.f}" y="${cy - 10}" width="${WF}" height="20" rx="10"/>`
        + `<text x="${X.f + 12}" y="${cy + 4}">${escXml(cut(i.name, Math.floor((WF - 20) / 6.8)))}</text></g>`);
    });
  }
  // Column 2: the proxy's listeners, each with the address it is open on.
  for (const r of rows) {
    const st = lstate(r), addr = listenAddr(r, v, rt);
    // its name only: what kind of listener it is, its colour says (forward: blue, gateway: teal, reverse: green)
    const kind = r.id === "forward" ? "forward listener: the harnesses' HTTPS, seen on its way to the providers"
      : isGateway(r.s) ? `gateway listener in front of ${r.s.name}` : `reverse listener in front of ${r.s.name}`;
    nodes.push(box(X.b, rowY[r.id], WB, rowH[r.id], "listen", r.id === "forward" ? "forward" : r.s.name,
      st === "off" ? "turned off" : addr, { flow: r.id === "forward" ? "cloud" : isGateway(r.s) ? "gw" : "local", state: st, node: `L:${r.id}`,
        tip: `${kind}\n` + (st === "off" ? "turned off: no port opened" : `${addr}${exposedAddr(addr) ? `: ${OPEN_TIP}` : ""}`)
          + `${st === "idle" ? "\nnot open now: the proxy is not running" : st === "bad" ? "\nthe running proxy could not open it" : ""}`,
        go: `settings:proxy:${r.id === "forward" ? "forward_port" : r.s.port_key}` }));
  }

  // The internet: each provider the forward listener reached, stacked level with it, its line straight: its name, its
  // API host, the models called there. None seen yet: one box for the providers' APIs.
  const fwd = byId.forward;
  const fwdState = !isOn(fwd) ? "dead" : taking((route, watched) => route === "direct" && watched) ? (running ? "live" : "broken") : onState(running);
  let iy = ROW0 + rowH.forward + GAP;
  if (!providers.length) {
    nodes.push(box(X.e, rowY.forward, WE, rowH.forward, "provider", "provider APIs", "HTTPS :443", { node: "net", tip: "the providers' APIs, reached over HTTPS\nnone reached yet through the forward listener", go: "prices" }));
    links.push(link([[X.b + WB, main("forward")], [X.e, main("forward")]], "cloud", fwdState, { label: "HTTPS", seg: "fwd" }));
  } else {
    let y = rowY.forward;
    providers.forEach((p, i) => {
      const bh = boxH(p.models.length);
      nodes.push(box(X.e, y, WE, bh, "provider", p.name, p.host, { lines: p.models, node: `P:${p.vendor}`, go: "prices",
        tip: `${p.name} at ${p.host}, reached through the forward listener: ${p.calls} call${p.calls > 1 ? "s" : ""} in the last 30 days, the last ${p.last_at}` }));
      links.push(link([[X.b + WB, y + MID], [X.e, y + MID]], "cloud", fwdState, { label: i ? "" : "HTTPS", seg: `fwd:${p.vendor}` }));
      iy = Math.max(iy, y + bh + GAP);
      y += bh + STACK;
    });
  }

  // Column 4: the local servers, each on the row of its listener, with the models a gateway sends them.
  for (const r of srvRows) {
    const p = prog[r.id];
    const addr = p ? `${p.binds[0] ?? "127.0.0.1"}:${p.port}` : `127.0.0.1:${v[r.s.target_key]}`;
    nodes.push(box(X.d, rowY[r.id], WD, rowH[r.id], "target", `${r.s.program}${p?.where ? ` · ${placeWord(p.where)}` : ""}`, addr,
      { flow: "local", state: progState(r.id), node: `S:${r.id}`, tip: `${p?.state ?? ""}\n${placeTip(p?.where)}`, lines: served[r.id] ?? [],
        go: `settings:proxy:${r.s.target_key}` }));
  }

  // Column 3: each gateway on the row of its listener. What it sends out leaves from its right side (to a provider on
  // the upper points, to this machine on the lower ones) or, back into one of LucidIA's listeners, from its bottom (or
  // top). The place each goes to is drawn level with the point it leaves from when there is room: a straight line.
  const servedBy: Record<string, boolean> = {};  // server id -> a gateway sends a model through LucidIA's listener in front of it
  let sy = lastRow + GAP;
  const c3: Line[] = [], c4: Line[] = [];
  for (const r of gwRows) {
    const g = gwOf(r.id), gy = rowY[r.id], h = rowH[r.id], id = r.id;
    const p = prog[id];
    const gUp = p ? up(id) : !!g?.running;
    const addr = p ? `${p.binds[0] ?? "127.0.0.1"}:${p.port}` : `127.0.0.1:${v[r.s.target_key]}`;
    nodes.push(box(X.c, gy, WC, h, "gateway", `${r.s.name}${p?.where ? ` · ${placeWord(p.where)}` : ""}`, addr,
      { state: !live ? "" : p?.state === "unhealthy" ? "bad" : gUp ? "lit" : "off", node: `G:${id}`, notes: unread(r), go: `settings:proxy:${r.s.target_key}`,
        tip: [gUp ? "answering" : "not answering", placeTip(p?.where),
          g?.routes ? "its routes: read from its admin API" : g?.problem ?? ""].filter(Boolean).join("\n") }));
    const watchedWay = taking((route, watched) => route === id && watched);
    links.push(link([[X.b + WB, main(id)], [X.c, main(id)]], "gw",
      !isOn(r) ? "dead" : watchedWay ? (running && gUp ? "live" : "broken") : onState(running && gUp), { label: "HTTP", seg: `l:${id}` }));
    const used = taking((route) => route === id);
    const out = !gUp ? "still" : used ? "live" : "ready";
    // its free points, top down: the places on the internet are stacked level with it (its row is as tall as they are),
    // each line leaving from the point level with its place (straight); the others from the point level with theirs
    // when it is free, else from the first free one
    const exits = tracks(gy, h);
    // level with `want` if free, else the free point on its side: the lowest one for a place below, the highest above
    const exit = (want: number) => exits.splice(exits.includes(want) ? exits.indexOf(want) : want > gy ? exits.length - 1 : 0, 1)[0];
    const iy0 = iy;
    let netY = gy;
    right(r).forEach((x) => {
      const line: Line = { st: out, seg: `gd:${id}:${x.n}` };
      if (x.kind === "net") {
        const bh = boxH(x.d.aliases.length), y = Math.max(iy0, netY);
        nodes.push(box(X.e, y, WE, bh, "provider", x.d.host ?? x.d.name, `via ${r.s.name}`, { lines: modelLines(x.d), go: "prices", node: `D:${id}:${x.n}`,
          tip: `${x.d.name}${x.d.host ? ` at ${x.d.host}` : ""}${x.d.added ? `\nadded in ${r.s.name}'s web interface: ${x.d.added.join(", ")}` : ""}` }));
        c4.push({ ...line, src: exit(y + MID), ty: y + MID });
        netY = y + bh + STACK;
        iy = y + bh + GAP;
      } else if (x.kind === "srv") {
        c3.push({ ...line, src: exit(main(x.d.server)), server: x.d.server });
      } else {
        const bh = boxH(x.d.aliases.length), y = Math.max(sy, exits[0] - MID);
        line.src = exit(y + MID);
        const st = x.d.listening === false ? "bad" : x.d.listening ? "lit" : "";
        // a port of the gateway's machine: this one, or (a remote gateway) its own
        nodes.push(box(X.d, y, WD, bh, "target", x.d.port ? `${x.d.machine ?? "this machine"} · :${x.d.port}` : x.d.name, x.d.name,
          { state: st, node: `D:${id}:${x.n}`, lines: modelLines(x.d), tip: `${r.s.name} sends these models to ${x.d.name}${x.d.machine ? ` (on ${x.d.machine})` : ""}`
            + `${x.d.listening === false ? `\nnothing listens on port ${x.d.port}` : x.d.listening ? `\nsomething listens on port ${x.d.port}` : ""}` }));
        c3.push({ ...line, ty: y + MID });
        sy = y + bh + GAP;
      }
    });
    // back into LucidIA's listener in front of a local server: that leg is seen too
    const back = dests.filter((x) => x.r === r && x.kind === "back");
    const bx = spread(back.length, X.c + 24, X.c + WC / 2, 16), ex = spread(back.length, X.b + WB - 64, X.b + WB - 24, 16).reverse();
    back.forEach((x, i) => {
      const ty = rowY[x.d.server], down = ty > gy;
      const level = down ? ty - U - i * 6 : ty + rowH[x.d.server] + U + i * 6;
      links.push(link([[bx[i], down ? gy + h : gy], [bx[i], level], [ex[i], level], [ex[i], down ? ty : ty + rowH[x.d.server]]], "local", out, { seg: `gd:${id}:${x.n}` }));
      if (gUp) servedBy[x.d.server] = (servedBy[x.d.server] || used);
    });
    if (g?.routes && !g.destinations.length) nodes.push(`<text class="net-label" x="${X.c + WC / 2}" y="${gy + h + 14}" text-anchor="middle">no model routed</text>`);
  }
  // Into a local server: its own point on the server's left side, the main one left to its listener's line.
  for (const [s, group] of Object.entries(groupBy(c3.filter((l) => l.server), (l) => l.server))) land(group, rowY[s], rowH[s], [main(s)]);
  // The trunks of what leaves the gateways, one each, the highest destination first. A straight line needs none.
  const trunk = (list: Line[], a: number, b: number) => {
    const bending = list.filter((l) => l.src !== l.ty).sort((p, q) => p.ty - q.ty || p.src - q.src);
    spread(bending.length, a, b, 16).forEach((x, i) => { bending[i].x = x; });
  };
  trunk(c3, X.c + WC + P + 14, X.d - P - 14);
  trunk(c4, X.d + WD + P + 14, machineRight - 14);
  for (const [list, to, flow] of [[c3, X.d, "local"], [c4, X.e, "cloud"]] as [Line[], number, string][]) {
    for (const l of list) {
      links.push(link(l.src === l.ty ? [[X.c + WC, l.src], [to, l.ty]] : [[X.c + WC, l.src], [l.x, l.src], [l.x, l.ty], [to, l.ty]], flow, l.st, { seg: l.seg }));
    }
  }
  // A server's listener to the server.
  for (const r of srvRows) {
    const taken = servedBy[r.id] === true || taking((route, watched) => route === r.id && watched);
    const works = running && (prog[r.id] ? up(r.id) : true);
    links.push(link([[X.b + WB, main(r.id)], [X.d, main(r.id)]], "local",
      !isOn(r) ? "dead" : taken ? (works ? "live" : "broken") : onState(works), { label: "HTTP", seg: `ls:${r.id}` }));
  }

  // The frames: one per kind of thing, the proxy's, and LucidIA's own below.
  const colBottom = snap(Math.max(lastRow + 2.5 * U, sy - GAP + P));
  const dataFrameTop = snap(Math.max(colBottom, hBottom + P, iy - GAP) + 3 * U);
  const dataY = dataFrameTop + 3 * U;
  const height = dataY + B + P + 2 * U;
  const pmid = Math.round(X.b + WB / 2);

  // What a harness's calls go through, as ids of the boxes (data-node) and lines (data-seg) it lights, from where it
  // is reached to where its model runs: its interfaces, itself, its line, then the way it is set to (the listener, the
  // gateway and every place it sends to, a local server, the providers it called through the forward listener).
  const sendsTo = (gw: string) => dests.filter((x) => x.r.id === gw).flatMap((x) => [`gd:${gw}:${x.n}`, `D:${gw}:${x.n}`,
    ...(x.kind === "back" ? [`L:${x.d.server}`, `ls:${x.d.server}`, `S:${x.d.server}`] : x.kind === "srv" ? [`S:${x.d.server}`] : [])]);
  // the providers a harness called: the ones the database saw it call, else all of them
  const providersOf = (c: Any, watched: boolean) => {
    if (!providers.length) return watched ? ["fwd", "net"] : ["net"];
    const own = providers.filter((p) => p.harnesses?.includes(c.id));
    return (own.length ? own : providers).flatMap((p) => (watched ? [`fwd:${p.vendor}`, `P:${p.vendor}`] : [`P:${p.vendor}`]));
  };
  const routes: Record<string, string[]> = {};
  for (const c of harnesses) {
    const ids = [`h:${c.id}`, ...ifacesOf(c).map((i) => `i:${c.id}:${i.id}`)];
    for (const w of waysOf(c)) {
      const [route, watched] = w.way;
      ids.push(w.seg);
      if (watched) ids.push(`L:${route === "direct" ? "forward" : route}`, ...(route === "direct" ? [] : [isGateway(byId[route].s) ? `l:${route}` : `ls:${route}`]));
      ids.push(...(route === "direct" ? providersOf(c, watched) : isGateway(byId[route].s) ? [`G:${route}`, ...sendsTo(route)] : [`S:${route}`]));
    }
    routes[c.id] = [...new Set(ids)];
  }
  // the proxy's frame: LucidIA's, its engine at the bottom with mitmweb's state
  const engine = live ? (running ? (v.web ? "mitmweb" : "mitmdump") : live.proxy) : "";
  const frames = [
    withIfaces ? frame(X.f - P, FT, WF + 2 * P, hBottom + P - FT, "interfaces", "iface") : "",
    frame(X.a - P, FT, WA + 2 * P, hBottom + P - FT, "harnesses", "harness"),
    gwRows.length ? frame(X.c - P, FT, WC + 2 * P, colBottom - FT, "gateways", "gateway") : "",
    frame(X.d - P, FT, WD + 2 * P, colBottom - FT, "local servers", "server"),
    frame(X.a - P, dataFrameTop, X.d + WD + P - (X.a - P), height - 10 - dataFrameTop, "LucidIA", "data"),
    `<g class="net-node net-proxy net-go${live && !running ? " net-idle" : ""}" data-go="settings:proxy:forward_port" role="link"><title>LucidIA's proxy${engine ? ` (${engine})` : ""}\n${goTip("settings")}</title><rect class="net-card net-proxy-frame" x="${X.b - P}" y="${FT}" width="${WB + 2 * P}" height="${colBottom - FT}" rx="12"/>`
      + `<text class="net-frame-label net-proxy-label" x="${X.b}" y="${FT + 19}">LucidIA proxy</text>`
      + `<text class="net-sub${v.web ? " net-on" : ""}" x="${pmid}" y="${colBottom - 10}" text-anchor="middle">${escXml(cut([engine, v.web ? `UI :${v.web_port}` : engine === "mitmweb" ? "" : "mitmweb off"].filter(Boolean).join(" · "), Math.floor((WB + P) / 6.7)))}</text></g>`];
  const collecting = svc.collector ? RUNNING.includes(svc.collector.state) : false;
  const svg = `<svg class="net-map" viewBox="0 0 ${W} ${height}" width="${W}" height="${height}" role="img" aria-label="Network map of the harnesses, the proxy and its listeners, the gateways, the local model servers, the providers and LucidIA's own">
  <defs>${["cloud", "gw", "local", "data", "iface", "dead", "broken"].map(marker).join("")}</defs>
  <rect class="net-zone" x="10" y="22" width="${machineRight - 10}" height="${height - 30}" rx="14"/>
  <text class="net-zone-label" x="26" y="16">THIS MACHINE</text>
  <rect class="net-zone net-zone-out" x="${X.e - P}" y="22" width="${WE + 2 * P}" height="${height - 30}" rx="14"/>
  <text class="net-zone-label" x="${X.e - P + 16}" y="16">INTERNET</text>
  <rect class="net-split" data-split="net" x="${machineRight - 2}" y="22" width="${X.e - P - machineRight + 4}" height="${height - 30}"><title>Drag: the width of THIS MACHINE and INTERNET (double-click: back to the default)</title></rect>
  ${frames.join("\n  ")}
  <g id="net-traffic"></g>
  ${links.join("\n  ")}
  ${link([[pmid, colBottom], [pmid, dataY]], "data", onState(running), { seg: "db" })}
  ${link([[X.a + WA, dataY + MID], [X.b, dataY + MID]], "data", onState(collecting), { label: "events", seg: "ev" })}
  ${link([[X.b + WB, dataY + MID], [X.d, dataY + MID]], "data", "ready", { label: "read", seg: "rd" })}
  ${nodes.join("\n  ")}
  ${box(X.a, dataY, WA, B, "store", "collector", "harness logs", { state: svc.collector ? (collecting ? "lit" : "off") : "", node: "store:collector", tip: "reads the harnesses' logs", go: "settings:collector:interval" })}
  ${box(X.b, dataY, WB, B, "store", "database", "lucidia.sqlite", { node: "store:database", tip: "every call and event", go: "data:kept:lucidia.sqlite" })}
  ${box(X.d, dataY, WD, B, "store", "dashboard", `127.0.0.1:${dashPort ?? "?"}`, { state: "lit", tip: "these pages", go: "settings:dashboard:port" })}
  <text class="net-label" x="${pmid + 10}" y="${colBottom + 20}">each call</text>
  <g id="net-fly"></g>
</svg>`;
  return { svg, segs, routes, W, height, WE };
}

// ---------- the calls of the last seconds on the lines they took ----------
// The color of each harness's activity: the routed harnesses in the order of /api/connections; one that is not routed
// (its traffic tells it apart) its own, from its id; a call whose harness is not known yet: the unknown color.
// Colours are read from the design tokens (--pkt-1…4, --pkt-x1…4, --pkt-unknown, --pkt-reads in app.css).
export const token = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function colorOf(live: Any, id: string | null | undefined) {
  if (!id) return token("--pkt-unknown");
  const i = (live?.clients ?? []).findIndex((c: Any) => c.id === id);
  if (i >= 0) return token(`--pkt-${(i % 4) + 1}`);
  return token(`--pkt-x${([...id].reduce((a, ch) => a + ch.charCodeAt(0), 0) % 4) + 1}`);
}

export function nameOf(live: Any, traffic: Any, id: string) {
  return live?.clients.find((c: Any) => c.id === id)?.name ?? traffic?.names?.[id] ?? id;
}

/** the lines a group of calls ran on (/api/traffic: the interface its session was reached from, its harness, the
 * listener it came in on, the provider, the gateway, the alias) */
export function trail(live: Any, t: Any): string[] {
  const out = ["db"];
  const harness = t.harness && live?.clients.find((c: Any) => c.id === t.harness);
  const [route, watched] = harness?.path ? wayParts(harness.path) : [null, false];
  if (harness && watched && (route === "direct" ? "forward" : route) === t.entry) out.push(`h:${t.harness}`);
  // a way it is not set to, seen in a gateway's logs (netDiagram: `h:<id>>path`): drawn only when it was seen
  else if (t.harness && t.entry) out.push(`h:${t.harness}>${t.entry === "forward" ? "lucidia" : `${t.entry}+lucidia`}`);
  if (t.harness && t.interface) out.push(`i:${t.harness}:${t.interface}`);
  if (t.entry === "forward") out.push("fwd", `fwd:${t.vendor}`);
  const gws: Any[] = live?.gateways ?? [];
  if (t.gateway) {
    out.push(`l:${t.gateway}`);
    const dests: Any[] = gws.find((g) => g.id === t.gateway)?.destinations ?? [];
    const matches = (d: Any) => d.aliases.some((a: string) => a === t.alias || (a.endsWith("*") && (t.alias ?? "").startsWith(a.slice(0, -1))));
    const n = dests.length === 1 ? 0 : dests.findIndex(matches);
    if (n >= 0) {
      out.push(`gd:${t.gateway}:${n}`);
      if (dests[n].kind === "listener") out.push(`ls:${dests[n].server}`);
    }
  } else if (t.entry && t.entry !== "forward") {
    out.push(`ls:${t.entry}`);
    if (!harness) {  // no harness: a gateway sending to it through LucidIA, or a program pointed at its listener
      const leg = gws.flatMap((g) => g.destinations.map((d: Any, n: number) => ({ g, d, n }))).find(({ d }) => d.kind === "listener" && d.server === t.entry);
      if (leg) out.push(`gd:${leg.g.id}:${leg.n}`);
    }
  }
  return out;
}

/** the activity of the last seconds as SVG: a glow and a comet per harness on each line it took */
export function trafficSvg(live: Any, traffic: Any, segs: Record<string, Pt[][]>) {
  const t = traffic;
  const on: Record<string, { color: string; calls: number; who: string; unit?: string }[]> = {};
  for (const x of t?.trails ?? []) {
    const who = x.harness ? nameOf(live, t, x.harness) : "harness not known yet";
    for (const s of trail(live, x)) {
      const list = (on[s] ??= []);
      const same = list.find((y) => y.who === who);
      if (same) same.calls += x.calls; else list.push({ color: colorOf(live, x.harness), calls: x.calls, who });
    }
  }
  for (const [hid, n] of Object.entries(t?.collected ?? {})) (on.ev ??= []).push({ color: colorOf(live, hid), calls: n as number, who: nameOf(live, t, hid), unit: "event" });
  if (t?.reads) (on.rd ??= []).push({ color: token("--pkt-reads"), calls: t.reads, who: "the pages", unit: "read" });
  let svg = "";
  for (const [s, list] of Object.entries(on)) {
    for (const pts of segs[s] ?? []) {
      const d = dPath(pts), seg = escXml(s);
      [...list.entries()].reverse().forEach(([i, x]) => {
        const tip = `${x.who}: ${x.calls} ${x.unit ?? "call"}${x.calls > 1 ? "s" : ""} · ${t.window} s`;
        svg += `<path class="net-glow" data-seg="${seg}" d="${d}" style="color:${escXml(x.color)};stroke:${escXml(x.color)};stroke-width:${7 + i * 5}px"><title>${escXml(tip)}</title></path>`;
      });
      list.forEach((x, i) => { svg += `<path class="net-comet" data-seg="${seg}" d="${d}" pathLength="100" style="color:${escXml(x.color)};stroke:${escXml(x.color)};animation-delay:${-i * 0.6}s"/>`; });
    }
  }
  return svg;
}

// ---------- the price of each call, rising where it reached its model ----------
/** where a call reached its model: the tip of the leg that ends at it (a listener into its local server, a gateway
 * into the place it sends to, the forward listener into the providers), null when that leg is not drawn */
export function arrivalPoint(live: Any, a: Any, segs: Record<string, Pt[][]>): Pt | null {
  const way = trail(live, a).filter((s) => segs[s]?.length);
  const leg = ["ls:", "gd:", "fwd"].map((p) => way.find((s) => s.startsWith(p))).find(Boolean);
  const pts = leg ? segs[leg][0] : null;
  return pts ? pts[pts.length - 1] : null;
}

const tok = (n: number) => (n < 1000 ? `${n}` : n < 1e6 ? `${(n / 1000).toFixed(n < 1e4 ? 1 : 0)}k` : `${(n / 1e6).toFixed(1)}M`);
/** "$0.024 · 12.4k tok", "8.1k tok" when its model has no price */
export const arrivalText = (a: Any) => [a.cost != null ? `$${a.cost < 0.001 ? a.cost.toFixed(4) : a.cost < 1 ? a.cost.toFixed(3) : a.cost.toFixed(2)}` : "",
  a.tokens != null ? `${tok(a.tokens)} tok` : ""].filter(Boolean).join(" · ");

/** one price as SVG, rising and fading from just above the line, its end at the arrow (x, y: the arrow's tip);
 * `delay`: when it starts, in ms */
export function flightSvg([x, y]: Pt, text: string, color: string, delay: number) {
  return `<g class="net-fly" transform="translate(${x - 16} ${y - 8})" style="color:${escXml(color)}">`
    + `<text text-anchor="end" style="animation-delay:${Math.round(delay)}ms">${escXml(text)}</text></g>`;
}
