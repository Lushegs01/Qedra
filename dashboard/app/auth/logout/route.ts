// POST /auth/logout: clear the cookie and refuse this session on every dashboard instance until it would have expired,
// so a copied cookie stops working too (lib/shared-state.ts).
import { NextRequest, NextResponse } from "next/server";
import { COOKIE, cookieSecure, nowS, sameOrigin } from "@/lib/auth";
import { verifySession } from "@/lib/session";
import { signInState } from "@/lib/signin-state";

export async function POST(req: NextRequest): Promise<Response> {
  if (!sameOrigin(req)) return NextResponse.json({ detail: "cross-site request refused" }, { status: 403 });
  const now = nowS();
  try {
    const s = verifySession(process.env.QEDRA_DASHBOARD_SECRET ?? "", req.cookies.get(COOKIE)?.value, now);
    if (s?.sid) await signInState().revoke(s.sid, s.exp, now);
  } catch (e) {
    // still clear the cookie; the operator learns from the log that the session could not be refused server-side
    console.error(`qedra-dashboard: sign-out could not record the session: ${(e as Error).message}`);
  }
  const res = new NextResponse(null, { status: 303, headers: { Location: "/login" } });
  res.cookies.set(COOKIE, "", { httpOnly: true, sameSite: "strict", secure: cookieSecure(), path: "/", maxAge: 0 });
  return res;
}
