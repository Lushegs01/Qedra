// GET /auth/sso/start?next=/path: send the browser to the identity provider (authorization code flow with PKCE).
// state, nonce and the PKCE verifier travel in a signed, 10-minute, HttpOnly cookie that only /auth/sso/* sees.
import { NextRequest, NextResponse } from "next/server";
import { cookieSecure, FLOW_COOKIE, nowS, safeNext, sso } from "@/lib/auth";
import { authorizeUrl, discover, FLOW_TTL_S, newFlow, signFlow, SsoError } from "@/lib/oidc";
import { checkSecret, ConfigError } from "@/lib/session";

const toLogin = (error: string) => new NextResponse(null, { status: 303, headers: { Location: `/login?error=${error}` } });

export async function GET(req: NextRequest): Promise<Response> {
  const cfg = sso();
  if (!cfg) return toLogin("sso_off");
  const now = nowS();
  try {
    const secret = checkSecret(process.env.QEDRA_DASHBOARD_SECRET);
    const meta = await discover(cfg, now);
    const flow = newFlow(safeNext(req.nextUrl.searchParams.get("next")), now);
    const res = new NextResponse(null, { status: 303, headers: { Location: authorizeUrl(cfg, meta.authorization_endpoint, flow) } });
    // Lax, not Strict: the provider sends the browser back with a top-level cross-site GET, which Lax allows
    res.cookies.set(FLOW_COOKIE, signFlow(secret, flow), {
      httpOnly: true, sameSite: "lax", secure: cookieSecure(), path: "/auth/sso", maxAge: FLOW_TTL_S,
    });
    return res;
  } catch (e) {
    if (!(e instanceof SsoError) && !(e instanceof ConfigError) && !(e instanceof TypeError)) throw e;
    console.error(`qedra-dashboard: SSO start failed: ${(e as Error).message}`);
    return toLogin("sso_failed");
  }
}
