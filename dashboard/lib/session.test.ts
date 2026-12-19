import { createHmac } from "node:crypto";
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  ConfigError, hashPassword, sessionFits, LOCKOUT_S, MAX_FAILURES, parseUsers, SESSION_TTL_S, signSession, Throttle, verifyPassword, verifySession,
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
  const { sid, ...rest } = verifySession(SECRET, t, 1001) ?? {};
  assert.deepEqual(rest, { uid: "amaka", iat: 1000, exp: 1000 + SESSION_TTL_S });
  assert.match(String(sid), /^[A-Za-z0-9_-]{22}$/);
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

test("users file: SSO-only users, TOTP secrets and duplicate SSO mappings", async () => {
  const { ssoUser } = await import("./session.ts");
  const users = parseUsers(file([
    { id: "ada", roles: ["approver"], password: HASH, totp_secret: "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ" },
    { id: "bob", roles: ["viewer"], sso_subject: "sub-bob" },
    { id: "cy", roles: ["scanner"], sso_email: "Cy@Example.com" },
  ]));
  assert.equal(users.get("ada")?.totpKey?.length, 20);
  assert.equal(ssoUser(users, "sub-bob", undefined)?.id, "bob");
  assert.equal(ssoUser(users, "sub-x", "cy@example.com")?.id, "cy");
  assert.equal(ssoUser(users, "sub-x", undefined), null); // email only when the caller passes a verified one
  assert.equal(ssoUser(users, "sub-x", "nobody@example.com"), null);
  // no password and no SSO mapping: nobody could ever sign in, so it is a configuration error
  assert.throws(() => parseUsers(file([{ id: "z", roles: ["viewer"] }])), ConfigError);
  // TOTP without a password makes no sense (SSO users get their second factor from the provider)
  assert.throws(() => parseUsers(file([{ id: "z", roles: ["viewer"], sso_subject: "s", totp_secret: "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ" }])), ConfigError);
  assert.throws(() => parseUsers(file([{ id: "z", roles: ["viewer"], password: HASH, totp_secret: "GEZDGNBV" }])), ConfigError); // < 128 bits
  assert.throws(() => parseUsers(file([{ id: "z", roles: ["viewer"], password: HASH, totp_secret: "not base32!" }])), ConfigError);
  assert.throws(() => parseUsers(file([
    { id: "a", roles: ["viewer"], sso_subject: "s" }, { id: "b", roles: ["viewer"], sso_subject: "s" },
  ])), ConfigError);
  assert.throws(() => parseUsers(file([
    { id: "a", roles: ["viewer"], sso_email: "x@example.com" }, { id: "b", roles: ["viewer"], sso_email: "X@example.com" },
  ])), ConfigError);
});

test("sessions: a self-service session is marked, and a forged source is refused", () => {
  const self = signSession(SECRET, "ada", 1000, SESSION_TTL_S, true);
  assert.equal(verifySession(SECRET, self, 1001)?.src, "self");
  assert.equal(verifySession(SECRET, signSession(SECRET, "ada", 1000), 1001)?.src, undefined);
  const body = Buffer.from(JSON.stringify({ uid: "ada", iat: 1000, exp: 1000 + 60, src: "file" })).toString("base64url");
  const sig = createHmac("sha256", SECRET).update(body).digest("base64url");
  assert.equal(verifySession(SECRET, `${body}.${sig}`, 1001), null);
});

test("sessions count only for an account from the same source, issued after its cut-off", () => {
  const file = { selfService: undefined, since: undefined };
  const self = { selfService: true, since: 500 };
  const s = (src?: "self", iat = 1000) => ({ uid: "ada", iat, exp: iat + 60, sid: "sid-aaaaaaaaaaaaaaaa", ...(src ? { src } : {}) });
  assert.equal(sessionFits(s("self"), self), true);
  assert.equal(sessionFits(s(), file), true);
  // a self-service session must not turn into a users-file session when that id is added to the users file
  assert.equal(sessionFits(s("self"), file), false);
  assert.equal(sessionFits(s(), self), false);
  assert.equal(sessionFits(s("self", 400), self), false); // issued before approval, role change, disable or reset
});
