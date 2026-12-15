import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash, generateKeyPairSync, sign, type KeyObject } from "node:crypto";
import {
  authorizeUrl, checkUrl, configFromEnv, discover, emailVerified, exchangeCode, newFlow, type OidcConfig, providerKeys,
  resetCaches, signFlow, SsoError, verifyFlow, verifyIdToken,
} from "./oidc.ts";

const ISS = "https://idp.example.com";
const CLIENT = "qedra-dashboard";
const NOW = 1_800_000_000;
const SECRET = "s".repeat(32);

const rsa = generateKeyPairSync("rsa", { modulusLength: 2048 });
const ec = generateKeyPairSync("ec", { namedCurve: "P-256" });
const other = generateKeyPairSync("rsa", { modulusLength: 2048 });
const jwk = (k: KeyObject, kid: string) => ({ ...k.export({ format: "jwk" }), kid, use: "sig" });
const KEYS = [jwk(rsa.publicKey, "r1"), jwk(ec.publicKey, "e1")];

const b64 = (o: unknown) => Buffer.from(JSON.stringify(o)).toString("base64url");
function jwt(claims: Record<string, unknown>, opts: { alg?: string; kid?: string; key?: KeyObject } = {}): string {
  const alg = opts.alg ?? "RS256";
  const head = `${b64({ alg, kid: opts.kid ?? (alg.startsWith("ES") ? "e1" : "r1"), typ: "JWT" })}.${b64(claims)}`;
  const key = opts.key ?? (alg.startsWith("ES") ? ec.privateKey : rsa.privateKey);
  const sig = alg === "none" ? Buffer.alloc(0)
    : sign("sha256", Buffer.from(head), alg.startsWith("ES") ? { key, dsaEncoding: "ieee-p1363" } : key);
  return `${head}.${sig.toString("base64url")}`;
}
const good = { iss: ISS, aud: CLIENT, sub: "u-123", nonce: "n1", iat: NOW - 5, exp: NOW + 300, email: "Ada@Example.com", email_verified: true };
const want = { issuer: ISS, clientId: CLIENT, nonce: "n1", nowS: NOW, requireMfa: false };

test("oidc: a well-formed RS256 and ES256 ID token verifies", () => {
  assert.equal(verifyIdToken(jwt(good), KEYS, want).sub, "u-123");
  assert.equal(verifyIdToken(jwt(good, { alg: "ES256" }), KEYS, want).sub, "u-123");
});

test("oidc: every claim and signature check refuses", () => {
  const bad: [string, string][] = [
    ["alg none", jwt(good, { alg: "none" })],
    ["HS256", `${b64({ alg: "HS256", kid: "r1" })}.${b64(good)}.AAAA`],
    ["wrong key", jwt(good, { key: other.privateKey })],
    ["unknown kid", jwt(good, { kid: "r9" })],
    ["tampered payload", (() => { const p = jwt(good).split("."); p[1] = b64({ ...good, sub: "admin" }); return p.join("."); })()],
    ["issuer", jwt({ ...good, iss: "https://evil.example.com" })],
    ["audience", jwt({ ...good, aud: "someone-else" })],
    ["azp with several audiences", jwt({ ...good, aud: [CLIENT, "x"], azp: "x" })],
    ["expired", jwt({ ...good, exp: NOW - 61 })],
    ["from the future", jwt({ ...good, iat: NOW + 120 })],
    ["nonce", jwt({ ...good, nonce: "n2" })],
    ["no subject", jwt({ ...good, sub: "" })],
    ["not a JWT", "abc.def"],
  ];
  for (const [name, token] of bad) assert.throws(() => verifyIdToken(token, KEYS, want), SsoError, name);
  // inside the 60 s skew is still fine
  assert.equal(verifyIdToken(jwt({ ...good, exp: NOW - 30 }), KEYS, want).sub, "u-123");
});

test("oidc: requireMfa needs a second-factor amr value", () => {
  const mfa = { ...want, requireMfa: true };
  assert.throws(() => verifyIdToken(jwt(good), KEYS, mfa), /second factor/);
  assert.throws(() => verifyIdToken(jwt({ ...good, amr: ["pwd"] }), KEYS, mfa), /second factor/);
  assert.equal(verifyIdToken(jwt({ ...good, amr: ["pwd", "mfa"] }), KEYS, mfa).sub, "u-123");
  assert.equal(verifyIdToken(jwt({ ...good, amr: ["otp"] }), KEYS, mfa).sub, "u-123");
});

test("oidc: email counts only when the provider says it is verified", () => {
  assert.equal(emailVerified(verifyIdToken(jwt(good), KEYS, want)), true);
  assert.equal(emailVerified(verifyIdToken(jwt({ ...good, email_verified: false }), KEYS, want)), false);
  assert.equal(emailVerified(verifyIdToken(jwt({ ...good, email_verified: undefined }), KEYS, want)), false);
});

test("oidc: configuration from the environment", () => {
  assert.equal(configFromEnv({}), null);
  const env = {
    QEDRA_DASHBOARD_OIDC_ISSUER: ISS + "/", QEDRA_DASHBOARD_OIDC_CLIENT_ID: CLIENT,
    QEDRA_DASHBOARD_OIDC_CLIENT_SECRET: "x", QEDRA_DASHBOARD_OIDC_REDIRECT_URI: "https://qedra.example.com/auth/sso/callback",
  };
  const cfg = configFromEnv(env)!;
  assert.equal(cfg.issuer, ISS);
  assert.equal(cfg.requireMfa, false);
  assert.equal(configFromEnv({ ...env, QEDRA_DASHBOARD_OIDC_REQUIRE_MFA: "1" })!.requireMfa, true);
  assert.throws(() => configFromEnv({ QEDRA_DASHBOARD_OIDC_ISSUER: ISS }), SsoError); // partial
  assert.throws(() => configFromEnv({ ...env, QEDRA_DASHBOARD_OIDC_ISSUER: "http://idp.example.com" }), SsoError);
  assert.throws(() => configFromEnv({ ...env, QEDRA_DASHBOARD_OIDC_SCOPES: "email profile" }), SsoError);
  assert.equal(checkUrl("http://127.0.0.1:9000/x", "test").port, "9000"); // loopback http allowed for local testing
});

test("oidc: the signed flow cookie round-trips, and is refused when altered, expired or under another secret", () => {
  const f = newFlow("/scans", NOW);
  const token = signFlow(SECRET, f);
  assert.deepEqual(verifyFlow(SECRET, token, NOW), f);
  assert.equal(verifyFlow("t".repeat(32), token, NOW), null);
  assert.equal(verifyFlow(SECRET, token, f.exp + 1), null);
  assert.equal(verifyFlow(SECRET, token.slice(0, -2) + "AA", NOW), null);
  assert.equal(verifyFlow(SECRET, undefined, NOW), null);
  assert.notEqual(newFlow("/", NOW).state, f.state);
});

test("oidc: the authorize URL carries state, nonce and an S256 PKCE challenge", () => {
  const cfg: OidcConfig = configFromEnv({
    QEDRA_DASHBOARD_OIDC_ISSUER: ISS, QEDRA_DASHBOARD_OIDC_CLIENT_ID: CLIENT,
    QEDRA_DASHBOARD_OIDC_CLIENT_SECRET: "x", QEDRA_DASHBOARD_OIDC_REDIRECT_URI: "https://qedra.example.com/auth/sso/callback",
  })!;
  const f = newFlow("/", NOW);
  const u = new URL(authorizeUrl(cfg, `${ISS}/authorize`, f));
  assert.equal(u.searchParams.get("response_type"), "code");
  assert.equal(u.searchParams.get("state"), f.state);
  assert.equal(u.searchParams.get("nonce"), f.nonce);
  assert.equal(u.searchParams.get("code_challenge_method"), "S256");
  assert.equal(u.searchParams.get("code_challenge"), createHash("sha256").update(f.verifier).digest("base64url"));
  assert.equal(u.searchParams.get("scope"), "openid email profile");
});

test("oidc: discovery checks the issuer; keys and code exchange go through the given fetch", async () => {
  resetCaches();
  const cfg = configFromEnv({
    QEDRA_DASHBOARD_OIDC_ISSUER: ISS, QEDRA_DASHBOARD_OIDC_CLIENT_ID: CLIENT,
    QEDRA_DASHBOARD_OIDC_CLIENT_SECRET: "sec", QEDRA_DASHBOARD_OIDC_REDIRECT_URI: "https://qedra.example.com/auth/sso/callback",
  })!;
  const meta = { issuer: ISS, authorization_endpoint: `${ISS}/authorize`, token_endpoint: `${ISS}/token`, jwks_uri: `${ISS}/jwks` };
  const seen: { url: string; body?: string }[] = [];
  const f = (async (url: string | URL, init?: RequestInit) => {
    seen.push({ url: String(url), body: init?.body ? String(init.body) : undefined });
    const u = String(url);
    if (u.endsWith("/.well-known/openid-configuration")) return Response.json(meta);
    if (u.endsWith("/jwks")) return Response.json({ keys: KEYS });
    if (u.endsWith("/token")) return Response.json({ id_token: "a.b.c", token_type: "Bearer" });
    return new Response("no", { status: 404 });
  }) as typeof fetch;
  assert.deepEqual(await discover(cfg, NOW, f), meta);
  assert.equal((await providerKeys(meta.jwks_uri, NOW, false, f)).length, 2);
  assert.equal(await exchangeCode(cfg, meta, "the-code", "the-verifier", f), "a.b.c");
  const body = new URLSearchParams(seen.at(-1)!.body);
  assert.equal(body.get("grant_type"), "authorization_code");
  assert.equal(body.get("code_verifier"), "the-verifier");
  assert.equal(body.get("redirect_uri"), "https://qedra.example.com/auth/sso/callback");

  resetCaches();
  const liar = (async () => Response.json({ ...meta, issuer: "https://evil.example.com" })) as typeof fetch;
  await assert.rejects(discover(cfg, NOW, liar), SsoError);
});
