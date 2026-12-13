// POST /auth/login (form): check the password, set the signed session cookie, redirect back.
import { NextRequest, NextResponse } from "next/server";
import { COOKIE, cookieSecure, nowS, safeNext, sameOrigin, users } from "@/lib/auth";
import { ConfigError, SESSION_TTL_S, signSession, Throttle, verifyPassword } from "@/lib/session";

const throttle = new Throttle();

function back(next: string, error?: string): NextResponse {
  const q = new URLSearchParams({ next, ...(error ? { error } : {}) });
  return new NextResponse(null, { status: 303, headers: { Location: `/login?${q}` } });
}

export async function POST(req: NextRequest): Promise<Response> {
  if (!sameOrigin(req)) return NextResponse.json({ detail: "cross-site request refused" }, { status: 403 });
  const form = await req.formData();
  const id = String(form.get("id") ?? "").trim().toLowerCase();
  const password = String(form.get("password") ?? "");
  const next = safeNext(form.get("next"));
  const now = nowS();
  const key = `u:${id}`;
  if (throttle.blocked(key, now)) {
    console.warn(`qedra-dashboard: login locked out for ${JSON.stringify(id)}`);
    return back(next, "locked");
  }
  let token: string;
  try {
    const user = users().get(id);
    if (!verifyPassword(password, user?.password) || !user) {
      throttle.fail(key, now);
      console.warn(`qedra-dashboard: failed login for ${JSON.stringify(id)}`);
      return back(next, "invalid");
    }
    token = signSession(process.env.QEDRA_DASHBOARD_SECRET ?? "", user.id, now);
  } catch (e) {
    if (!(e instanceof ConfigError) && !(e as NodeJS.ErrnoException).code) throw e;
    console.error(`qedra-dashboard: auth configuration error: ${(e as Error).message}`);
    return back(next, "config");
  }
  throttle.clear(key);
  console.info(`qedra-dashboard: login ${JSON.stringify(id)}`);
  const res = new NextResponse(null, { status: 303, headers: { Location: next } });
  res.cookies.set(COOKIE, token, { httpOnly: true, sameSite: "strict", secure: cookieSecure(), path: "/", maxAge: SESSION_TTL_S });
  return res;
}
