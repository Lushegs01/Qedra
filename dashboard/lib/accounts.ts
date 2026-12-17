// Self-service accounts: people who signed up on the dashboard, kept in a JSON file the dashboard writes
// (QEDRA_DASHBOARD_ACCOUNTS_FILE), apart from the administrator's read-only users file. Pure functions on the parsed
// store (no Next.js, no file access), so they are unit-tested directly; lib/accounts-store.ts reads and writes it.
//
// Rules:
// - A new account is "pending" and cannot sign in until an administrator approves it and picks its roles.
// - Self-service accounts can only hold GRANTABLE roles. Approver and auditor act in Guard with the person's own Guard
//   token, which only the users file can name, and admin stays in the users file, so nothing a dashboard admin does
//   here can make someone an approver or an admin.
// - The users file wins: an id it holds cannot be signed up for, and a store entry with that id is ignored.
// - Password reset is by a one-time link an administrator issues: the store keeps only its SHA-256, it expires after
//   RESET_TTL_S, and using it ends every session the account had.
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import { ConfigError, hashPassword, type Role, type User } from "./session.ts";

export const GRANTABLE = ["viewer", "scanner", "policy_editor"] as const satisfies readonly Role[];
export type Grantable = (typeof GRANTABLE)[number];

export const STATUSES = ["pending", "active", "disabled"] as const;
export type Status = (typeof STATUSES)[number];

export const RESET_TTL_S = 30 * 60;
export const MAX_PENDING = 100;
export const ID = /^[a-z0-9][a-z0-9._-]{2,63}$/;
const NAME_MAX = 80;

export type Account = {
  id: string;
  name: string;
  password: string;
  status: Status;
  roles: Grantable[];
  created: number;
  /** Sessions issued before this time are refused (set on approval, role change, disable and password reset). */
  since: number;
  /** Who last approved, disabled or changed the account, and when. */
  decided_by?: string;
  decided_at?: number;
  reset?: { hash: string; exp: number; by: string };
};

export type Store = { version: 1; accounts: Account[] };

export class AccountError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

export const emptyStore = (): Store => ({ version: 1, accounts: [] });

const isInt = (v: unknown): v is number => Number.isInteger(v) && (v as number) >= 0;

/** Parse and validate the store. Any malformed entry rejects the whole file (fail closed, like the users file). */
export function parseStore(text: string): Store {
  if (!text.trim()) return emptyStore();
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    throw new ConfigError("accounts file is not valid JSON");
  }
  const r = raw as { version?: unknown; accounts?: unknown };
  if (r?.version !== 1 || !Array.isArray(r.accounts)) throw new ConfigError('accounts file must be {"version": 1, "accounts": [...]}');
  const seen = new Set<string>();
  const accounts = r.accounts.map((a, i): Account => {
    const e = a as Record<string, unknown>;
    const where = `accounts[${i}]`;
    if (typeof e.id !== "string" || !ID.test(e.id) || seen.has(e.id)) throw new ConfigError(`${where}.id is missing, malformed or repeated`);
    seen.add(e.id);
    if (typeof e.name !== "string" || !e.name.trim() || e.name.length > NAME_MAX) throw new ConfigError(`${where}.name is invalid`);
    if (typeof e.password !== "string" || !e.password.startsWith("scrypt$")) throw new ConfigError(`${where}.password is not a scrypt hash`);
    if (!(STATUSES as readonly unknown[]).includes(e.status)) throw new ConfigError(`${where}.status is invalid`);
    if (!Array.isArray(e.roles) || !e.roles.every((x) => (GRANTABLE as readonly unknown[]).includes(x)))
      throw new ConfigError(`${where}.roles may only hold ${GRANTABLE.join(", ")}`);
    if (e.status === "active" && e.roles.length === 0) throw new ConfigError(`${where}: an active account needs a role`);
    if (!isInt(e.created) || !isInt(e.since)) throw new ConfigError(`${where}: created and since must be times`);
    let reset: Account["reset"];
    if (e.reset !== undefined) {
      const x = e.reset as Record<string, unknown>;
      if (typeof x?.hash !== "string" || !/^[0-9a-f]{64}$/.test(x.hash) || !isInt(x.exp) || typeof x.by !== "string")
        throw new ConfigError(`${where}.reset is invalid`);
      reset = { hash: x.hash, exp: x.exp, by: x.by };
    }
    return {
      id: e.id, name: e.name, password: e.password, status: e.status as Status, roles: [...new Set(e.roles as Grantable[])],
      created: e.created, since: e.since,
      ...(typeof e.decided_by === "string" ? { decided_by: e.decided_by } : {}),
      ...(isInt(e.decided_at) ? { decided_at: e.decided_at } : {}),
      ...(reset ? { reset } : {}),
    };
  });
  return { version: 1, accounts };
}

export const serializeStore = (s: Store): string => JSON.stringify(s, null, 2) + "\n";

/** Active self-service accounts as dashboard users. Ids the users file holds are skipped (the users file wins). */
export function activeUsers(store: Store, fileIds: Set<string>): Map<string, User> {
  const out = new Map<string, User>();
  for (const a of store.accounts)
    if (a.status === "active" && !fileIds.has(a.id))
      out.set(a.id, { id: a.id, name: a.name, roles: [...a.roles], password: a.password, selfService: true, since: a.since });
  return out;
}

export function find(store: Store, id: string): Account | undefined {
  return store.accounts.find((a) => a.id === id);
}

function cleanName(name: string): string {
  // eslint-disable-next-line no-control-regex
  const n = name.replace(/[\u0000-\u001f\u007f]/g, "").replace(/\s+/g, " ").trim();
  if (!n || n.length > NAME_MAX) throw new AccountError("name", `Give your name (at most ${NAME_MAX} characters).`);
  return n;
}

export function checkNewPassword(password: string, confirm: string): void {
  if (password !== confirm) throw new AccountError("mismatch", "The two passwords do not match.");
  if (password.length < 12) throw new AccountError("weak", "Use at least 12 characters.");
  if (password.length > 256) throw new AccountError("weak", "Use at most 256 characters.");
}

/** Add a pending account. Throws AccountError("taken" | "full" | ...) without changing the store. */
export function signUp(store: Store, fileIds: Set<string>, input: { id: string; name: string; password: string; confirm: string }, now: number): Account {
  const id = input.id.trim().toLowerCase();
  if (!ID.test(id)) throw new AccountError("id", "User ids are 3 to 64 characters: lowercase letters, digits, dot, dash or underscore, starting with a letter or digit.");
  const name = cleanName(input.name);
  checkNewPassword(input.password, input.confirm);
  if (fileIds.has(id) || find(store, id)) throw new AccountError("taken", "That user id is taken. Choose another.");
  if (store.accounts.filter((a) => a.status === "pending").length >= MAX_PENDING)
    throw new AccountError("full", "Too many accounts are waiting for approval. Try again later or ask an administrator.");
  const acct: Account = { id, name, password: hashPassword(input.password), status: "pending", roles: [], created: now, since: now };
  store.accounts.push(acct);
  return acct;
}

function mustFind(store: Store, id: string): Account {
  const a = find(store, id);
  if (!a) throw new AccountError("missing", "No such account.");
  return a;
}

function grantable(roles: unknown[]): Grantable[] {
  const out = [...new Set(roles)];
  if (!out.length) throw new AccountError("roles", "Pick at least one role.");
  if (!out.every((r) => (GRANTABLE as readonly unknown[]).includes(r)))
    throw new AccountError("roles", `Self-service accounts can hold only ${GRANTABLE.join(", ")}.`);
  return out as Grantable[];
}

/** Approve a pending account, change an active one's roles, or re-enable a disabled one. Ends its earlier sessions. */
export function activate(store: Store, id: string, roles: unknown[], by: string, now: number): Account {
  const a = mustFind(store, id);
  a.roles = grantable(roles);
  a.status = "active";
  a.since = now;
  a.decided_by = by;
  a.decided_at = now;
  return a;
}

export function disable(store: Store, id: string, by: string, now: number): Account {
  const a = mustFind(store, id);
  a.status = "disabled";
  a.since = now;
  a.decided_by = by;
  a.decided_at = now;
  delete a.reset;
  return a;
}

/** Remove an account (rejecting a sign-up, or deleting a disabled one). */
export function remove(store: Store, id: string): Account {
  const a = mustFind(store, id);
  store.accounts = store.accounts.filter((x) => x !== a);
  return a;
}

const digest = (token: string) => createHash("sha256").update(token, "utf8").digest("hex");

/** Issue a one-time reset token for an active account. Returns the token (shown once); the store keeps its hash. */
export function issueReset(store: Store, id: string, by: string, now: number): string {
  const a = mustFind(store, id);
  if (a.status !== "active") throw new AccountError("inactive", "Only active accounts can get a reset link. Approve or re-enable it first.");
  const token = randomBytes(32).toString("base64url");
  a.reset = { hash: digest(token), exp: now + RESET_TTL_S, by };
  return token;
}

/** The account a reset token belongs to, if it is current; null otherwise. Constant-time per stored hash. */
export function resetTarget(store: Store, token: string, now: number): Account | null {
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) return null;
  const want = Buffer.from(digest(token), "hex");
  for (const a of store.accounts)
    if (a.reset && a.status === "active" && now < a.reset.exp && timingSafeEqual(Buffer.from(a.reset.hash, "hex"), want)) return a;
  return null;
}

/** Use a reset token: set the new password, spend the token and end every earlier session. */
export function completeReset(store: Store, token: string, password: string, confirm: string, now: number): Account {
  const a = resetTarget(store, token, now);
  if (!a) throw new AccountError("expired", "This reset link is invalid, used or expired. Ask an administrator for a new one.");
  checkNewPassword(password, confirm);
  a.password = hashPassword(password);
  a.since = now;
  delete a.reset;
  return a;
}

/** What an administrator sees: never the password hash or the reset hash. */
export type AccountView = Omit<Account, "password" | "reset"> & { resetPending: boolean };

export function view(store: Store, now: number): AccountView[] {
  return store.accounts.map(({ password: _p, reset, ...rest }) => ({ ...rest, resetPending: !!reset && now < reset.exp }));
}

/** At most `limit` events in any `windowS` seconds, in memory, per process (sign-ups, reset attempts). */
export class Window {
  private times: number[] = [];
  private limit: number;
  private windowS: number;
  constructor(limit: number, windowS: number) {
    this.limit = limit;
    this.windowS = windowS;
  }

  /** Record an event if there is room; false (and nothing recorded) when the limit is reached. */
  take(nowS: number): boolean {
    this.times = this.times.filter((t) => nowS - t < this.windowS);
    if (this.times.length >= this.limit) return false;
    this.times.push(nowS);
    return true;
  }
}

export const SIGNUPS_PER_HOUR = 20;
export const RESET_TRIES_PER_15M = 30;
