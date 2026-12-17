import { test } from "node:test";
import assert from "node:assert/strict";
import {
  AccountError, activate, activeUsers, completeReset, disable, emptyStore, issueReset, MAX_PENDING, parseStore, remove,
  RESET_TTL_S, resetTarget, serializeStore, signUp, view, Window,
} from "./accounts.ts";
import { ConfigError, verifyPassword } from "./session.ts";

const PW = "correct horse battery";
const none = new Set<string>();
const req = (id: string, extra: Partial<{ name: string; password: string; confirm: string }> = {}) =>
  ({ id, name: "Ada Obi", password: PW, confirm: PW, ...extra });

const code = (fn: () => unknown) => {
  try {
    fn();
  } catch (e) {
    if (e instanceof AccountError) return e.code;
    throw e;
  }
  return "ok";
};

test("sign-up: creates a pending account with no roles, which cannot sign in", () => {
  const s = emptyStore();
  const a = signUp(s, none, req(" Ada.Obi "), 100);
  assert.equal(a.id, "ada.obi");
  assert.equal(a.status, "pending");
  assert.deepEqual(a.roles, []);
  assert.ok(verifyPassword(PW, a.password));
  assert.equal(activeUsers(s, none).size, 0);
});

test("sign-up: refuses bad ids, names and passwords, taken ids and a full queue, without changing the store", () => {
  const s = emptyStore();
  signUp(s, none, req("ada"), 1);
  assert.equal(code(() => signUp(s, none, req("ab"), 1)), "id");
  assert.equal(code(() => signUp(s, none, req("-ada"), 1)), "id");
  assert.equal(code(() => signUp(s, none, req("a/b/c"), 1)), "id");
  assert.equal(code(() => signUp(s, none, req("bola", { name: "  " }), 1)), "name");
  assert.equal(code(() => signUp(s, none, req("bola", { password: "short", confirm: "short" }), 1)), "weak");
  assert.equal(code(() => signUp(s, none, req("bola", { confirm: PW + "x" }), 1)), "mismatch");
  assert.equal(code(() => signUp(s, none, req("ada"), 1)), "taken");
  assert.equal(code(() => signUp(s, new Set(["root"]), req("root"), 1)), "taken"); // the users file wins
  assert.equal(s.accounts.length, 1);
  for (let i = 1; i < MAX_PENDING; i++) signUp(s, none, req(`user${i}`), 1);
  assert.equal(code(() => signUp(s, none, req("onemore"), 1)), "full");
});

test("sign-up: control characters are stripped from names", () => {
  const s = emptyStore();
  assert.equal(signUp(s, none, req("ada", { name: "Ada\u0000\n Obi\u001b" }), 1).name, "Ada Obi");
});

test("approval: only viewer, scanner and policy_editor can be granted, at least one", () => {
  const s = emptyStore();
  signUp(s, none, req("ada"), 1);
  for (const bad of [[], ["approver"], ["admin"], ["auditor"], ["viewer", "admin"], ["root"]])
    assert.equal(code(() => activate(s, "ada", bad, "boss", 2)), "roles", JSON.stringify(bad));
  assert.equal(s.accounts[0].status, "pending");
  activate(s, "ada", ["viewer", "scanner", "viewer"], "boss", 5);
  const u = activeUsers(s, none).get("ada");
  assert.deepEqual(u?.roles, ["viewer", "scanner"]);
  assert.equal(u?.selfService, true);
  assert.equal(u?.since, 5);
  assert.equal(u?.guardTokenEnv, undefined);
  assert.equal(code(() => activate(s, "nobody", ["viewer"], "boss", 5)), "missing");
});

test("the users file wins over a self-service account with the same id", () => {
  const s = emptyStore();
  signUp(s, none, req("amaka"), 1);
  activate(s, "amaka", ["viewer"], "boss", 2);
  assert.equal(activeUsers(s, new Set(["amaka"])).size, 0);
});

test("disable and remove: a disabled account cannot sign in and loses its reset link", () => {
  const s = emptyStore();
  signUp(s, none, req("ada"), 1);
  activate(s, "ada", ["viewer"], "boss", 2);
  const token = issueReset(s, "ada", "boss", 3);
  disable(s, "ada", "boss", 4);
  assert.equal(activeUsers(s, none).size, 0);
  assert.equal(resetTarget(s, token, 5), null);
  assert.equal(s.accounts[0].since, 4);
  remove(s, "ada");
  assert.equal(s.accounts.length, 0);
});

test("reset links: one use, expire, need an active account, end earlier sessions", () => {
  const s = emptyStore();
  signUp(s, none, req("ada"), 1);
  assert.equal(code(() => issueReset(s, "ada", "boss", 2)), "inactive");
  activate(s, "ada", ["viewer"], "boss", 2);
  const token = issueReset(s, "ada", "boss", 10);
  assert.match(token, /^[A-Za-z0-9_-]{43}$/);
  assert.ok(!serializeStore(s).includes(token), "the token itself is never stored");
  assert.equal(resetTarget(s, token, 10 + RESET_TTL_S), null, "expired");
  assert.equal(resetTarget(s, token.slice(0, -1) + (token.endsWith("A") ? "B" : "A"), 11), null, "wrong token");
  assert.equal(code(() => completeReset(s, token, "short", "short", 11)), "weak");
  assert.equal(code(() => completeReset(s, token, PW + "!", PW + "?", 11)), "mismatch");
  assert.equal(resetTarget(s, token, 11)?.id, "ada", "a refused attempt does not spend the link");
  completeReset(s, token, "a brand new password", "a brand new password", 12);
  const a = s.accounts[0];
  assert.ok(verifyPassword("a brand new password", a.password));
  assert.ok(!verifyPassword(PW, a.password));
  assert.equal(a.since, 12);
  assert.equal(code(() => completeReset(s, token, "another new password", "another new password", 13)), "expired", "used");
  // a newer link replaces an older one
  const t1 = issueReset(s, "ada", "boss", 20);
  const t2 = issueReset(s, "ada", "boss", 21);
  assert.equal(resetTarget(s, t1, 22), null);
  assert.equal(resetTarget(s, t2, 22)?.id, "ada");
});

test("store: round-trips, and any malformed entry rejects the whole file", () => {
  const s = emptyStore();
  signUp(s, none, req("ada"), 1);
  activate(s, "ada", ["scanner"], "boss", 2);
  issueReset(s, "ada", "boss", 3);
  assert.deepEqual(parseStore(serializeStore(s)), s);
  assert.deepEqual(parseStore(""), emptyStore());
  const good = JSON.parse(serializeStore(s));
  const bad = (f: (a: Record<string, unknown>) => void) => {
    const c = structuredClone(good);
    f(c.accounts[0]);
    return JSON.stringify(c);
  };
  for (const text of [
    "{", "[]", '{"version": 2, "accounts": []}',
    bad((a) => { a.roles = ["approver"]; }),
    bad((a) => { a.roles = ["admin"]; }),
    bad((a) => { a.roles = []; }),
    bad((a) => { a.status = "root"; }),
    bad((a) => { a.password = "plain"; }),
    bad((a) => { a.id = "../x"; }),
    bad((a) => { a.since = -1; }),
    bad((a) => { a.reset = { hash: "x", exp: 1, by: "b" }; }),
    JSON.stringify({ version: 1, accounts: [good.accounts[0], good.accounts[0]] }),
  ]) assert.throws(() => parseStore(text), ConfigError, text.slice(0, 80));
});

test("admin view never carries password or reset hashes", () => {
  const s = emptyStore();
  signUp(s, none, req("ada"), 1);
  activate(s, "ada", ["viewer"], "boss", 2);
  issueReset(s, "ada", "boss", 3);
  const [v] = view(s, 4);
  assert.equal(v.resetPending, true);
  assert.ok(!("password" in v) && !("reset" in v));
  assert.equal(view(s, 3 + RESET_TTL_S)[0].resetPending, false);
});

test("window: at most `limit` events per window", () => {
  const w = new Window(2, 60);
  assert.equal(w.take(0), true);
  assert.equal(w.take(1), true);
  assert.equal(w.take(2), false);
  assert.equal(w.take(60), true);
});
