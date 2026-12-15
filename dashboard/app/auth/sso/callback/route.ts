// GET /auth/sso/callback?code=...&state=...: the provider's answer. Check state against the signed flow cookie,
// exchange the code (with the PKCE verifier), verify the ID token, map it to a dashboard user from the users file,
// then start the same session as a password sign-in. Any failure: back to the login page, nothing signed in.
import { NextRequest, NextResponse } from "next/server";
import { COOKIE, cookieSecure, FLOW_COOKIE, nowS, sso, users } from "@/lib/auth";
import {
  discover, emailVerified, exchangeCode, providerKeys, sameText, SsoError, verifyFlow, verifyIdToken,
} from "@/lib/oidc";
import { checkSecret, ConfigError, SESSION_TTL_S, signSession, ssoUser } from "@/lib/session";

function toLogin(error: string): NextResponse {
  const res = new NextResponse(null, { status: 303, headers: { Location: `/login?error=${error}` } });
  res.cookies.set(FLOW_COOKIE, "", { path: "/auth/sso", maxAge: 0 });
  return res;
}

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

export async function GET(req: NextRequest): Promise<Response> {
  const cfg = sso();
  if (!cfg) return toLogin("sso_off");
  const q = req.nextUrl.searchParams;
  if (q.get("error")) {
    console.warn(`qedra-dashboard: SSO refused by the provider: ${JSON.stringify(q.get("error")?.slice(0, 100))}`);
    return toLogin("sso_failed");
  }
  const now = nowS();
  let uid: string;
  let next: string;
  try {
    const secret = checkSecret(process.env.QEDRA_DASHBOARD_SECRET);
    const flow = verifyFlow(secret, req.cookies.get(FLOW_COOKIE)?.value, now);
    const state = q.get("state") ?? "";
    const code = q.get("code") ?? "";
    if (!flow || !state || !sameText(state, flow.state) || !code) {
      console.warn("qedra-dashboard: SSO callback refused: missing, expired or mismatched state");
      return toLogin("sso_failed");
    }
    const meta = await discover(cfg, now);
    const idToken = await exchangeCode(cfg, meta, code, flow.verifier);
    const want = { issuer: cfg.issuer, clientId: cfg.clientId, nonce: flow.nonce, nowS: now, requireMfa: cfg.requireMfa };
    let claims;
    try {
      claims = verifyIdToken(idToken, await providerKeys(meta.jwks_uri, now), want);
    } catch (e) {
      if (!(e instanceof SsoError) || !e.message.startsWith("no provider key")) throw e;
      claims = verifyIdToken(idToken, await providerKeys(meta.jwks_uri, now, true), want); // keys rotated
    }
    const user = ssoUser(users(), claims.sub, emailVerified(claims) ? claims.email : undefined);
    if (!user) {
      console.warn(`qedra-dashboard: SSO identity is not a dashboard user (sub ${JSON.stringify(claims.sub.slice(0, 80))})`);
      return toLogin("sso_unknown");
    }
    uid = user.id;
    next = flow.next;
  } catch (e) {
    if (!(e instanceof SsoError) && !(e instanceof ConfigError) && !(e instanceof TypeError)
        && !(e as NodeJS.ErrnoException).code) throw e;
    console.warn(`qedra-dashboard: SSO sign-in failed: ${(e as Error).message}`);
    return toLogin("sso_failed");
  }
  console.info(`qedra-dashboard: login ${JSON.stringify(uid)} (sso)`);
  // The session cookie is SameSite=Strict. This response arrives from a cross-site redirect, so a 303 to the
  // dashboard would be treated as cross-site too and the browser would not send the new cookie. A page that
  // navigates itself makes the next request same-site.
  const target = esc(next);
  const res = new NextResponse(
    `<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=${target}"><title>Signed in</title><a href="${target}">Continue</a>`,
    { status: 200, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer" } },
  );
  res.cookies.set(COOKIE, signSession(process.env.QEDRA_DASHBOARD_SECRET ?? "", uid, now), {
    httpOnly: true, sameSite: "strict", secure: cookieSecure(), path: "/", maxAge: SESSION_TTL_S,
  });
  res.cookies.set(FLOW_COOKIE, "", { path: "/auth/sso", maxAge: 0 });
  return res;
}
