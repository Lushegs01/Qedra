// Browser → dashboard server → QEDRA API / Guard gateway. Only the paths in lib/routes.ts get through, only for a
// signed-in user holding the route's role, and POSTs only from this site; the bearer tokens are added here.
import { NextRequest, NextResponse } from "next/server";
import { currentUser, sameOrigin } from "@/lib/auth";
import { BackendError, call } from "@/lib/backend";
import { allowed } from "@/lib/routes";
import { hasRole } from "@/lib/session";

type Ctx = { params: Promise<{ path: string[] }> };

async function proxy(req: NextRequest, ctx: Ctx): Promise<Response> {
  const { path } = await ctx.params;
  const hit = allowed(req.method, path);
  if (!hit) return NextResponse.json({ detail: "not allowed" }, { status: 404 });
  const user = await currentUser();
  if (!user) return NextResponse.json({ detail: "sign in first" }, { status: 401 });
  if (!hasRole(user, hit.role)) return NextResponse.json({ detail: `requires the ${hit.role} role` }, { status: 403 });
  if (req.method !== "GET" && !sameOrigin(req)) return NextResponse.json({ detail: "cross-site request refused" }, { status: 403 });
  const qs = req.nextUrl.search;
  const init: RequestInit = { method: req.method };
  if (req.method === "POST") {
    init.body = await req.text();
    init.headers = { "Content-Type": "application/json" };
  }
  try {
    const res = await call(hit.backend, hit.path + qs, user, init);
    const headers = new Headers();
    for (const h of ["content-type", "content-disposition"]) {
      const v = res.headers.get(h);
      if (v) headers.set(h, v);
    }
    return new Response(await res.arrayBuffer(), { status: res.status, headers });
  } catch (e) {
    if (e instanceof BackendError) return NextResponse.json({ detail: e.message }, { status: e.status });
    return NextResponse.json({ detail: "proxy error" }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
export const dynamic = "force-dynamic";
