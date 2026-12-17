// POST /auth/reset (form): use a one-time reset link to set a new password. Spends the link and ends every earlier
// session of the account. Links are issued by an administrator (Accounts page, or `npm run accounts -- reset-link`).
import { NextRequest, NextResponse } from "next/server";
import { nowS, sameOrigin } from "@/lib/auth";
import { AccountError, completeReset, RESET_TRIES_PER_15M, Window } from "@/lib/accounts";
import { mutate, selfServiceOn } from "@/lib/accounts-store";
import { ConfigError } from "@/lib/session";

const window = new Window(RESET_TRIES_PER_15M, 15 * 60);

function to(path: string, q: Record<string, string>): NextResponse {
  return new NextResponse(null, { status: 303, headers: { Location: `${path}?${new URLSearchParams(q)}` } });
}

export async function POST(req: NextRequest): Promise<Response> {
  if (!sameOrigin(req)) return NextResponse.json({ detail: "cross-site request refused" }, { status: 403 });
  if (!selfServiceOn()) return to("/login", { error: "signup_off" });
  const form = await req.formData();
  const token = String(form.get("token") ?? "").slice(0, 100);
  const password = String(form.get("password") ?? "").slice(0, 1024);
  const confirm = String(form.get("confirm") ?? "").slice(0, 1024);
  if (!window.take(nowS())) {
    console.warn("qedra-dashboard: password reset refused: attempt limit reached");
    return to("/reset", { token, error: "busy" });
  }
  try {
    const acct = await mutate((store) => completeReset(store, token, password, confirm, nowS()));
    console.info(`qedra-dashboard: password reset completed for ${JSON.stringify(acct.id)}`);
    return to("/login", { notice: "reset" });
  } catch (e) {
    if (e instanceof AccountError) {
      if (e.code === "expired") console.warn("qedra-dashboard: password reset with an invalid, used or expired link");
      return to("/reset", { token, error: e.code });
    }
    if (!(e instanceof ConfigError) && !(e as NodeJS.ErrnoException).code) throw e;
    console.error(`qedra-dashboard: password reset failed: ${(e as Error).message}`);
    return to("/reset", { token, error: "config" });
  }
}
