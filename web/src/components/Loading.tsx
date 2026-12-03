import type { ReactNode } from "react";

/** a query's answer drawn once it is there: a skeleton while it comes, its error in words */
export function Loading<T>({ q, children, rows = 1 }: { q: { data?: T; error: unknown; isPending: boolean }; children: (d: T) => ReactNode; rows?: number }) {
  if (q.error) return <p className="text-dense text-off">{(q.error as Error).message || "not readable"}</p>;
  if (q.isPending || q.data === undefined) return <>{Array.from({ length: rows }, (_, k) => <div key={k} className="skeleton" />)}</>;
  return <>{children(q.data)}</>;
}
