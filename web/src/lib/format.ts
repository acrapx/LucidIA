// One format for every page: the same number, size, time or duration reads the same everywhere. A value nobody
// provided is "∅", never 0 (docs/REFERENCE.md: "A value the vendor did not provide is shown as ∅").

export const NONE = "∅";
const intFmt = new Intl.NumberFormat("fr-FR");

export const int = (n: number | null | undefined) => (n == null ? NONE : intFmt.format(n));

/** 1 234 tok, 192.9k tok, 1.2M tok */
export function tokens(n: number | null | undefined) {
  if (n == null) return NONE;
  if (n < 10_000) return `${intFmt.format(n)} tok`;
  if (n < 1_000_000) return `${(n / 1000).toFixed(1)}k tok`;
  return `${(n / 1_000_000).toFixed(2)}M tok`;
}

/** a token count for a tight place, no unit: 340, 85k, 1.2M */
export function compact(n: number | null | undefined) {
  if (n == null) return NONE;
  if (n < 1000) return String(n);
  if (n < 1_000_000) return `${n < 10_000 ? (n / 1000).toFixed(1) : Math.round(n / 1000)}k`;
  return `${n < 10_000_000 ? (n / 1_000_000).toFixed(1) : Math.round(n / 1_000_000)}M`;
}

/** the time left until a moment: "45 min", "2 h 10", "3 d 4 h"; "now" once it has passed */
export function until(iso: string | null | undefined) {
  if (!iso) return NONE;
  const min = Math.round((new Date(iso).getTime() - Date.now()) / 60000);
  if (min <= 0) return "now";
  if (min < 60) return `${min} min`;
  if (min < 48 * 60) return min % 60 ? `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")}` : `${min / 60} h`;
  const hours = Math.round(min / 60);  // whole hours first: 2 d 23 h 59 min reads "3 d", never "2 d 24 h"
  return hours % 24 ? `${Math.floor(hours / 24)} d ${hours % 24} h` : `${hours / 24} d`;
}

export function size(bytes: number | null | undefined) {
  if (bytes == null) return NONE;
  const units = ["B", "KB", "MB", "GB"];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${i ? v.toFixed(1) : v} ${units[i]}`;
}

export function ms(n: number | null | undefined) {
  if (n == null) return NONE;
  if (n < 1000) return `${n} ms`;
  if (n < 60_000) return `${(n / 1000).toFixed(1)} s`;
  return `${Math.floor(n / 60_000)} min ${String(Math.round(n / 1000) % 60).padStart(2, "0")}`;
}

export const usd = (v: number | null | undefined) => (v == null ? NONE : `$${v < 0.01 ? v.toFixed(4) : v.toFixed(2)}`);

/** a share of a whole: "72%"; 0% or 100% only when it is exactly that, near the ends one decimal ("99.8%", "0.4%") */
export function pct(part: number | null | undefined, whole: number | null | undefined) {
  if (!whole || part == null) return NONE;
  const p = (part / whole) * 100;
  if (p > 0 && p < 1) return `${Math.max(Math.round(p * 10) / 10, 0.1)}%`;
  if (p > 99 && p < 100) return `${Math.min(Math.round(p * 10) / 10, 99.9)}%`;
  return `${Math.round(p)}%`;
}

/** "now", "4 min ago", "3 h ago", "12 d ago" */
export function ago(iso: string | null | undefined) {
  if (!iso) return NONE;
  const min = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (min < 1) return "now";
  if (min < 60) return `${min} min ago`;
  if (min < 48 * 60) return `${Math.round(min / 60)} h ago`;
  return `${Math.round(min / 1440)} d ago`;
}

/** "13/11/2026 10:25", local time */
export const when = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" }) : NONE;
/** "13/11/2026 10:25:07" */
export const whenExact = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "medium" }) : NONE;
/** "10:25:07" */
export const clock = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : NONE;

/** ~ for the home folder, as the pages write paths */
export const shortPath = (path: string | null | undefined, home?: string | null) =>
  home && path?.startsWith(home) ? `~${path.slice(home.length)}` : path ?? "";

/** a stable hue for an id (a session's colour) */
export const hue = (id: string) => [...id].reduce((n, c) => (n * 31 + c.charCodeAt(0)) % 360, 7);
