// The shell every page shares (IA/PLAN_REFONTE.md, "La coquille"): the navigation (five pages, always in the same
// order, the current one marked), the consumption strip and the health mark, the page's toolbar, then the page between an optional rail on
// the left and the inspector on the right, the one place an element's detail opens. Rail and inspector are resized
// by dragging their edge (kept per page in the browser; a double click on the edge gives the default back).
// Keyboard: Esc closes the inspector.
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Group, Panel, Separator, useDefaultLayout, usePanelRef } from "react-resizable-panels";
import { NavLink } from "react-router";
import { Reading } from "@/components/Reader";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Dot } from "@/components/ui/marks";
import { get } from "@/lib/api";
import { cn } from "@/lib/cn";
import { storage } from "@/lib/kept";
import { UsageStrip } from "./Usage";

export type PageId = "sessions" | "explorer" | "stats" | "stack" | "system";

export const PAGES: [PageId, string, string, string][] = [
  ["sessions", "Sessions", "/session", "A session as you lived it: your messages, the rounds, what each sent and received"],
  ["explorer", "Explorer", "/explorer", "Every call, event and server request, as a table"],
  ["stats", "Stats", "/stats", "Everything seen, counted: usage, tokens, prices, speed"],
  ["stack", "Stack", "/stack", "What is installed on this machine, and whether LucidIA reads it"],
  ["system", "System", "/system", "LucidIA itself: what runs, routing, data, rules, prices, settings, integrations"],
];

export type Inspector = { title: ReactNode; body: ReactNode; wide?: boolean } | null;

type Health = { state: "ok" | "check" | "down"; items: { kind: string; name: string; reason: string; href: string | null }[] };

function HealthMark() {
  const { data, isError } = useQuery({
    queryKey: ["health-summary"],
    queryFn: () => get<Health>("/api/health/summary"),
    refetchInterval: 30_000,
  });
  const state = isError ? "down" : data?.state;
  const text = isError ? "Unreachable" : !data ? "…" : data.state === "ok" ? "All good"
    : data.state === "down" ? "Down" : `${data.items.length} alert${data.items.length > 1 ? "s" : ""}`;
  const items = data?.items.length ? data.items : [{ kind: "", name: "Nothing to check", reason: "", href: null }];
  return (
    <Popover>
      <PopoverTrigger
        title="What needs a look: programs, parsers, network exposure. Click: the list"
        className={cn("flex cursor-pointer items-center gap-2 rounded-full border border-line px-3 py-1",
          state === "check" && "border-check text-check", state === "down" && "border-off text-off")}
      >
        <Dot state={state === "ok" ? "active" : state === "down" ? "disabled" : state === "check" ? "problem" : "inactive"} />
        {text}
      </PopoverTrigger>
      <PopoverContent align="end" className="min-w-80 p-0 py-2">
        <ul>
          {items.map((i) => (
            <li key={`${i.kind}:${i.name}:${i.reason}`}>
              <a href={i.href ?? "#"} target="_blank" rel="noopener" title={`${i.name}: ${i.reason}. Click: where to fix it (new tab)`}
                className="grid grid-cols-[1fr_auto] gap-3 px-4 py-2 no-underline hover:bg-ridge">
                <span>{i.name}</span><span className="text-dense text-check">{i.reason}</span>
              </a>
            </li>
          ))}
        </ul>
      </PopoverContent>
    </Popover>
  );
}

function Nav({ page }: { page: PageId }) {
  return (
    <header data-print="hide" className="flex h-12 flex-none items-center gap-6 border-b border-line bg-slate px-4">
      <NavLink to="/session" title="LucidIA: back to Sessions" className="text-lead font-semibold tracking-wide no-underline">
        Lucid<b className="font-semibold text-lucid">IA</b>
      </NavLink>
      <nav aria-label="Pages" className="flex h-full gap-1">
        {PAGES.map(([id, name, href, tip]) => (
          <NavLink key={id} to={href} title={tip} aria-current={id === page ? "page" : undefined}
            className="flex items-center border-b-2 border-transparent px-3 text-fog no-underline hover:text-paper aria-[current=page]:border-lucid aria-[current=page]:text-paper">
            {name}
          </NavLink>
        ))}
      </nav>
      <div className="ml-auto flex min-w-0 items-center gap-4"><UsageStrip /><HealthMark /></div>
    </header>
  );
}

/** the edge between two columns: a line, lit when grabbed or hovered, wider to catch than to see */
function Edge() {
  return (
    <Separator
      title="Drag: resize (double-click: the default width)"
      className="group relative w-px flex-none bg-line outline-none data-[separator=hover]:bg-lucid data-[separator=active]:bg-lucid focus-visible:bg-lucid"
    >
      <span className="pointer-events-none absolute top-1/2 left-1/2 h-8 w-1 -translate-x-1/2 -translate-y-1/2 rounded-full bg-fog/60 group-data-[separator=hover]:bg-lucid group-data-[separator=active]:bg-lucid" />
    </Separator>
  );
}

export function Shell({ page, toolbar, rail, inspector, onCloseInspector, children }: {
  page: PageId;
  toolbar?: ReactNode;
  rail?: ReactNode;
  inspector?: Inspector;
  onCloseInspector?: () => void;
  children: ReactNode;
}) {
  const panels = [...(rail ? ["rail"] : []), "main", ...(inspector ? ["inspector"] : [])];
  const layout = useDefaultLayout({ id: `lucidia.layout.${page}`, panelIds: panels, storage, onlySaveAfterUserInteractions: true });
  const inspectorRef = usePanelRef();
  const [drawers, setDrawers] = useState(0);  // the reader's drawers open in the inspector
  const reading = useCallback((open: boolean) => setDrawers((n) => Math.max(0, n + (open ? 1 : -1))), []);
  const wide = !!inspector?.wide || drawers > 0;

  useEffect(() => {  // a file read in the inspector: it takes room, never less than it had
    const p = inspectorRef.current;
    if (wide && p && p.getSize().asPercentage < 62) p.resize("62%");
  }, [wide, inspectorRef]);

  useEffect(() => {
    if (!inspector || !onCloseInspector) return;
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key === "Escape" && !t?.closest?.("input, textarea, select, [role=dialog], [role=menu], [role=listbox]")) onCloseInspector();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [inspector, onCloseInspector]);

  useEffect(() => { document.title = `${PAGES.find(([id]) => id === page)?.[1]} · LucidIA`; }, [page]);

  return (
    <div className="flex h-full flex-col">
      <Nav page={page} />
      {toolbar && (
        <div role="toolbar" data-print="hide" className="flex h-11 flex-none items-center gap-4 border-b border-line px-4">{toolbar}</div>
      )}
      <Group id={`lucidia.${page}`} className="min-h-0 flex-1" defaultLayout={layout.defaultLayout}
        onLayoutChanged={layout.onLayoutChanged} resizeTargetMinimumSize={{ coarse: 24, fine: 10 }}>
        {rail && (
          <>
            <Panel id="rail" defaultSize={232} minSize={160} maxSize="45%">
              <aside data-print="hide" className="h-full overflow-auto">{rail}</aside>
            </Panel>
            <Edge />
          </>
        )}
        <Panel id="main" minSize="20%">
          <main className="h-full overflow-auto">{children}</main>
        </Panel>
        {inspector && (
          <>
            <Edge />
            <Panel id="inspector" panelRef={inspectorRef} defaultSize="38%" minSize={320} maxSize="80%">
              <aside aria-label="Detail" className="flex h-full flex-col bg-slate">
                <div className="flex flex-none items-start gap-3 border-b border-line p-4">
                  <h2 className="m-0 flex-1 text-lead font-semibold [overflow-wrap:anywhere]">{inspector.title}</h2>
                  {onCloseInspector && (
                    <button type="button" title="Close the detail (Esc)" aria-label="Close" onClick={onCloseInspector}
                      className="cursor-pointer p-1 text-fog hover:text-paper"><X size={16} /></button>
                  )}
                </div>
                <div className="min-h-0 flex-1 overflow-auto px-4 pt-3 pb-8 [container-type:inline-size]">
                  <Reading.Provider value={reading}>{inspector.body}</Reading.Provider>
                </div>
              </aside>
            </Panel>
          </>
        )}
      </Group>
    </div>
  );
}

/** the fields of an element, as the inspector lists them: a name, its value */
export function Fields({ items, className }: { items: [ReactNode, ReactNode][]; className?: string }) {
  const shown = items.filter(([, v]) => v != null && v !== "" && v !== false);
  return (
    <dl className={cn("mb-4 grid grid-cols-[112px_1fr] gap-x-3 gap-y-2", className)}>
      {shown.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-fog">{k}</dt>
          <dd className="m-0 [overflow-wrap:anywhere]">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function SectionTitle({ children, count }: { children: ReactNode; count?: ReactNode }) {
  return <h3 className="mt-6 mb-2 flex gap-2 text-dense font-semibold text-fog">{children}{count != null && <span className="font-normal">{count}</span>}</h3>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="px-4 py-8 text-fog">{children}</div>;
}
