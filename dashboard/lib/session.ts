// Dashboard identity: users file, password hashes, signed session tokens and roles. Pure functions (no Next.js), so
// they are unit-tested directly; lib/auth.ts wires them to cookies and the environment.
import { createHmac, randomBytes, scryptSync, timingSafeEqual } from "node:crypto";
import { base32Decode } from "./totp.ts";

export const ROLES = ["viewer", "scanner", "policy_editor", "approver", "auditor", "admin"] as const;
export type Role = (typeof ROLES)[number];

export type User = {
  id: string;
  name: string;
  roles: Role[];
  /** scrypt$<N>$<r>$<p>$<salt b64url>$<hash b64url>; absent for a user who signs in only with SSO. */
  password?: string;
  /** TOTP key (decoded from the base32 "totp_secret"): password sign-in then also needs a code. */
  totpKey?: Buffer;
  /** Single sign-on: the provider's subject ("sub") for this person, or a verified email address. */
  ssoSubject?: string;
  ssoEmail?: string;
  /** Name of the environment variable holding this user's own Guard approver token (never the token itself). */
  guardTokenEnv?: string;
  /** A self-service account (lib/accounts.ts), not an entry of the users file. */
  selfService?: boolean;
  /** Sessions issued before this time (Unix seconds) are no longer valid for this user. */
  since?: number;
};

export class ConfigError extends Error {}

const ID = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const ENV = /^[A-Z][A-Z0-9_]{0,127}$/;

/** Parse and validate the users file. Any malformed entry rejects the whole file (fail closed: nobody can log in). */
export function parseUsers(text: string): Map<string, User> {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    throw new ConfigError("users file is not valid JSON");
  }
  const list = (raw as { users?: unknown })?.users;
  if (!Array.isArray(list)) throw new ConfigError('users file must be {"users": [...]}');
  const out = new Map<string, User>();
  for (const [i, u] of list.entries()) {
    const e = u as Record<string, unknown>;
    const where = `users[${i}]`;
    if (typeof e.id !== "string" || !ID.test(e.id)) throw new ConfigError(`${where}.id must match ${ID}`);
    if (out.has(e.id)) throw new ConfigError(`${where}: duplicate id ${e.id}`);
    for (const k of ["sso_subject", "sso_email"] as const)
      if (e[k] !== undefined && (typeof e[k] !== "string" || !(e[k] as string).trim() || (e[k] as string).length > 255))
        throw new ConfigError(`${where}.${k} must be a non-empty string`);
    const sso = e.sso_subject !== undefined || e.sso_email !== undefined;
    if (e.password === undefined ? !sso : typeof e.password !== "string" || parseHash(e.password) === null)
      throw new ConfigError(`${where}.password must be a scrypt hash from "npm run hash-password" (or give sso_subject/sso_email)`);
    let totpKey: Buffer | undefined;
    if (e.totp_secret !== undefined) {
      const k = typeof e.totp_secret === "string" ? base32Decode(e.totp_secret) : null;
      if (!k || k.length < 16) throw new ConfigError(`${where}.totp_secret must be base32, at least 128 bits ("npm run totp-secret")`);
      if (e.password === undefined) throw new ConfigError(`${where}.totp_secret needs a password (SSO users use the provider's MFA)`);
      totpKey = k;
    }
    if (!Array.isArray(e.roles) || e.roles.length === 0 || !e.roles.every((r) => (ROLES as readonly unknown[]).includes(r)))
      throw new ConfigError(`${where}.roles must be a non-empty subset of ${ROLES.join(", ")}`);
    if (e.guard_token_env !== undefined && (typeof e.guard_token_env !== "string" || !ENV.test(e.guard_token_env)))
      throw new ConfigError(`${where}.guard_token_env must be an environment variable name`);
    out.set(e.id, {
      id: e.id,
      name: typeof e.name === "string" && e.name ? e.name : e.id,
      roles: [...new Set(e.roles as Role[])],
      password: e.password as string | undefined,
      totpKey,
      ssoSubject: e.sso_subject as string | undefined,
      ssoEmail: (e.sso_email as string | undefined)?.trim().toLowerCase(),
      guardTokenEnv: e.guard_token_env as string | undefined,
    });
  }
  const seen = new Map<string, string>();
  for (const u of out.values())
    for (const key of [u.ssoSubject && `sub:${u.ssoSubject}`, u.ssoEmail && `email:${u.ssoEmail}`]) {
      if (!key) continue;
      if (seen.has(key)) throw new ConfigError(`users ${seen.get(key)} and ${u.id} map to the same SSO identity`);
      seen.set(key, u.id);
    }
  return out;
}

/** The dashboard user an SSO identity maps to: by subject first, else by a verified email. */
export function ssoUser(users: Map<string, User>, sub: string, email: string | undefined): User | null {
  for (const u of users.values()) if (u.ssoSubject === sub) return u;
  const e = email?.trim().toLowerCase();
  if (e) for (const u of users.values()) if (u.ssoEmail === e) return u;
  return null;
}

/** Password sign-in must also give a TOTP code (QEDRA_DASHBOARD_REQUIRE_TOTP=1): a password user without one cannot sign in. */
export function totpRequired(env: NodeJS.ProcessEnv): boolean {
  return env.QEDRA_DASHBOARD_REQUIRE_TOTP === "1";
}

// ---- passwords -------------------------------------------------------------------------------------------------

const N = 1 << 15;
const R = 8;
const P = 1;
const KEYLEN = 32;
const maxmem = (n: number, r: number) => 256 * n * r; // scrypt needs 128·N·r bytes; leave headroom

type Hash = { n: number; r: number; p: number; salt: Buffer; hash: Buffer };

function parseHash(s: string): Hash | null {
  const m = /^scrypt\$(\d+)\$(\d+)\$(\d+)\$([A-Za-z0-9_-]{16,})\$([A-Za-z0-9_-]{40,})$/.exec(s);
  if (!m) return null;
  const [n, r, p] = [Number(m[1]), Number(m[2]), Number(m[3])];
  // refuse weak or absurd parameters rather than silently accepting them
  if (n < 1 << 14 || n > 1 << 20 || (n & (n - 1)) !== 0 || r < 8 || r > 32 || p < 1 || p > 4) return null;
  return { n, r, p, salt: Buffer.from(m[4], "base64url"), hash: Buffer.from(m[5], "base64url") };
}

export function hashPassword(password: string): string {
  if (password.length < 12) throw new ConfigError("passwords must be at least 12 characters");
  const salt = randomBytes(16);
  const hash = scryptSync(password.normalize("NFKC"), salt, KEYLEN, { N, r: R, p: P, maxmem: maxmem(N, R) });
  return `scrypt$${N}$${R}$${P}$${salt.toString("base64url")}$${hash.toString("base64url")}`;
}

// A valid hash of a random password, checked when the user does not exist, so a wrong user id takes as long as a
// wrong password (no user enumeration by timing).
let dummy: string | null = null;

export function verifyPassword(password: string, stored: string | undefined): boolean {
  const h = parseHash(stored ?? (dummy ??= hashPassword(randomBytes(24).toString("base64url"))));
  if (!h) return false;
  const got = scryptSync(password.normalize("NFKC"), h.salt, h.hash.length, { N: h.n, r: h.r, p: h.p, maxmem: maxmem(h.n, h.r) });
  return timingSafeEqual(got, h.hash) && stored !== undefined;
}

// ---- sessions --------------------------------------------------------------------------------------------------

export const SESSION_TTL_S = 8 * 3600;

/** `src: "self"` marks a self-service account's session (lib/accounts.ts); absent means the users file. A session is
 *  honoured only for an account from the same source, so a self-service session never carries over to a users-file
 *  entry later given the same id, nor the other way round. */
export type Session = { uid: string; iat: number; exp: number; src?: "self"; sid: string };

function mac(secret: string, body: string): string {
  return createHmac("sha256", secret).update(body).digest("base64url");
}

export function checkSecret(secret: string | undefined): string {
  if (!secret || Buffer.byteLength(secret) < 32) throw new ConfigError("QEDRA_DASHBOARD_SECRET must be set, at least 32 bytes");
  return secret;
}

/** Whether a verified session still counts for this user: issued after the user's cut-off, and for an account from
 *  the same source. */
export function sessionFits(s: Session, user: Pick<User, "selfService" | "since">): boolean {
  return s.iat >= (user.since ?? 0) && (s.src === "self") === !!user.selfService;
}

export function signSession(secret: string, uid: string, nowS: number, ttlS = SESSION_TTL_S, selfService = false): string {
  // sid names this one session, so signing out can refuse it on every instance (lib/shared-state.ts)
  const s: Session = { uid, iat: nowS, exp: nowS + ttlS, ...(selfService ? { src: "self" as const } : {}), sid: randomBytes(16).toString("base64url") };
  const body = Buffer.from(JSON.stringify(s)).toString("base64url");
  return `${body}.${mac(checkSecret(secret), body)}`;
}

/** The session, or null if the token is malformed, forged or expired. */
export function verifySession(secret: string, token: string | undefined, nowS: number): Session | null {
  if (!token) return null;
  const dot = token.indexOf(".");
  if (dot <= 0 || dot !== token.lastIndexOf(".")) return null;
  const body = token.slice(0, dot);
  const sig = Buffer.from(token.slice(dot + 1), "base64url");
  const want = Buffer.from(mac(checkSecret(secret), body), "base64url");
  if (sig.length !== want.length || !timingSafeEqual(sig, want)) return null;
  try {
    const s = JSON.parse(Buffer.from(body, "base64url").toString("utf8")) as Session;
    if (typeof s.uid !== "string" || !Number.isInteger(s.iat) || !Number.isInteger(s.exp)) return null;
    if (s.src !== undefined && s.src !== "self") return null;
    // every session carries a sid, so signing out can refuse it; a cookie from before sids existed is refused
    // (its holder signs in again once) rather than left valid until it expires whatever logout does
    if (typeof s.sid !== "string" || !/^[A-Za-z0-9_-]{16,64}$/.test(s.sid)) return null;
    if (nowS >= s.exp || s.iat > nowS + 60 || s.exp - s.iat > SESSION_TTL_S) return null;
    return s;
  } catch {
    return null;
  }
}

// ---- login throttling ------------------------------------------------------------------------------------------

export const MAX_FAILURES = 5;
export const LOCKOUT_S = 15 * 60;

/** Failed logins per key (user id and client address), in memory: a restart clears it. */
export class Throttle {
  private fails = new Map<string, number[]>();

  blocked(key: string, nowS: number): boolean {
    const recent = (this.fails.get(key) ?? []).filter((t) => nowS - t < LOCKOUT_S);
    this.fails.set(key, recent);
    return recent.length >= MAX_FAILURES;
  }

  fail(key: string, nowS: number): void {
    this.fails.set(key, [...(this.fails.get(key) ?? []), nowS]);
  }

  clear(key: string): void {
    this.fails.delete(key);
  }
}

export function hasRole(user: Pick<User, "roles"> | null, role: Role): boolean {
  return !!user && user.roles.includes(role);
}
