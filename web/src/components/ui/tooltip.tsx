import { Tooltip as T } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/lib/cn";

/** a tooltip with a body of its own (the native `title` takes plain text only, after a long delay) */
export function Tip({ content, children, side = "bottom", className }: {
  content: ReactNode;
  children: ReactNode;
  side?: ComponentProps<typeof T.Content>["side"];
  className?: string;
}) {
  return (
    <T.Provider delayDuration={120} skipDelayDuration={300}>
      <T.Root>
        <T.Trigger asChild>{children}</T.Trigger>
        <T.Portal>
          <T.Content
            side={side}
            sideOffset={8}
            collisionPadding={12}
            className={cn("z-[60] max-w-80 rounded-sm border border-line bg-pit px-3 py-2 text-dense shadow-lg shadow-black/50", className)}
          >
            {content}
            <T.Arrow className="fill-line" />
          </T.Content>
        </T.Portal>
      </T.Root>
    </T.Provider>
  );
}
