// Server-side only: the dashboard holds the QEDRA API and Guard approver tokens and never sends them to the browser.
import "server-only";

export type Backend = "api" | "guard";

type Target = { base: string; token: string };

function target(b: Backend): Target | null {
  const base = b === "api" ? process.env.QEDRA_API_URL : process.env.QEDRA_GUARD_URL;
  const token = b === "api" ? process.env.QEDRA_API_TOKEN : process.env.QEDRA_APPROVER_TOKEN;
  if (!base || !token) return null;
  return { base: base.replace(/\/+$/, ""), token };
}

export function configured(b: Backend): boolean {
  return target(b) !== null;
}

export class BackendError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** Fetch from the API or gateway with the server-held bearer token. Throws BackendError on any non-2xx or network error. */
export async function call(b: Backend, path: string, init: RequestInit = {}): Promise<Response> {
  const t = target(b);
  if (!t) throw new BackendError(503, `${b === "api" ? "QEDRA_API_URL/QEDRA_API_TOKEN" : "QEDRA_GUARD_URL/QEDRA_APPROVER_TOKEN"} not set`);
  let res: Response;
  try {
    res = await fetch(t.base + path, {
      ...init,
      cache: "no-store",
      headers: { ...(init.headers ?? {}), Authorization: `Bearer ${t.token}` },
    });
  } catch (e) {
    throw new BackendError(502, `${b} unreachable: ${(e as Error).message}`);
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = (await res.clone().json()) as { detail?: unknown; reason?: unknown };
      detail = String(j.detail ?? j.reason ?? detail);
    } catch {
      /* not JSON */
    }
    throw new BackendError(res.status, detail);
  }
  return res;
}

export async function json<T>(b: Backend, path: string, init: RequestInit = {}): Promise<T> {
  return (await call(b, path, init)).json() as Promise<T>;
}
