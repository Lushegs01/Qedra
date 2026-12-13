import { NextRequest, NextResponse } from "next/server";
import { COOKIE, cookieSecure, sameOrigin } from "@/lib/auth";

export async function POST(req: NextRequest): Promise<Response> {
  if (!sameOrigin(req)) return NextResponse.json({ detail: "cross-site request refused" }, { status: 403 });
  const res = new NextResponse(null, { status: 303, headers: { Location: "/login" } });
  res.cookies.set(COOKIE, "", { httpOnly: true, sameSite: "strict", secure: cookieSecure(), path: "/", maxAge: 0 });
  return res;
}
