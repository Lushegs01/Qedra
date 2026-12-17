// POST /auth/signup (form): request a self-service account. It is created "pending" and cannot sign in until an
// administrator approves it and picks its roles. Off unless QEDRA_DASHBOARD_ACCOUNTS_FILE is set.
import { NextRequest, NextResponse } from "next/server";
import { fileUsers, nowS, sameOrigin } from "@/lib/auth";
import { AccountError, SIGNUPS_PER_HOUR, signUp, Window } from "@/lib/accounts";
import { mutate, selfServiceOn } from "@/lib/accounts-store";
import { ConfigError } from "@/lib/session";

const window = new Window(SIGNUPS_PER_HOUR, 3600);

function to(path: string, q: Record<string, string>): NextResponse {
  return new NextResponse(null, { status: 303, headers: { Location: `${path}?${new URLSearchParams(q)}` } });
}

export async function POST(req: NextRequest): Promise<Response> {
  if (!sameOrigin(req)) return NextResponse.json({ detail: "cross-site request refused" }, { status: 403 });
  if (!selfServiceOn()) return to("/login", { error: "signup_off" });
  const form = await req.formData();
  const text = (k: string, max: number) => String(form.get(k) ?? "").slice(0, max);
  const input = { id: text("id", 64), name: text("name", 200), password: text("password", 1024), confirm: text("confirm", 1024) };
  const keep = { id: input.id.trim().toLowerCase(), name: input.name.trim().slice(0, 80) };
  if (!window.take(nowS())) {
    console.warn("qedra-dashboard: sign-up refused: hourly limit reached");
    return to("/signup", { error: "busy", ...keep });
  }
  try {
    const ids = new Set(fileUsers().keys());
    const acct = await mutate((store) => signUp(store, ids, input, nowS()));
    console.info(`qedra-dashboard: sign-up requested for ${JSON.stringify(acct.id)} (pending approval)`);
    return to("/login", { notice: "requested" });
  } catch (e) {
    if (e instanceof AccountError) return to("/signup", { error: e.code, ...keep });
    if (!(e instanceof ConfigError) && !(e as NodeJS.ErrnoException).code) throw e;
    console.error(`qedra-dashboard: sign-up failed: ${(e as Error).message}`);
    return to("/signup", { error: "config", ...keep });
  }
}
