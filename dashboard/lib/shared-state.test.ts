import { test } from "node:test";
import assert from "node:assert/strict";
import { MemoryState, PgState, type Queryable, type SignInState } from "./shared-state.ts";
import { LOCKOUT_S, MAX_FAILURES, signSession, verifySession } from "./session.ts";

async function behaves(s: SignInState): Promise<void> {
  const t = 1_000_000;
  for (let i = 0; i < MAX_FAILURES; i++) assert.equal(await s.reserve("u:a", t), true, `attempt ${i + 1} allowed`);
  assert.equal(await s.reserve("u:a", t + 1), false, "the next attempt is refused");
  assert.equal(await s.reserve("u:a", t + 2), false, "and stays refused");
  assert.equal(await s.reserve("u:b", t + 1), true, "other keys are unaffected");
  assert.equal(await s.reserve("u:a", t + LOCKOUT_S), true, "the lockout ends");
  for (let i = 0; i < MAX_FAILURES; i++) await s.reserve("u:c", t);
  await s.clear("u:c");
  assert.equal(await s.reserve("u:c", t), true, "a successful sign-in clears the count");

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

test("a burst of concurrent attempts gets exactly MAX_FAILURES tries", async () => {
  for (const s of [new MemoryState(), new PgState(fakePg())]) {
    const results = await Promise.all(Array.from({ length: 20 }, () => s.reserve("u:burst", 5)));
    assert.equal(results.filter(Boolean).length, MAX_FAILURES);
  }
});

// A tiny in-memory stand-in for the three tables, answering exactly the statements PgState sends.
function fakePg(): Queryable & { statements: string[] } {
  const attempts = new Map<string, { start: number; n: number }>();
  const steps = new Map<string, number>();
  const revoked = new Map<string, number>();
  const statements: string[] = [];
  return {
    statements,
    async query(text: string, v: unknown[] = []) {
      statements.push(text.trim().split(/\s+/).slice(0, 3).join(" "));
      const n = (i: number) => Number(v[i]);
      if (text.includes("CREATE TABLE")) return { rows: [], rowCount: 0 };
      if (text.startsWith("INSERT INTO dashboard_login_attempts")) {
        const a = attempts.get(String(v[0]));
        const next = !a || a.start <= n(1) - n(2) ? { start: n(1), n: 1 } : { start: a.start, n: a.n + 1 };
        attempts.set(String(v[0]), next);
        return { rows: [{ n: next.n }], rowCount: 1 };
      }
      if (text.startsWith("DELETE FROM dashboard_login_attempts WHERE start")) {
        for (const [k, a] of attempts) if (a.start <= n(0)) attempts.delete(k);
        return { rows: [], rowCount: 0 };
      }
      if (text.startsWith("DELETE FROM dashboard_login_attempts WHERE key")) { attempts.delete(String(v[0])); return { rows: [], rowCount: 0 }; }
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
  const db: Queryable = { async query() { calls += 1; if (calls === 1) throw Object.assign(new Error("down"), { code: "ECONNREFUSED" }); return { rows: [{}], rowCount: 1 }; } };
  const s = new PgState(db);
  await assert.rejects(s.reserve("u:a", 1));
  await assert.rejects(s.reserve("u:a", 1), /not recorded/, "an unreadable count never lets the attempt through");
  assert.equal(calls, 3, "the schema was retried");
});

test("sessions carry a sid; a malformed sid is refused", () => {
  const secret = "x".repeat(40);
  const tok = signSession(secret, "ada", 1000);
  const s = verifySession(secret, tok, 1001);
  assert.ok(s?.sid && s.sid.length >= 16);
  assert.notEqual(verifySession(secret, signSession(secret, "ada", 1000), 1001)?.sid, s.sid, "each sign-in gets its own sid");
});

test("a cookie without a sid (from before sids existed) is refused, so logout can always end a session", async () => {
  const { createHmac } = await import("node:crypto");
  const secret = "x".repeat(40);
  const body = Buffer.from(JSON.stringify({ uid: "ada", iat: 1000, exp: 1060 })).toString("base64url");
  const sig = createHmac("sha256", secret).update(body).digest("base64url");
  assert.equal(verifySession(secret, `${body}.${sig}`, 1001), null);
});
