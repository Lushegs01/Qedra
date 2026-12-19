// POST /auth/login (form): check the password and, for a user with a TOTP key, the 6-digit code; then set the
// signed session cookie and redirect back. A wrong password and a wrong code give the same answer.
import { NextRequest, NextResponse } from "next/server";
import { COOKIE, cookieSecure, nowS, safeNext, sameOrigin, users } from "@/lib/auth";
import { find } from "@/lib/accounts";
import { readStore } from "@/lib/accounts-store";
import { ConfigError, SESSION_TTL_S, signSession, totpRequired, verifyPassword } from "@/lib/session";
import { signInState } from "@/lib/signin-state";
import { matchStep } from "@/lib/totp";

function back(next: string, error?: string): NextResponse {
  const q = new URLSearchParams({ next, ...(error ? { error } : {}) });
  return new NextResponse(null, { status: 303, headers: { Location: `/login?${q}` } });
}

export async function POST(req: NextRequest): Promise<Response> {
  if (!sameOrigin(req)) return NextResponse.json({ detail: "cross-site request refused" }, { status: 403 });
  const form = await req.formData();
  const id = String(form.get("id") ?? "").trim().toLowerCase();
  const password = String(form.get("password") ?? "");
  const code = String(form.get("code") ?? "");
  const next = safeNext(form.get("next"));
  const now = nowS();
  const key = `u:${id}`;
  const state = signInState();
  // reserve the attempt before checking anything: concurrent guesses cannot all slip past the limit
  if (!(await state.reserve(key, now))) {
    console.warn(`qedra-dashboard: login locked out for ${JSON.stringify(id)}`);
    return back(next, "locked");
  }
  let token: string;
  try {
    const user = users().get(id);
    // a self-service account that is not active: say so, but only to someone who knows its password
    const waiting = user ? undefined : find(readStore(), id);
    const ok = verifyPassword(password, user?.password ?? waiting?.password);
    if (!ok || !user) {
      if (ok && waiting) {
        console.warn(`qedra-dashboard: login refused for ${JSON.stringify(id)}: account ${waiting.status}`);
        return back(next, waiting.status === "pending" ? "pending" : "disabled");
      }
      console.warn(`qedra-dashboard: failed login for ${JSON.stringify(id)}`);
      return back(next, "invalid");
    }
    if (!user.totpKey && totpRequired(process.env)) {
      // same answer as a wrong password, so this is no oracle for the password; the log tells the operator why
      console.warn(`qedra-dashboard: login refused for ${JSON.stringify(id)}: two-factor code required but no totp_secret set`);
      return back(next, "invalid");
    }
    if (user.totpKey) {
      const step = matchStep(user.totpKey, code, now);
      if (step === null || !(await state.useStep(user.id, step))) {
        console.warn(`qedra-dashboard: failed login for ${JSON.stringify(id)} (two-factor code ${step === null ? "wrong" : "reused"})`);
        return back(next, "invalid");
      }
    }
    token = signSession(process.env.QEDRA_DASHBOARD_SECRET ?? "", user.id, now, SESSION_TTL_S, !!user.selfService);
  } catch (e) {
    if (!(e instanceof ConfigError) && !(e as NodeJS.ErrnoException).code) throw e;
    console.error(`qedra-dashboard: auth configuration error: ${(e as Error).message}`);
    return back(next, "config");
  }
  await state.clear(key);
  console.info(`qedra-dashboard: login ${JSON.stringify(id)}`);
  const res = new NextResponse(null, { status: 303, headers: { Location: next } });
  res.cookies.set(COOKIE, token, { httpOnly: true, sameSite: "strict", secure: cookieSecure(), path: "/", maxAge: SESSION_TTL_S });
  return res;
}
