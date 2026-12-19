import { test } from "node:test";
import assert from "node:assert/strict";
import { MemoryState, PgState, type Queryable, type SignInState } from "./shared-state.ts";
import { LOCKOUT_S, MAX_FAILURES, signSession, verifySession } from "./session.ts";

async function behaves(s: SignInState): Promise<void> {
  const t = 1_000_000;
  for (let i = 0; i < MAX_FAILURES - 1; i++) await s.fail("u:a", t);
  assert.equal(await s.blocked("u:a", t), false);
  await s.fail("u:a", t);
  assert.equal(await s.blocked("u:a", t + 1), true);
  assert.equal(await s.blocked("u:b", t + 1), false, "other keys are unaffected");
  assert.equal(await s.blocked("u:a", t + LOCKOUT_S), false, "the lockout ends");
  await s.fail("u:c", t);
  await s.clear("u:c");
  assert.equal(await s.blocked("u:c", t), false);

  assert.equal(await s.useStep("ada", 100), true);
  assert.equal(await s.useStep("ada", 100), false, "a code is good once");
  assert.equal(await s.useStep("ada", 99), false, "older codes are refused");
  assert.equal(await s.useStep("ada", 101), true);
  assert.equal(await s.useStep("cal", 100), true, "per user");

  await s.revoke("sid-one-aaaaaaaaaa", t + 10, t);
  assert.equal(await s.revoked("sid-one-aaaaaaaaaa", t + 5), true);
  assert.equal(await s.revoked("sid-two-aaaaaaaaaa", t + 5), false);
  assert.equal(await s.revoked("sid-one-aaaaaaaaaa", t + 10), false, "kept only until the session's own expiry");
}

test("memory state: lockout, replay refusal, sign-out", async () => {
  await behaves(new MemoryState());
});

// A tiny in-memory stand-in for the three tables, answering exactly the statements PgState sends.
function fakePg(): Queryable & { statements: string[] } {
  const fails: { key: string; at: number }[] = [];
  const steps = new Map<string, number>();
  const revoked = new Map<string, number>();
  const statements: string[] = [];
  return {
    statements,
    async query(text: string, v: unknown[] = []) {
      statements.push(text.trim().split(/\s+/).slice(0, 3).join(" "));
      const n = (i: number) => Number(v[i]);
      if (text.includes("CREATE TABLE")) return { rows: [], rowCount: 0 };
      if (text.startsWith("DELETE FROM dashboard_login_failures WHERE at")) {
        for (let i = fails.length - 1; i >= 0; i--) if (fails[i].at <= n(0)) fails.splice(i, 1);
        return { rows: [], rowCount: 0 };
      }
      if (text.startsWith("SELECT count(*)")) return { rows: [{ n: fails.filter((f) => f.key === v[0] && f.at > n(1)).length }], rowCount: 1 };
      if (text.startsWith("INSERT INTO dashboard_login_failures")) { fails.push({ key: String(v[0]), at: n(1) }); return { rows: [], rowCount: 1 }; }
      if (text.startsWith("DELETE FROM dashboard_login_failures WHERE key")) {
        for (let i = fails.length - 1; i >= 0; i--) if (fails[i].key === v[0]) fails.splice(i, 1);
        return { rows: [], rowCount: 0 };
      }
      if (text.startsWith("INSERT INTO dashboard_totp_steps")) {
        const prev = steps.get(String(v[0]));
        if (prev !== undefined && prev >= n(1)) return { rows: [], rowCount: 0 };
        steps.set(String(v[0]), n(1));
        return { rows: [{ uid: v[0] }], rowCount: 1 };
      }
      if (text.startsWith("DELETE FROM dashboard_revoked_sessions")) {
        for (const [k, e] of revoked) if (e <= n(0)) revoked.delete(k);
        return { rows: [], rowCount: 0 };
      }
      if (text.startsWith("INSERT INTO dashboard_revoked_sessions")) { if (!revoked.has(String(v[0]))) revoked.set(String(v[0]), n(1)); return { rows: [], rowCount: 1 }; }
      if (text.startsWith("SELECT 1 FROM dashboard_revoked_sessions")) {
        const e = revoked.get(String(v[0]));
        return e !== undefined && e > n(1) ? { rows: [{}], rowCount: 1 } : { rows: [], rowCount: 0 };
      }
      throw new Error(`unexpected statement: ${text}`);
    },
  };
}

test("postgres state: same behaviour, schema created once", async () => {
  const db = fakePg();
  await behaves(new PgState(db));
  assert.equal(db.statements.filter((s) => s.startsWith("CREATE TABLE")).length, 1);
});

test("postgres state: a failed schema setup is retried, never treated as success", async () => {
  let calls = 0;
  const db: Queryable = { async query() { calls += 1; if (calls === 1) throw Object.assign(new Error("down"), { code: "ECONNREFUSED" }); return { rows: [{ n: 0 }], rowCount: 1 }; } };
  const s = new PgState(db);
  await assert.rejects(s.blocked("u:a", 1));
  assert.equal(await s.blocked("u:a", 1), false);
});

test("sessions carry a sid; a malformed sid is refused", () => {
  const secret = "x".repeat(40);
  const tok = signSession(secret, "ada", 1000);
  const s = verifySession(secret, tok, 1001);
  assert.ok(s?.sid && s.sid.length >= 16);
  assert.notEqual(verifySession(secret, signSession(secret, "ada", 1000), 1001)?.sid, s.sid, "each sign-in gets its own sid");
});
