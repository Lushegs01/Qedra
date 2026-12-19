// Sign-in state that must hold across every dashboard process: failed-login counters (lockout), the last two-factor
// time step each user signed in with (replay refusal) and signed-out sessions (server-side logout). With
// QEDRA_DASHBOARD_DATABASE_URL set it lives in Postgres, so several dashboard instances behind one address share it
// and a restart keeps it; without it, it lives in this process's memory (one instance only, cleared by a restart).
import { LOCKOUT_S, MAX_FAILURES } from "./session.ts";

export interface SignInState {
  /** True when `key` has had MAX_FAILURES failures within LOCKOUT_S before `nowS`. */
  blocked(key: string, nowS: number): Promise<boolean>;
  fail(key: string, nowS: number): Promise<void>;
  clear(key: string): Promise<void>;
  /** True and recorded if `step` is newer than the user's last one; false for a replayed or older code. */
  useStep(uid: string, step: number): Promise<boolean>;
  /** Refuse the session `sid` from now until `expS` (its own expiry; nothing is kept after it). */
  revoke(sid: string, expS: number, nowS: number): Promise<void>;
  revoked(sid: string, nowS: number): Promise<boolean>;
}

export class MemoryState implements SignInState {
  private fails = new Map<string, number[]>();
  private steps = new Map<string, number>();
  private out = new Map<string, number>();

  async blocked(key: string, nowS: number): Promise<boolean> {
    const recent = (this.fails.get(key) ?? []).filter((t) => nowS - t < LOCKOUT_S);
    if (recent.length) this.fails.set(key, recent);
    else this.fails.delete(key);
    return recent.length >= MAX_FAILURES;
  }

  async fail(key: string, nowS: number): Promise<void> {
    this.fails.set(key, [...(this.fails.get(key) ?? []), nowS]);
  }

  async clear(key: string): Promise<void> {
    this.fails.delete(key);
  }

  async useStep(uid: string, step: number): Promise<boolean> {
    const prev = this.steps.get(uid);
    if (prev !== undefined && step <= prev) return false;
    this.steps.set(uid, step);
    return true;
  }

  async revoke(sid: string, expS: number, nowS: number): Promise<void> {
    for (const [k, e] of this.out) if (e <= nowS) this.out.delete(k);
    this.out.set(sid, expS);
  }

  async revoked(sid: string, nowS: number): Promise<boolean> {
    const e = this.out.get(sid);
    return e !== undefined && e > nowS;
  }
}

/** The subset of a `pg` Pool this module uses (a fake in tests). */
export type Queryable = { query(text: string, values?: unknown[]): Promise<{ rows: Record<string, unknown>[]; rowCount: number | null }> };

const SCHEMA = `
CREATE TABLE IF NOT EXISTS dashboard_login_failures (key TEXT NOT NULL, at BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS dashboard_login_failures_key ON dashboard_login_failures (key, at);
CREATE TABLE IF NOT EXISTS dashboard_totp_steps (uid TEXT PRIMARY KEY, step BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS dashboard_revoked_sessions (sid TEXT PRIMARY KEY, exp BIGINT NOT NULL);
`;

export class PgState implements SignInState {
  private ready: Promise<unknown> | null = null;
  private db: Queryable;

  constructor(db: Queryable) {
    this.db = db;
  }

  private async q(text: string, values: unknown[] = []) {
    this.ready ??= this.db.query(SCHEMA).catch((e: unknown) => {
      this.ready = null; // try again on the next request
      throw e;
    });
    await this.ready;
    return this.db.query(text, values);
  }

  async blocked(key: string, nowS: number): Promise<boolean> {
    await this.q("DELETE FROM dashboard_login_failures WHERE at <= $1", [nowS - LOCKOUT_S]);
    const r = await this.q("SELECT count(*)::int AS n FROM dashboard_login_failures WHERE key = $1 AND at > $2", [key, nowS - LOCKOUT_S]);
    return Number(r.rows[0]?.n ?? 0) >= MAX_FAILURES;
  }

  async fail(key: string, nowS: number): Promise<void> {
    await this.q("INSERT INTO dashboard_login_failures (key, at) VALUES ($1, $2)", [key, nowS]);
  }

  async clear(key: string): Promise<void> {
    await this.q("DELETE FROM dashboard_login_failures WHERE key = $1", [key]);
  }

  async useStep(uid: string, step: number): Promise<boolean> {
    // one statement, so two instances given the same code at once cannot both accept it
    const r = await this.q(
      `INSERT INTO dashboard_totp_steps (uid, step) VALUES ($1, $2)
       ON CONFLICT (uid) DO UPDATE SET step = EXCLUDED.step WHERE dashboard_totp_steps.step < EXCLUDED.step
       RETURNING uid`,
      [uid, step],
    );
    return (r.rowCount ?? 0) === 1;
  }

  async revoke(sid: string, expS: number, nowS: number): Promise<void> {
    await this.q("DELETE FROM dashboard_revoked_sessions WHERE exp <= $1", [nowS]);
    await this.q("INSERT INTO dashboard_revoked_sessions (sid, exp) VALUES ($1, $2) ON CONFLICT (sid) DO NOTHING", [sid, expS]);
  }

  async revoked(sid: string, nowS: number): Promise<boolean> {
    const r = await this.q("SELECT 1 FROM dashboard_revoked_sessions WHERE sid = $1 AND exp > $2", [sid, nowS]);
    return (r.rowCount ?? 0) > 0;
  }
}
