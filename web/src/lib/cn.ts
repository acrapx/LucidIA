import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

/** class names joined, the later Tailwind utility winning over an earlier one of the same kind */
export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs));
