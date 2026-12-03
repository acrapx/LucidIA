import type { ComponentProps } from "react";
import { cn } from "@/lib/cn";

export function Input({ className, invalid, ...props }: ComponentProps<"input"> & { invalid?: boolean }) {
  return (
    <input
      aria-invalid={invalid || undefined}
      className={cn(
        "w-full min-w-0 rounded-sm border border-line bg-ink px-2 py-0.5 font-mono text-dense outline-none placeholder:text-idle focus:border-lucid",
        invalid && "border-off",
        className,
      )}
      {...props}
    />
  );
}

/** the page's search: sans, a little wider */
export function Search({ className, ...props }: ComponentProps<"input">) {
  return (
    <input
      type="search"
      className={cn("w-60 rounded-sm border border-line bg-slate px-3 py-1 outline-none placeholder:text-fog focus:border-lucid", className)}
      {...props}
    />
  );
}

export function Select({ className, ...props }: ComponentProps<"select">) {
  return <select className={cn("min-h-7 rounded-sm border border-line bg-slate px-2 text-dense outline-none focus:border-lucid", className)} {...props} />;
}
