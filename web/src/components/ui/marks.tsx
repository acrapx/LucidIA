// The small marks every page shares: a state dot, a chip, a segmented filter, a switch, a logo.
import { useQuery } from "@tanstack/react-query";
import { Switch as S } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { get } from "@/lib/api";
import { cn } from "@/lib/cn";
import { int } from "@/lib/format";

export type State = "active" | "inactive" | "disabled" | "problem";

/** a state: a mark on the element, never a section */
export function Dot({ state, className, title }: { state?: State | string | null; className?: string; title?: string }) {
  return <span className={cn("dot", className)} data-state={state ?? "inactive"} title={title} aria-label={title ?? state ?? undefined} />;
}

const chipState: Record<string, string> = {
  active: "border-live/50 text-paper",
  problem: "border-check text-check",
  disabled: "border-off text-off",
};

/** an address, a port, a count: a chip, lit by its state */
export function Chip({ state, className, ...props }: ComponentProps<"span"> & { state?: string | null }) {
  return (
    <span
      className={cn("inline-flex items-center gap-1 rounded-full border border-line px-2 font-mono text-meta leading-5 whitespace-nowrap text-fog",
        state && chipState[state], className)}
      {...props}
    />
  );
}

/** one choice among a few (the state filter of a page, the tabs of a view), with their counts */
export function Segmented<T extends string>({ value, options, onChange, label, className }: {
  value: T;
  options: { id: T; label: ReactNode; count?: number | null; title?: string }[];
  onChange: (id: T) => void;
  label: string;
  className?: string;
}) {
  return (
    <div role="group" aria-label={label} className={cn("flex overflow-hidden rounded-sm border border-line", className)}>
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          title={o.title}
          aria-pressed={o.id === value}
          onClick={() => onChange(o.id)}
          className="flex cursor-pointer items-center gap-2 border-r border-line px-3 py-1 whitespace-nowrap text-fog last:border-r-0 aria-pressed:bg-ridge aria-pressed:text-paper"
        >
          {o.label}
          {o.count != null && <span className="text-meta text-fog">{int(o.count)}</span>}
        </button>
      ))}
    </div>
  );
}

export function Switch({ className, ...props }: ComponentProps<typeof S.Root>) {
  return (
    <S.Root
      className={cn("relative h-[18px] w-[34px] flex-none cursor-pointer rounded-full border border-line bg-ink p-0 disabled:cursor-default disabled:opacity-50 data-[state=checked]:border-live data-[state=checked]:bg-live/20", className)}
      {...props}
    >
      <S.Thumb className="absolute top-[2px] left-[2px] block h-3 w-3 rounded-full bg-idle transition-transform data-[state=checked]:translate-x-4 data-[state=checked]:bg-live" />
    </S.Root>
  );
}

/** the marks of the integrations, by the id of their rows (GET /api/logos, asked once) */
export function useLogos() {
  return useQuery({ queryKey: ["logos"], queryFn: () => get<Record<string, string>>("/api/logos"), staleTime: Infinity }).data ?? {};
}

export function Logo({ id, className }: { id?: string | null; className?: string }) {
  const logos = useLogos();
  const src = id ? logos[id] : undefined;
  return src ? <img src={src} alt="" className={cn("inline-block h-4 w-4 flex-none object-contain", className)} /> : null;
}

/** a share as a thin bar (`fill`: the class of its colour) */
export function Bar({ value, className, fill = "bg-lucid" }: { value: number; className?: string; fill?: string }) {
  return (
    <span className={cn("block h-1.5 overflow-hidden rounded-full bg-ridge", className)}>
      <span className={cn("block h-full", fill)} style={{ width: `${Math.max(0, Math.min(100, value * 100))}%` }} />
    </span>
  );
}
