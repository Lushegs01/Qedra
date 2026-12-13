// Server-side only: the dashboard holds the QEDRA API token and each user's own Guard approver token, and never
// sends them to the browser. Guard calls go out with the signed-in user's token, so Guard sees (and audit-logs, and
// applies maker-checker to) the real person, not a shared dashboard identity.
import "server-only";
import type { User } from "./session";

export type Backend = "api" | "guard";

type Target = { base: string; token: string };

function target(b: Backend, user: User): Target | null {
  const base = b === "api" ? process.env.QEDRA_API_URL : process.env.QEDRA_GUARD_URL;
  const token = b === "api" ? process.env.QEDRA_API_TOKEN : user.guardTokenEnv && process.env[user.guardTokenEnv];
  if (!base || !token) return null;
  return { base: base.replace(/\/+$/, ""), token };
}

export function configured(b: Backend, user: User): boolean {
  return target(b, user) !== null;
}

export class BackendError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** Fetch from the API or gateway with the server-held bearer token. Throws BackendError on any non-2xx or network error. */
export async function call(b: Backend, path: string, user: User, init: RequestInit = {}): Promise<Response> {
  const t = target(b, user);
  if (!t)
    throw new BackendError(503, b === "api" ? "QEDRA_API_URL/QEDRA_API_TOKEN not set" : "QEDRA_GUARD_URL or this user's Guard token not set");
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

export async function json<T>(b: Backend, path: string, user: User, init: RequestInit = {}): Promise<T> {
  return (await call(b, path, user, init)).json() as Promise<T>;
}
