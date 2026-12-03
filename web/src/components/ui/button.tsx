import { cva, type VariantProps } from "class-variance-authority";
import { Slot } from "radix-ui";
import type { ComponentProps } from "react";
import { cn } from "@/lib/cn";

const button = cva(
  "inline-flex items-center gap-2 rounded-sm border whitespace-nowrap cursor-pointer disabled:cursor-default disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "border-line bg-transparent hover:border-fog",
        primary: "border-lucid text-lucid hover:bg-lucid/10",
        danger: "border-off text-off hover:bg-off/10",
        ghost: "border-transparent text-fog hover:text-paper",
        link: "border-0 p-0 text-lucid hover:underline",
      },
      size: { default: "px-3 py-1", small: "px-2 text-dense", icon: "h-7 w-7 justify-center p-0" },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

export type ButtonProps = ComponentProps<"button"> & VariantProps<typeof button> & { asChild?: boolean };

export function Button({ className, variant, size, asChild, type = "button", ...props }: ButtonProps) {
  const Comp = asChild ? Slot.Root : "button";
  return <Comp type={asChild ? undefined : type} className={cn(button({ variant, size }), variant === "link" && "px-0 py-0", className)} {...props} />;
}
