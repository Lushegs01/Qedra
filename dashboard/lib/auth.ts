// Server-side wiring of lib/session.ts: the users file, the session cookie and same-origin checks.
import "server-only";
import { readFileSync, statSync } from "node:fs";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { configFromEnv, type OidcConfig, SsoError } from "./oidc";
import { activeUsers } from "./accounts";
import { readStore } from "./accounts-store";
import { ConfigError, hasRole, parseUsers, type Role, type User, sessionFits, verifySession } from "./session";
import { signInState } from "./signin-state";

export const COOKIE = "qedra_session";

let cache: { path: string; mtimeMs: number; users: Map<string, User> } | null = null;

/** The users file alone, re-read when it changes, so removing a user or a role takes effect on their next request. */
export function fileUsers(): Map<string, User> {
  const path = process.env.QEDRA_DASHBOARD_USERS_FILE;
  if (!path) throw new ConfigError("QEDRA_DASHBOARD_USERS_FILE is not set");
  const mtimeMs = statSync(path).mtimeMs;
  if (cache?.path !== path || cache.mtimeMs !== mtimeMs) cache = { path, mtimeMs, users: parseUsers(readFileSync(path, "utf8")) };
  return cache.users;
}

/** Everyone who may sign in: the users file, plus active self-service accounts whose ids it does not hold. */
export function users(): Map<string, User> {
  const file = fileUsers();
  const self = activeUsers(readStore(), new Set(file.keys()));
  return self.size ? new Map([...file, ...self]) : file;
}

export const nowS = (): number => Math.floor(Date.now() / 1000);

/** The signed-in user, or null. Any configuration error also gives null (fail closed). */
export async function currentUser(): Promise<User | null> {
  try {
    const now = nowS();
    const s = verifySession(process.env.QEDRA_DASHBOARD_SECRET ?? "", (await cookies()).get(COOKIE)?.value, now);
    if (s?.sid && (await signInState().revoked(s.sid, now))) return null; // signed out
    const user = s ? users().get(s.uid) : undefined;
    // not a session from before an approval, role change, disable or reset, nor one from the other account source
    return user && s && sessionFits(s, user) ? user : null;
  } catch (e) {
    if (!(e instanceof ConfigError) && !(e as NodeJS.ErrnoException).code) throw e;
    // ErrnoException codes cover a missing users file and an unreachable database alike: fail closed
    console.error(`qedra-dashboard: auth configuration error: ${(e as Error).message}`);
    return null;
  }
}

/** For pages: redirect to the login page when signed out; `ok` is false when the user lacks the role. */
export async function requirePage(role: Role, here: string): Promise<{ user: User; ok: boolean }> {
  const user = await currentUser();
  if (!user) redirect(`/login?next=${encodeURIComponent(here)}`);
  return { user, ok: hasRole(user, role) };
}

/** Refuse cross-site state changes: a POST must come from this dashboard's own pages. */
export function sameOrigin(req: Request): boolean {
  const site = req.headers.get("sec-fetch-site");
  if (site !== null && site !== "same-origin") return false;
  const origin = req.headers.get("origin");
  const host = req.headers.get("host");
  if (!origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

export function cookieSecure(): boolean {
  return process.env.QEDRA_DASHBOARD_COOKIE_INSECURE !== "1";
}

/** A relative path on this site, or "/" (no open redirects). */
export function safeNext(next: unknown): string {
  return typeof next === "string" && next.startsWith("/") && !next.startsWith("//") && !next.includes("\\") ? next : "/";
}

// ---- single sign-on --------------------------------------------------------------------------------------------

export const FLOW_COOKIE = "qedra_sso_flow";

/** The SSO configuration, or null when SSO is off. A partial or bad configuration is logged and treated as off. */
export function sso(): OidcConfig | null {
  try {
    return configFromEnv(process.env);
  } catch (e) {
    if (!(e instanceof SsoError)) throw e;
    console.error(`qedra-dashboard: SSO configuration error: ${e.message}`);
    return null;
  }
}
