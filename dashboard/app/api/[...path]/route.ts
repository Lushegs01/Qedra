// Browser → dashboard server → QEDRA API / Guard gateway. Only the paths in lib/routes.ts get through; the
// bearer tokens are added here, server-side.
import { NextRequest, NextResponse } from "next/server";
import { BackendError, call } from "@/lib/backend";
import { allowed } from "@/lib/routes";

type Ctx = { params: Promise<{ path: string[] }> };

async function proxy(req: NextRequest, ctx: Ctx): Promise<Response> {
  const { path } = await ctx.params;
  const hit = allowed(req.method, path);
  if (!hit) return NextResponse.json({ detail: "not allowed" }, { status: 404 });
  const qs = req.nextUrl.search;
  const init: RequestInit = { method: req.method };
  if (req.method === "POST") {
    init.body = await req.text();
    init.headers = { "Content-Type": "application/json" };
  }
  try {
    const res = await call(hit.backend, hit.path + qs, init);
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
