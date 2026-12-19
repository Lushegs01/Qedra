// Sign-in state that must hold across every dashboard process: failed-login counters (lockout), the last two-factor
// time step each user signed in with (replay refusal) and signed-out sessions (server-side logout). With
// QEDRA_DASHBOARD_DATABASE_URL set it lives in Postgres, so several dashboard instances behind one address share it
// and a restart keeps it; without it, it lives in this process's memory (one instance only, cleared by a restart).
import { LOCKOUT_S, MAX_FAILURES } from "./session.ts";

export interface SignInState {
  /**
   * Reserve one sign-in attempt for `key`, atomically: true if it may go ahead, false once MAX_FAILURES attempts
   * have been reserved in the current LOCKOUT_S window. Check and count are one step, so a burst of concurrent
   * guesses (on one instance or several) gets at most MAX_FAILURES tries. A reserved attempt counts as a failure
   * until `clear` (called after a successful sign-in).
   */
  reserve(key: string, nowS: number): Promise<boolean>;
  clear(key: string): Promise<void>;
  /** True and recorded if `step` is newer than the user's last one; false for a replayed or older code. */
  useStep(uid: string, step: number): Promise<boolean>;
  /** Refuse the session `sid` from now until `expS` (its own expiry; nothing is kept after it). */
  revoke(sid: string, expS: number, nowS: number): Promise<void>;
  revoked(sid: string, nowS: number): Promise<boolean>;
}

export class MemoryState implements SignInState {
  private attempts = new Map<string, { start: number; n: number }>();
  private steps = new Map<string, number>();
  private out = new Map<string, number>();

  async reserve(key: string, nowS: number): Promise<boolean> {
    // no await before the update: atomic within this process
    for (const [k, a] of this.attempts) if (a.start <= nowS - LOCKOUT_S) this.attempts.delete(k);
    const a = this.attempts.get(key) ?? { start: nowS, n: 0 };
    a.n += 1;
    this.attempts.set(key, a);
    return a.n <= MAX_FAILURES;
  }

  async clear(key: string): Promise<void> {
    this.attempts.delete(key);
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
CREATE TABLE IF NOT EXISTS dashboard_login_attempts (key TEXT PRIMARY KEY, start BIGINT NOT NULL, n INT NOT NULL);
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

  async reserve(key: string, nowS: number): Promise<boolean> {
    // One statement: the row lock taken by ON CONFLICT serialises concurrent attempts on the same key across
    // every instance, so check and count cannot be split. A window older than LOCKOUT_S starts again at 1.
    const r = await this.q(
      `INSERT INTO dashboard_login_attempts AS a (key, start, n) VALUES ($1, $2, 1)
       ON CONFLICT (key) DO UPDATE SET
         start = CASE WHEN a.start <= $2 - $3 THEN $2 ELSE a.start END,
         n = CASE WHEN a.start <= $2 - $3 THEN 1 ELSE a.n + 1 END
       RETURNING n`,
      [key, nowS, LOCKOUT_S],
    );
    const n = Number(r.rows[0]?.n);
    if (!Number.isFinite(n)) throw new Error("sign-in attempt not recorded");
    if (Math.random() < 0.01) await this.q("DELETE FROM dashboard_login_attempts WHERE start <= $1", [nowS - LOCKOUT_S]);
    return n <= MAX_FAILURES;
  }

  async clear(key: string): Promise<void> {
    await this.q("DELETE FROM dashboard_login_attempts WHERE key = $1", [key]);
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
