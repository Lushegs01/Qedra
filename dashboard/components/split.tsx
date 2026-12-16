"use client";
import Link from "next/link";
import type { ReactNode } from "react";
import { Mark } from "./logo";
import { Dot, type Tone } from "./ui";

/** The list-and-detail layout: a list column of grouped rows, and a detail pane beside it. */
export function Split({ list, children }: { list: ReactNode; children: ReactNode }) {
  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 flex h-screen w-[23rem] shrink-0 flex-col border-r border-line bg-canvas">{list}</aside>
      <div className="min-w-0 flex-1 bg-panel">{children}</div>
    </div>
  );
}

export function ListGroup({ title, count, children, empty }: { title: string; count: number; children: ReactNode; empty?: string }) {
  return (
    <section className="pb-4">
      <h2 className="px-8 pb-3 pt-9 text-[24px] font-semibold tracking-tight">
        {title} <span className="font-normal text-faint">{count}</span>
      </h2>
      {count === 0 && empty && <p className="px-8 text-sm text-muted">{empty}</p>}
      <ul>{children}</ul>
    </section>
  );
}

/** One row: a title, a mono secondary line, a chip on the right, and a status dot that carries the row's health. */
export function ListRow({ href, onClick, selected, title, sub, chip, tone, toneLabel }: {
  href?: string; onClick?: () => void; selected: boolean; title: string; sub: string; chip?: ReactNode; tone: Tone; toneLabel: string;
}) {
  const cls = `block px-8 py-5 transition-colors ${selected ? "bg-forest text-white" : "hover:bg-line/60"}`;
  const body = (
    <>
      <div className="flex items-center gap-2.5">
        <Dot tone={tone} label={toneLabel} />
        <span className="truncate text-[17px] font-medium">{title}</span>
      </div>
      <div className="mt-2 flex items-center justify-between gap-3 pl-5">
        <span className={`truncate font-mono text-[13px] ${selected ? "text-white/70" : "text-muted"}`}>{sub}</span>
        {chip && <span className={`shrink-0 rounded-md px-2.5 py-1 text-[13px] ${selected ? "bg-white/10 text-white/90" : "bg-panel text-muted"}`}>{chip}</span>}
      </div>
    </>
  );
  return (
    <li className="border-b border-line/70 last:border-0">
      {href ? <Link href={href} aria-current={selected ? "page" : undefined} className={cls}>{body}</Link>
        : <button onClick={onClick} aria-pressed={selected} className={`${cls} w-full text-left`}>{body}</button>}
    </li>
  );
}

/** The pane's tab bar: the selected tab is a dark block, the rest are text; counts sit beside the label. */
export function Tabs<T extends string>({ tabs, value, onChange, right }: { tabs: [T, string, number?][]; value: T; onChange: (t: T) => void; right?: ReactNode }) {
  return (
    <div role="tablist" className="sticky top-0 z-10 flex items-stretch border-b border-line bg-panel">
      {tabs.map(([id, label, n]) => (
        <button key={id} role="tab" aria-selected={value === id} onClick={() => onChange(id)}
          className={`px-8 py-4 text-[17px] font-medium ${value === id ? "bg-forest text-white" : "text-text hover:bg-canvas"}`}>
          {label}{n !== undefined && <span className={`ml-2 ${value === id ? "text-white/60" : "text-faint"}`}>{n}</span>}
        </button>
      ))}
      <span className="flex-1" />
      {right && <div className="flex items-center gap-2 px-6">{right}</div>}
    </div>
  );
}

/** An empty detail pane with a pointer to what to do. */
export function EmptyPane({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="grid h-full min-h-[60vh] place-items-center p-10 text-center">
      <div className="flex max-w-sm flex-col items-center">
        <Mark className="mb-6 size-12 text-line" />
        <h2 className="text-lg font-semibold">{title}</h2>
        {children && <div className="mt-2 text-sm text-muted">{children}</div>}
      </div>
    </div>
  );
}
