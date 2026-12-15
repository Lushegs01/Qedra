import { test } from "node:test";
import assert from "node:assert/strict";
import { base32Decode, base32Encode, codeAt, matchStep, newSecret, otpauthUri, ReplayGuard, STEP_S } from "./totp.ts";

// RFC 6238 appendix B, SHA-1 key "12345678901234567890"; the RFC's 8-digit values, last 6 digits.
const KEY = Buffer.from("12345678901234567890");
const VECTORS: [number, string][] = [
  [59, "287082"], [1111111109, "081804"], [1111111111, "050471"],
  [1234567890, "005924"], [2000000000, "279037"], [20000000000, "353130"],
];

test("totp: RFC 6238 SHA-1 test vectors", () => {
  for (const [t, code] of VECTORS) assert.equal(codeAt(KEY, Math.floor(t / STEP_S)), code, `t=${t}`);
});

test("totp: base32 round-trips and rejects junk", () => {
  assert.equal(base32Encode(KEY), "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ");
  assert.deepEqual(base32Decode("gezd gnbv gy3t qojq gezd gnbv gy3t qojq"), KEY);
  assert.equal(base32Decode("not base32!"), null);
  const s = newSecret();
  assert.equal(base32Decode(s)?.length, 20);
  assert.notEqual(newSecret(), s);
  assert.match(otpauthUri(s, "alice"), /^otpauth:\/\/totp\/QEDRA:alice\?secret=[A-Z2-7]+&issuer=QEDRA/);
});

test("totp: accepts the current step and one step of drift, nothing further", () => {
  const now = 1111111111;
  const step = Math.floor(now / STEP_S);
  assert.equal(matchStep(KEY, codeAt(KEY, step), now), step);
  assert.equal(matchStep(KEY, codeAt(KEY, step - 1), now), step - 1);
  assert.equal(matchStep(KEY, codeAt(KEY, step + 1), now), step + 1);
  assert.equal(matchStep(KEY, codeAt(KEY, step - 2), now), null);
  assert.equal(matchStep(KEY, codeAt(KEY, step + 2), now), null);
  assert.equal(matchStep(KEY, "12345", now), null);
  assert.equal(matchStep(KEY, "abcdef", now), null);
  assert.equal(matchStep(KEY, "", now), null);
});

test("totp: a code is accepted once; an older step after a newer one is refused", () => {
  const g = new ReplayGuard();
  assert.equal(g.use("alice", 100), true);
  assert.equal(g.use("alice", 100), false); // replay
  assert.equal(g.use("alice", 99), false); // older code still inside the drift window
  assert.equal(g.use("bob", 100), true); // per user
  assert.equal(g.use("alice", 101), true);
});
