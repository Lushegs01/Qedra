import { test } from "node:test";
import assert from "node:assert/strict";
import {
  ConfigError, hashPassword, LOCKOUT_S, MAX_FAILURES, parseUsers, SESSION_TTL_S, signSession, Throttle, verifyPassword, verifySession,
} from "./session.ts";

const SECRET = "s".repeat(32);
const HASH = hashPassword("correct horse battery");

const file = (users: unknown[]) => JSON.stringify({ users });

test("passwords: right one verifies, wrong one and unknown user do not", () => {
  assert.equal(verifyPassword("correct horse battery", HASH), true);
  assert.equal(verifyPassword("correct horse batterz", HASH), false);
  assert.equal(verifyPassword("correct horse battery", undefined), false); // unknown user: dummy hash, still false
  assert.throws(() => hashPassword("short"), ConfigError);
});

test("passwords: weak scrypt parameters are refused even if the hash matches", () => {
  const weak = HASH.replace(/^scrypt\$\d+\$/, "scrypt$1024$");
  assert.equal(verifyPassword("correct horse battery", weak), false);
  assert.throws(() => parseUsers(file([{ id: "a", password: weak, roles: ["viewer"] }])), ConfigError);
});

test("sessions: valid, expired, forged, tampered, wrong secret, over-long", () => {
  const t = signSession(SECRET, "amaka", 1000);
  assert.deepEqual(verifySession(SECRET, t, 1001), { uid: "amaka", iat: 1000, exp: 1000 + SESSION_TTL_S });
  assert.equal(verifySession(SECRET, t, 1000 + SESSION_TTL_S), null);
  assert.equal(verifySession("x".repeat(32), t, 1001), null);
  const [body, sig] = t.split(".");
  const evil = Buffer.from(JSON.stringify({ uid: "admin", iat: 1000, exp: 1000 + SESSION_TTL_S })).toString("base64url");
  assert.equal(verifySession(SECRET, `${evil}.${sig}`, 1001), null);
  assert.equal(verifySession(SECRET, `${body}.`, 1001), null);
  assert.equal(verifySession(SECRET, `${body}.${sig}.x`, 1001), null);
  assert.equal(verifySession(SECRET, undefined, 1001), null);
  assert.equal(verifySession(SECRET, signSession(SECRET, "a", 1000, SESSION_TTL_S * 10), 1001), null);
  assert.throws(() => signSession("short", "a", 1), ConfigError);
  assert.throws(() => verifySession("", t, 1001), ConfigError);
});

test("users file: valid entries parse; any bad entry rejects the whole file", () => {
  const u = parseUsers(file([{ id: "amaka", name: "Amaka", password: HASH, roles: ["approver", "approver"], guard_token_env: "QEDRA_GUARD_TOKEN_AMAKA" }]));
  assert.deepEqual(u.get("amaka")?.roles, ["approver"]);
  assert.equal(u.get("amaka")?.guardTokenEnv, "QEDRA_GUARD_TOKEN_AMAKA");
  for (const bad of [
    [{ id: "a", password: HASH, roles: ["root"] }],
    [{ id: "a", password: HASH, roles: [] }],
    [{ id: "a", password: "plaintext-password", roles: ["viewer"] }],
    [{ id: "A B", password: HASH, roles: ["viewer"] }],
    [{ id: "a", password: HASH, roles: ["viewer"], guard_token_env: "tok-123" }],
    [{ id: "a", password: HASH, roles: ["viewer"] }, { id: "a", password: HASH, roles: ["viewer"] }],
  ]) assert.throws(() => parseUsers(file(bad)), ConfigError, JSON.stringify(bad));
  assert.throws(() => parseUsers("{"), ConfigError);
  assert.throws(() => parseUsers("[]"), ConfigError);
});

test("throttle: locks after MAX_FAILURES within the window, unlocks after it", () => {
  const th = new Throttle();
  for (let i = 0; i < MAX_FAILURES; i++) {
    assert.equal(th.blocked("u:a", 100 + i), false);
    th.fail("u:a", 100 + i);
  }
  assert.equal(th.blocked("u:a", 110), true);
  assert.equal(th.blocked("u:b", 110), false);
  assert.equal(th.blocked("u:a", 100 + MAX_FAILURES - 1 + LOCKOUT_S), false);
});
