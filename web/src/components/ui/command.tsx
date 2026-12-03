// A list to search and pick from (cmdk): the values of a column, the command palette.
import { Command as C } from "cmdk";
import type { ComponentProps } from "react";
import { cn } from "@/lib/cn";

export function Command({ className, ...props }: ComponentProps<typeof C>) {
  return <C className={cn("flex flex-col text-dense", className)} {...props} />;
}

export function CommandInput({ className, ...props }: ComponentProps<typeof C.Input>) {
  return (
    <C.Input
      className={cn("mb-1 w-full rounded-sm border border-line bg-ink px-2 py-1 outline-none placeholder:text-fog focus:border-lucid", className)}
      {...props}
    />
  );
}

export function CommandList({ className, ...props }: ComponentProps<typeof C.List>) {
  return <C.List className={cn("max-h-72 overflow-auto", className)} {...props} />;
}

export function CommandEmpty({ className, ...props }: ComponentProps<typeof C.Empty>) {
  return <C.Empty className={cn("px-2 py-3 text-fog", className)} {...props} />;
}

export function CommandGroup({ className, ...props }: ComponentProps<typeof C.Group>) {
  return <C.Group className={cn("[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1 [&_[cmdk-group-heading]]:text-meta [&_[cmdk-group-heading]]:text-fog", className)} {...props} />;
}

export function CommandItem({ className, ...props }: ComponentProps<typeof C.Item>) {
  return (
    <C.Item
      className={cn("flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1 outline-none select-none data-[selected=true]:bg-ridge data-[disabled=true]:opacity-50", className)}
      {...props}
    />
  );
}
