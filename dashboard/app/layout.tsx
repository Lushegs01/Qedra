import type { Metadata } from "next";
import Link from "next/link";
import { currentUser } from "@/lib/auth";
import { hasRole, type Role } from "@/lib/session";
import "./globals.css";

export const metadata: Metadata = { title: "QEDRA", description: "Verify and Guard" };

const NAV: [string, string, Role | null][] = [
  ["/", "Overview", null],
  ["/scans", "Scans", "viewer"],
  ["/policy", "Policy editor", "policy_editor"],
  ["/approvals", "Approvals", "approver"],
  ["/decisions", "Decision feed", "auditor"],
  ["/audit", "Audit log", "auditor"],
];

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const user = await currentUser();
  return (
    <html lang="en">
      <body className="min-h-screen">
        <div className="flex min-h-screen">
          <nav className="w-56 shrink-0 bg-slate-900 text-slate-200 p-4 space-y-1">
            <div className="text-lg font-semibold tracking-wide text-white mb-4">QEDRA</div>
            {user &&
              NAV.filter(([, , role]) => role === null || hasRole(user, role)).map(([href, label]) => (
                <Link key={href} href={href} className="block rounded px-2 py-1.5 text-sm hover:bg-slate-800">
                  {label}
                </Link>
              ))}
            {user && (
              <form method="post" action="/auth/logout" className="pt-6 text-xs text-slate-400">
                <div>Signed in as {user.id}</div>
                <button type="submit" className="mt-1 underline hover:text-white">Sign out</button>
              </form>
            )}
          </nav>
          <main className="flex-1 p-8 max-w-6xl">{children}</main>
        </div>
      </body>
    </html>
  );
}
