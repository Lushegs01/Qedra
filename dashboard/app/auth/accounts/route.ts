// Account administration for users with the admin role (users file only): list self-service accounts, approve or
// change roles, disable, delete, and issue one-time password reset links. JSON in, JSON out, same-origin only.
import { NextRequest, NextResponse } from "next/server";
import { currentUser, fileUsers, nowS, sameOrigin } from "@/lib/auth";
import { AccountError, activate, disable, issueReset, remove, RESET_TTL_S, view } from "@/lib/accounts";
import { mutate, readStore, selfServiceOn } from "@/lib/accounts-store";
import { ConfigError, hasRole, type User } from "@/lib/session";

type Op = { op?: unknown; id?: unknown; roles?: unknown };

async function admin(): Promise<User | NextResponse> {
  const user = await currentUser();
  if (!user) return NextResponse.json({ detail: "sign in first" }, { status: 401 });
  // the admin role is honoured only from the users file, never from a self-service account
  if (!hasRole(user, "admin") || user.selfService) return NextResponse.json({ detail: "requires the admin role" }, { status: 403 });
  if (!selfServiceOn()) return NextResponse.json({ detail: "QEDRA_DASHBOARD_ACCOUNTS_FILE is not set" }, { status: 503 });
  return user;
}

/** The accounts, each marked when the users file holds the same id (then the users file wins and this one is ignored). */
function list() {
  const file = fileUsers();
  return view(readStore(), nowS()).map((a) => ({ ...a, shadowed: file.has(a.id) }));
}

function failed(e: unknown): NextResponse {
  if (e instanceof AccountError) return NextResponse.json({ detail: e.message }, { status: e.code === "missing" ? 404 : 400 });
  if (!(e instanceof ConfigError) && !(e as NodeJS.ErrnoException).code) throw e;
  console.error(`qedra-dashboard: accounts file error: ${(e as Error).message}`);
  return NextResponse.json({ detail: "the accounts file could not be read or written; see the server log" }, { status: 500 });
}

export async function GET(): Promise<Response> {
  const who = await admin();
  if (who instanceof NextResponse) return who;
  try {
    return NextResponse.json({ accounts: list() });
  } catch (e) {
    return failed(e);
  }
}

export async function POST(req: NextRequest): Promise<Response> {
  if (!sameOrigin(req)) return NextResponse.json({ detail: "cross-site request refused" }, { status: 403 });
  const who = await admin();
  if (who instanceof NextResponse) return who;
  let body: Op;
  try {
    body = (await req.json()) as Op;
  } catch {
    return NextResponse.json({ detail: "expected JSON" }, { status: 400 });
  }
  const id = typeof body.id === "string" ? body.id : "";
  const roles = Array.isArray(body.roles) ? body.roles : [];
  const now = nowS();
  try {
    let link: string | undefined;
    switch (body.op) {
      case "activate":
        await mutate((s) => activate(s, id, roles, who.id, now));
        console.info(`qedra-dashboard: ${who.id} activated ${JSON.stringify(id)} with roles ${roles.join(",")}`);
        break;
      case "disable":
        await mutate((s) => disable(s, id, who.id, now));
        console.info(`qedra-dashboard: ${who.id} disabled ${JSON.stringify(id)}`);
        break;
      case "delete":
        await mutate((s) => remove(s, id));
        console.info(`qedra-dashboard: ${who.id} deleted ${JSON.stringify(id)}`);
        break;
      case "reset": {
        const token = await mutate((s) => issueReset(s, id, who.id, now));
        const origin = process.env.QEDRA_DASHBOARD_URL?.replace(/\/+$/, "") || req.headers.get("origin");
        link = `${origin}/reset?token=${token}`;
        console.info(`qedra-dashboard: ${who.id} issued a password reset link for ${JSON.stringify(id)}`);
        break;
      }
      default:
        return NextResponse.json({ detail: "unknown operation" }, { status: 400 });
    }
    return NextResponse.json({ accounts: list(), ...(link ? { link, expires_in: RESET_TTL_S } : {}) });
  } catch (e) {
    return failed(e);
  }
}
