"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { Icon, type IconName } from "./icons";

export type NavItem = { href: string; label: string; icon: IconName; add?: { href: string; label: string } };

/** Polls the held-actions count for the Approvals badge (approvers only). */
function useHeld(enabled: boolean): number | null {
  const [n, setN] = useState<number | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let stop = false;
    async function tick() {
      // On the Approvals page the inbox already polls this list and announces its count (below).
      if (!window.location.pathname.startsWith("/approvals")) {
        try {
          const res = await fetch("/api/guard/v1/held");
          if (res.ok) setN(((await res.json()) as unknown[]).length);
        } catch { /* the inbox itself reports errors */ }
      }
      if (!stop) setTimeout(tick, 10000);
    }
    tick();
    // The inbox announces its count whenever it reloads, so the badge never disagrees with the list.
    const onCount = (e: Event) => setN((e as CustomEvent<number>).detail);
    window.addEventListener("qedra:held", onCount);
    return () => { stop = true; window.removeEventListener("qedra:held", onCount); };
  }, [enabled]);
  return n;
}

export default function Sidebar({ items, user, approver }: { items: NavItem[]; user: { id: string; name: string; roles: string[] }; approver: boolean }) {
  const here = usePathname();
  const held = useHeld(approver);
  const [menu, setMenu] = useState(false);
  const active = (href: string) => (href === "/" ? here === "/" : here === href || here.startsWith(href + "/"));
  const initials = user.name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();

  return (
    <nav aria-label="Main" className="sticky top-0 flex h-screen w-64 shrink-0 flex-col bg-ink text-white">
      <div className="px-8 pb-8 pt-9 text-[26px] font-extrabold italic tracking-tight text-white/60">qedra</div>
      <ul className="space-y-1">
        {items.map((it) => {
          const on = active(it.href);
          return (
            <li key={it.href} className={`flex items-center ${on ? "bg-lime text-ink" : "text-white/90 hover:bg-ink-2"}`}>
              <Link href={it.href} aria-current={on ? "page" : undefined} className="flex flex-1 items-center gap-4 py-3.5 pl-8 text-[17px] font-medium">
                <Icon name={it.icon} />
                <span className="flex-1">{it.label}</span>
                {it.href === "/approvals" && held !== null && held > 0 && (
                  <span aria-label={`${held} held`} className="mr-2 grid min-w-6 place-items-center rounded-full bg-bad px-1.5 text-xs font-semibold text-white">{held}</span>
                )}
              </Link>
              {it.add && (
                <Link href={it.add.href} aria-label={it.add.label} title={it.add.label} className={`mr-4 grid size-8 place-items-center rounded-md ${on ? "hover:bg-lime-2" : "hover:bg-white/10"}`}>
                  <Icon name="plus" />
                </Link>
              )}
            </li>
          );
        })}
      </ul>
      <div className="mx-8 mt-6 border-t border-white/10" />
      <div className="flex-1" />
      <div className="relative px-6 pb-7">
        {menu && (
          <form method="post" action="/auth/logout" className="absolute bottom-full left-6 right-6 mb-2 rounded-lg bg-ink-2 p-3 text-sm ring-1 ring-white/10">
            <div className="mb-2 text-xs text-white/60">Roles: {user.roles.join(", ")}</div>
            <button type="submit" className="w-full rounded-md bg-white/10 px-3 py-2 text-left hover:bg-white/20">Sign out</button>
          </form>
        )}
        <button onClick={() => setMenu(!menu)} aria-expanded={menu} className="flex w-full items-center gap-3 rounded-lg p-2 text-left hover:bg-ink-2">
          <span className="grid size-11 shrink-0 place-items-center rounded-full bg-forest text-sm font-semibold text-lime">{initials}</span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[16px]">{user.name}</span>
            <span className="block truncate text-sm text-white/60">{user.id}</span>
          </span>
          <Icon name="chevron" className={`size-5 transition-transform ${menu ? "rotate-180" : ""}`} />
        </button>
      </div>
    </nav>
  );
}
