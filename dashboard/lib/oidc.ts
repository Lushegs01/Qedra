// Single sign-on with OpenID Connect (authorization code flow with PKCE, confidential client), for identity
// providers such as Microsoft Entra ID, Google Workspace, Okta or Keycloak. Pure functions and a fetch-based
// discovery/JWKS client with no dependencies beyond node:crypto; app/auth/sso/* wires them to routes.
//
// What the provider decides: who the person is (and, with requireMfa, that they used a second factor).
// What QEDRA decides: whether that identity is a dashboard user and which roles it has. The users file maps a
// provider subject (or verified email) to a user; nobody is created automatically.
import { createHash, createHmac, createPublicKey, randomBytes, timingSafeEqual, verify, type webcrypto } from "node:crypto";

type JsonWebKey = webcrypto.JsonWebKey & { kid?: string; alg?: string; use?: string };

export class SsoError extends Error {}

export type OidcConfig = {
  issuer: string;
  clientId: string;
  clientSecret: string;
  redirectUri: string;
  scopes: string;
  /** Require the ID token's "amr" claim to show a second factor (the provider must report it). */
  requireMfa: boolean;
  /** Text on the sign-in button. */
  label: string;
};

const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** https only, except a loopback address (for local testing). */
export function checkUrl(value: string, what: string): URL {
  let u: URL;
  try {
    u = new URL(value);
  } catch {
    throw new SsoError(`${what} is not a URL`);
  }
  if (u.protocol !== "https:" && !(u.protocol === "http:" && LOOPBACK.has(u.hostname)))
    throw new SsoError(`${what} must use https`);
  return u;
}

/** The SSO configuration from the environment, or null when SSO is not configured. A partial one is an error. */
export function configFromEnv(env: Record<string, string | undefined>): OidcConfig | null {
  const k = (n: string) => env[`QEDRA_DASHBOARD_OIDC_${n}`]?.trim() ?? "";
  const issuer = k("ISSUER");
  const fields = { issuer, clientId: k("CLIENT_ID"), clientSecret: k("CLIENT_SECRET"), redirectUri: k("REDIRECT_URI") };
  if (Object.values(fields).every((v) => !v)) return null;
  for (const [name, v] of Object.entries(fields)) if (!v) throw new SsoError(`SSO is partly configured: ${name} is missing`);
  checkUrl(issuer, "QEDRA_DASHBOARD_OIDC_ISSUER");
  checkUrl(fields.redirectUri, "QEDRA_DASHBOARD_OIDC_REDIRECT_URI");
  const scopes = k("SCOPES") || "openid email profile";
  if (!scopes.split(/\s+/).includes("openid")) throw new SsoError("QEDRA_DASHBOARD_OIDC_SCOPES must include openid");
  return { ...fields, issuer: issuer.replace(/\/+$/, ""), scopes, requireMfa: k("REQUIRE_MFA") === "1",
           label: k("LABEL") || "single sign-on" };
}

// ---- PKCE and the signed flow cookie --------------------------------------------------------------------------

export function pkce(): { verifier: string; challenge: string } {
  const verifier = randomBytes(32).toString("base64url");
  return { verifier, challenge: createHash("sha256").update(verifier).digest("base64url") };
}

export const FLOW_TTL_S = 10 * 60;

export type Flow = { state: string; nonce: string; verifier: string; next: string; exp: number };

function mac(secret: string, body: string): string {
  return createHmac("sha256", secret).update(`oidc-flow.${body}`).digest("base64url");
}

export function newFlow(next: string, nowS: number): Flow {
  const r = () => randomBytes(24).toString("base64url");
  return { state: r(), nonce: r(), verifier: pkce().verifier, next, exp: nowS + FLOW_TTL_S };
}

export function signFlow(secret: string, f: Flow): string {
  const body = Buffer.from(JSON.stringify(f)).toString("base64url");
  return `${body}.${mac(secret, body)}`;
}

/** The flow, or null if the cookie is missing, forged or expired. */
export function verifyFlow(secret: string, token: string | undefined, nowS: number): Flow | null {
  if (!token) return null;
  const [body, sig, extra] = token.split(".");
  if (!body || !sig || extra !== undefined) return null;
  const want = Buffer.from(mac(secret, body), "base64url");
  const got = Buffer.from(sig, "base64url");
  if (got.length !== want.length || !timingSafeEqual(got, want)) return null;
  try {
    const f = JSON.parse(Buffer.from(body, "base64url").toString("utf8")) as Flow;
    if (typeof f.state !== "string" || typeof f.nonce !== "string" || typeof f.verifier !== "string") return null;
    if (typeof f.next !== "string" || !Number.isInteger(f.exp) || nowS >= f.exp) return null;
    return f;
  } catch {
    return null;
  }
}

export function sameText(a: string, b: string): boolean {
  const x = Buffer.from(a);
  const y = Buffer.from(b);
  return x.length === y.length && timingSafeEqual(x, y);
}

export function authorizeUrl(cfg: OidcConfig, endpoint: string, f: Flow): string {
  const u = checkUrl(endpoint, "authorization_endpoint");
  const challenge = createHash("sha256").update(f.verifier).digest("base64url");
  for (const [k, v] of Object.entries({
    response_type: "code", client_id: cfg.clientId, redirect_uri: cfg.redirectUri, scope: cfg.scopes,
    state: f.state, nonce: f.nonce, code_challenge: challenge, code_challenge_method: "S256",
  })) u.searchParams.set(k, v);
  return u.toString();
}

// ---- discovery and keys ---------------------------------------------------------------------------------------

export type Metadata = { issuer: string; authorization_endpoint: string; token_endpoint: string; jwks_uri: string };

type Fetch = typeof fetch;
const CACHE_S = 10 * 60;
let metaCache: { issuer: string; at: number; meta: Metadata } | null = null;
let keyCache: { uri: string; at: number; keys: JsonWebKey[] } | null = null;

export async function discover(cfg: OidcConfig, nowS: number, f: Fetch = fetch): Promise<Metadata> {
  if (metaCache?.issuer === cfg.issuer && nowS - metaCache.at < CACHE_S) return metaCache.meta;
  const r = await f(`${cfg.issuer}/.well-known/openid-configuration`, { signal: AbortSignal.timeout(10_000) });
  if (!r.ok) throw new SsoError(`provider discovery failed: HTTP ${r.status}`);
  const m = (await r.json()) as Metadata;
  // the issuer the provider names must be the one configured (OIDC Discovery 4.3)
  if (typeof m.issuer !== "string" || m.issuer.replace(/\/+$/, "") !== cfg.issuer)
    throw new SsoError("provider discovery: issuer does not match the configured issuer");
  for (const k of ["authorization_endpoint", "token_endpoint", "jwks_uri"] as const) checkUrl(m[k], k);
  metaCache = { issuer: cfg.issuer, at: nowS, meta: m };
  return m;
}

export async function providerKeys(uri: string, nowS: number, refresh = false, f: Fetch = fetch): Promise<JsonWebKey[]> {
  if (!refresh && keyCache?.uri === uri && nowS - keyCache.at < CACHE_S) return keyCache.keys;
  const r = await f(uri, { signal: AbortSignal.timeout(10_000) });
  if (!r.ok) throw new SsoError(`provider keys: HTTP ${r.status}`);
  const keys = ((await r.json()) as { keys?: JsonWebKey[] }).keys;
  if (!Array.isArray(keys)) throw new SsoError("provider keys: no keys");
  keyCache = { uri, at: nowS, keys };
  return keys;
}

export function resetCaches(): void {
  metaCache = null;
  keyCache = null;
}

// ---- ID token -------------------------------------------------------------------------------------------------

export type Claims = {
  iss: string; sub: string; aud: string | string[]; exp: number; iat: number; nonce?: string; azp?: string;
  email?: string; email_verified?: boolean | string; name?: string; amr?: string[];
};

const ALGS: Record<string, { hash: string; ec?: boolean }> = {
  RS256: { hash: "sha256" }, RS384: { hash: "sha384" }, RS512: { hash: "sha512" },
  ES256: { hash: "sha256", ec: true }, ES384: { hash: "sha384", ec: true },
};
export const SKEW_S = 60;
/** "amr" values that show a second factor (RFC 8176), including what common providers send. */
const SECOND_FACTOR = new Set(["mfa", "otp", "hwk", "swk", "fpt", "face", "sms", "tel", "sc", "rba", "ngcmfa"]);

export type Expect = { issuer: string; clientId: string; nonce: string; nowS: number; requireMfa: boolean };

/** The verified claims, or an SsoError. Signature (asymmetric algorithms only), issuer, audience, time, nonce. */
export function verifyIdToken(jwt: string, keys: JsonWebKey[], want: Expect): Claims {
  const parts = jwt.split(".");
  if (parts.length !== 3) throw new SsoError("ID token is not a JWT");
  let header: { alg?: string; kid?: string };
  let claims: Claims;
  try {
    header = JSON.parse(Buffer.from(parts[0], "base64url").toString("utf8"));
    claims = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
  } catch {
    throw new SsoError("ID token is not valid JSON");
  }
  const alg = ALGS[header.alg ?? ""];
  if (!alg) throw new SsoError(`ID token algorithm ${String(header.alg)} is not accepted`);
  const candidates = keys.filter((k) => (header.kid === undefined || (k as { kid?: string }).kid === header.kid)
    && (k as { use?: string }).use !== "enc" && (alg.ec ? k.kty === "EC" : k.kty === "RSA"));
  if (candidates.length === 0) throw new SsoError("no provider key matches the ID token");
  const data = Buffer.from(`${parts[0]}.${parts[1]}`);
  const sig = Buffer.from(parts[2], "base64url");
  const ok = candidates.some((jwk) => {
    try {
      const key = createPublicKey({ key: jwk, format: "jwk" });
      return verify(alg.hash, data, alg.ec ? { key, dsaEncoding: "ieee-p1363" } : key, sig);
    } catch {
      return false;
    }
  });
  if (!ok) throw new SsoError("ID token signature does not verify");
  if (typeof claims.iss !== "string" || claims.iss.replace(/\/+$/, "") !== want.issuer) throw new SsoError("ID token issuer is wrong");
  const aud = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  if (!aud.includes(want.clientId)) throw new SsoError("ID token is not for this client");
  if (aud.length > 1 && claims.azp !== want.clientId) throw new SsoError("ID token azp is not this client");
  if (!Number.isFinite(claims.exp) || want.nowS > claims.exp + SKEW_S) throw new SsoError("ID token has expired");
  if (!Number.isFinite(claims.iat) || claims.iat > want.nowS + SKEW_S) throw new SsoError("ID token is from the future");
  if (typeof claims.nonce !== "string" || !sameText(claims.nonce, want.nonce)) throw new SsoError("ID token nonce does not match");
  if (typeof claims.sub !== "string" || !claims.sub) throw new SsoError("ID token has no subject");
  if (want.requireMfa && !(claims.amr ?? []).some((m) => SECOND_FACTOR.has(String(m).toLowerCase())))
    throw new SsoError("the provider did not report a second factor (amr)");
  return claims;
}

export function emailVerified(c: Claims): boolean {
  return c.email_verified === true || c.email_verified === "true";
}

/** Exchange the code for tokens (client_secret_post, with the PKCE verifier); returns the ID token. */
export async function exchangeCode(cfg: OidcConfig, meta: Metadata, code: string, verifier: string, f: Fetch = fetch): Promise<string> {
  const body = new URLSearchParams({
    grant_type: "authorization_code", code, redirect_uri: cfg.redirectUri, client_id: cfg.clientId,
    client_secret: cfg.clientSecret, code_verifier: verifier,
  });
  const r = await f(meta.token_endpoint, {
    method: "POST", body, signal: AbortSignal.timeout(10_000),
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
  });
  if (!r.ok) throw new SsoError(`token exchange failed: HTTP ${r.status}`);
  const j = (await r.json()) as { id_token?: unknown };
  if (typeof j.id_token !== "string") throw new SsoError("token response has no id_token");
  return j.id_token;
}
