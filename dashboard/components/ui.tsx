import type { ReactNode } from "react";

const COLOURS: Record<string, string> = {
  PROVEN: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  VIOLATED: "bg-red-100 text-red-800 ring-red-300",
  UNKNOWN: "bg-amber-100 text-amber-800 ring-amber-300",
  ALLOW: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  DENY: "bg-red-100 text-red-800 ring-red-300",
  HOLD: "bg-amber-100 text-amber-800 ring-amber-300",
  allow: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  deny: "bg-red-100 text-red-800 ring-red-300",
  require_approval: "bg-amber-100 text-amber-800 ring-amber-300",
  hold: "bg-amber-100 text-amber-800 ring-amber-300",
  loophole: "bg-red-100 text-red-800 ring-red-300",
  no_loophole_within_bound: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  unknown: "bg-amber-100 text-amber-800 ring-amber-300",
  valid: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  invalid: "bg-red-100 text-red-800 ring-red-300",
  live: "bg-slate-100 text-slate-700 ring-slate-300",
  done: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  failed: "bg-red-100 text-red-800 ring-red-300",
  queued: "bg-slate-100 text-slate-700 ring-slate-300",
  running: "bg-sky-100 text-sky-800 ring-sky-300",
};

export function Badge({ value, title }: { value: string; title?: string }) {
  const c = COLOURS[value] ?? "bg-slate-100 text-slate-700 ring-slate-300";
  return (
    <span title={title} className={`inline-block rounded px-2 py-0.5 text-xs font-semibold ring-1 ${c} ${title ? "cursor-help" : ""}`}>
      {value}
    </span>
  );
}

export function Card({ title, children, right }: { title?: string; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm mb-6">
      {(title || right) && (
        <div className="flex items-center justify-between mb-3">
          {title && <h2 className="font-semibold">{title}</h2>}
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function Notice({ kind = "info", children }: { kind?: "info" | "error" | "warn"; children: ReactNode }) {
  const c = { info: "bg-sky-50 text-sky-900 border-sky-200", error: "bg-red-50 text-red-900 border-red-200", warn: "bg-amber-50 text-amber-900 border-amber-200" }[kind];
  return <div className={`rounded border px-3 py-2 text-sm mb-4 ${c}`}>{children}</div>;
}

export function H1({ children }: { children: ReactNode }) {
  return <h1 className="text-2xl font-semibold mb-6">{children}</h1>;
}

export const btn = "rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-40";
export const btnGhost = "rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-100 disabled:opacity-40";

export function Forbidden({ role }: { role: string }) {
  return <Notice kind="warn">Your account does not have the <b>{role}</b> role needed for this page.</Notice>;
}
