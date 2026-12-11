import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = { title: "QEDRA", description: "Verify and Guard" };

const NAV = [
  ["/", "Overview"],
  ["/scans", "Scans"],
  ["/policy", "Policy editor"],
  ["/approvals", "Approvals"],
  ["/decisions", "Decision feed"],
  ["/audit", "Audit log"],
] as const;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen">
        <div className="flex min-h-screen">
          <nav className="w-56 shrink-0 bg-slate-900 text-slate-200 p-4 space-y-1">
            <div className="text-lg font-semibold tracking-wide text-white mb-4">QEDRA</div>
            {NAV.map(([href, label]) => (
              <Link key={href} href={href} className="block rounded px-2 py-1.5 text-sm hover:bg-slate-800">
                {label}
              </Link>
            ))}
            <p className="pt-6 text-xs text-slate-500">
              No login: bind to localhost only. Approvals act as the configured approver token.
            </p>
          </nav>
          <main className="flex-1 p-8 max-w-6xl">{children}</main>
        </div>
      </body>
    </html>
  );
}
