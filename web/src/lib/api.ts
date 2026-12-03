// The one way the pages talk to the dashboard. Everything they show is computed there (IA/PLAN_REFONTE.md rule 6):
// the pages ask and display, they never count on their own.

/** An answer the dashboard refused: its message, the column it is about when it names one (Explorer filters), and
 * its whole body (the errors of each field of a form, System › Settings). */
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly field: string | null = null, readonly body: Record<string, unknown> = {}) {
    super(message);
  }
}

async function failure(res: Response): Promise<ApiError> {
  const body = await res.json().catch(() => ({}));
  const d = body?.detail;
  const message = typeof d === "string" ? d
    : Array.isArray(d) ? d.map((x: { msg?: string }) => x.msg).join(", ")
      : d?.message ?? `HTTP ${res.status}`;
  return new ApiError(message, res.status, d?.field ?? null, body ?? {});
}

export async function get<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) throw await failure(res);
  return res.json() as Promise<T>;
}

type Body = Record<string, unknown> | unknown[] | undefined;

/** POST, PUT or DELETE. `confirm`: the X-Lucidia-Confirm value an action asks for (a page of another site cannot
 * send it: no CORS preflight is ever granted). */
export async function send<T = unknown>(method: "POST" | "PUT" | "DELETE", url: string, body?: Body, confirm?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (confirm) headers["X-Lucidia-Confirm"] = confirm;
  const res = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!res.ok) throw await failure(res);
  const text = await res.text();
  return (text ? JSON.parse(text) : null) as T;
}

/** a query string from the values that are set */
export function qs(params: Record<string, string | number | boolean | null | undefined>) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "" && v !== false) p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}
