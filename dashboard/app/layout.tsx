import type { Metadata } from "next";
import Sidebar, { type NavItem } from "@/components/sidebar";
import { currentUser } from "@/lib/auth";
import { hasRole, type Role } from "@/lib/session";
import "./globals.css";

export const metadata: Metadata = { title: "QEDRA", description: "Verify and Guard" };

const NAV: (NavItem & { role: Role | null; addRole?: Role })[] = [
  { href: "/", label: "Overview", icon: "overview", role: null },
  { href: "/scans", label: "Scans", icon: "scans", role: "viewer", add: { href: "/scans", label: "New scan" }, addRole: "scanner" },
  { href: "/approvals", label: "Approvals", icon: "approvals", role: "approver" },
  { href: "/decisions", label: "Decision feed", icon: "decisions", role: "auditor" },
  { href: "/policy", label: "Policy editor", icon: "policy", role: "policy_editor" },
  { href: "/audit", label: "Audit log", icon: "audit", role: "auditor" },
  { href: "/accounts", label: "Accounts", icon: "people", role: "admin" },
];

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const user = await currentUser();
  const items: NavItem[] = user
    ? NAV.filter((n) => n.role === null || hasRole(user, n.role)).map(({ href, label, icon, add, addRole }) => ({
        href, label, icon, add: add && addRole && hasRole(user, addRole) ? add : undefined,
      }))
    : [];
  return (
    <html lang="en">
      <body className="min-h-screen">
        {user ? (
          <div className="flex min-h-screen">
            <Sidebar items={items} user={{ id: user.id, name: user.name, roles: user.roles }} approver={hasRole(user, "approver")} />
            <main className="min-w-0 flex-1">{children}</main>
          </div>
        ) : (
          <main className="min-h-screen">{children}</main>
        )}
      </body>
    </html>
  );
}
