import type { ReactNode } from "react";

// Status colours mean one thing everywhere: green = proven / allowed, red = violated / denied, amber = unknown / held.
const GOOD = "bg-good-bg text-good";
const BAD = "bg-bad-bg text-bad";
const WARN = "bg-warn-bg text-warn";
const NEUTRAL = "bg-canvas text-muted";
const COLOURS: Record<string, string> = {
  PROVEN: GOOD, VIOLATED: BAD, UNKNOWN: WARN,
  ALLOW: GOOD, DENY: BAD, HOLD: WARN,
  allow: GOOD, deny: BAD, require_approval: WARN, hold: WARN,
  loophole: BAD, no_loophole_within_bound: GOOD, unknown: WARN,
  valid: GOOD, invalid: BAD,
  live: NEUTRAL, done: GOOD, failed: BAD, queued: NEUTRAL, running: "bg-forest text-lime",
};

export type Tone = "good" | "bad" | "warn" | "neutral" | "live";

/** Which tone a verdict or status string carries, for dots and accents. */
export function toneOf(value: string): Tone {
  const c = COLOURS[value];
  if (c === GOOD) return "good";
  if (c === BAD) return "bad";
  if (c === WARN) return "warn";
  if (value === "running") return "live";
  return "neutral";
}

export function Badge({ value, title }: { value: string; title?: string }) {
  const c = COLOURS[value] ?? NEUTRAL;
  return (
    <span title={title} className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${c} ${title ? "cursor-help" : ""}`}>
      {value.replaceAll("_", " ")}
    </span>
  );
}

const DOT: Record<Tone, string> = { good: "bg-good", bad: "bg-bad", warn: "bg-warn", neutral: "bg-faint", live: "bg-lime animate-pulse" };

/** A status dot with a text label for screen readers (colour is never the only signal: rows also carry text). */
export function Dot({ tone, label }: { tone: Tone; label: string }) {
  return <span role="img" aria-label={label} title={label} className={`inline-block size-2.5 shrink-0 ${DOT[tone]}`} />;
}

export function Card({ title, children, right }: { title?: ReactNode; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="mb-6 rounded-xl border border-line bg-panel p-6">
      {(title || right) && (
        <div className="mb-4 flex items-center justify-between gap-4">
          {title && <h2 className="text-[17px] font-semibold">{title}</h2>}
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

/** A flat section of a detail pane; panes are divided by hairlines, not boxed. */
export function Panel({ title, right, children, className = "" }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`min-w-0 border-b border-line p-7 ${className}`}>
      {(title || right) && (
        <div className="mb-5 flex items-center justify-between gap-4">
          {title && <h3 className="text-[17px] font-semibold">{title}</h3>}
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function Notice({ kind = "info", children }: { kind?: "info" | "error" | "warn" | "success"; children: ReactNode }) {
  const c = { info: "bg-panel text-text border-line", error: "bg-bad-bg text-bad border-bad/30", warn: "bg-warn-bg text-warn border-warn/30", success: "bg-good-bg text-good border-good/30" }[kind];
  return <div role={kind === "error" ? "alert" : kind === "success" ? "status" : undefined} className={`mb-4 rounded-lg border px-4 py-3 text-sm ${c}`}>{children}</div>;
}

export function H1({ children, count }: { children: ReactNode; count?: number }) {
  return (
    <h1 className="mb-7 text-[28px] font-semibold tracking-tight">
      {children}
      {count !== undefined && <span className="ml-2 font-normal text-faint">{count}</span>}
    </h1>
  );
}

/** Padded content area for pages that are not a list and a detail pane. */
export function Page({ children }: { children: ReactNode }) {
  return <div className="mx-auto max-w-6xl px-10 py-9">{children}</div>;
}

const base = "inline-flex items-center justify-center gap-2 rounded-md px-4 py-2.5 text-xs font-semibold uppercase tracking-wider transition-colors disabled:cursor-not-allowed disabled:opacity-40";
/** The one primary action of a view (lime). */
export const btn = `${base} bg-lime text-ink hover:bg-lime-2`;
/** Secondary actions (flat grey, like the shot's STOP / RESTART). */
export const btnGhost = `${base} bg-canvas text-text hover:bg-line`;
/** Actions with consequences that cannot be undone: visibly different, and always confirmed. */
export const btnDanger = `${base} border border-bad/40 bg-panel text-bad hover:bg-bad-bg`;
/** Dark action, used on light panels where lime is already taken. */
export const btnDark = `${base} bg-forest text-white hover:bg-forest-2`;

export const input = "mt-1.5 block w-full rounded-md border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-ink";

export function Forbidden({ role }: { role: string }) {
  return <Notice kind="warn">Your account does not have the <b>{role}</b> role needed for this page.</Notice>;
}

/** Label/value rows, like the shot's Info block. */
export function Info({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(7rem,auto)_1fr] gap-x-8 gap-y-3.5 text-[15px]">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted">{k}</dt>
          <dd className="min-w-0 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A thin usage bar with its value in text. */
export function Meter({ label, value, max, tone = "neutral" }: { label: string; value: number; max: number; tone?: Tone }) {
  const pct = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0;
  const fill = { good: "bg-good", bad: "bg-bad", warn: "bg-warn", neutral: "bg-ink", live: "bg-forest" }[tone];
  return (
    <div>
      <div className="mb-1.5 flex justify-between text-sm text-muted"><span>{label}</span><span className="text-text">{value}</span></div>
      <div className="h-1 bg-line" role="meter" aria-valuemin={0} aria-valuemax={max} aria-valuenow={value} aria-label={label}>
        <div className={`h-1 ${fill}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

/** A 270-degree gauge with the share in the middle and the absolute numbers under it. */
export function Gauge({ value, total, label, sub }: { value: number; total: number; label: string; sub?: string }) {
  const share = total > 0 ? value / total : 0;
  const r = 52, c = 2 * Math.PI * r, arc = c * 0.75;
  return (
    <figure className="relative mx-auto size-48" aria-label={`${label}: ${Math.round(share * 100)}%`}>
      <svg viewBox="0 0 140 140" className="size-48 rotate-[135deg]">
        <circle cx="70" cy="70" r={r} fill="none" stroke="var(--color-line)" strokeWidth="9" strokeDasharray={`${arc} ${c}`} />
        {total > 0 && share > 0 && <circle cx="70" cy="70" r={r} fill="none" stroke="var(--color-ink)" strokeWidth="9" strokeDasharray={`${arc * share} ${c}`} />}
      </svg>
      <figcaption className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <div className="text-[34px] font-medium leading-none">{total > 0 ? `${Math.round(share * 100)}%` : "–"}</div>
        <div className="mt-2 text-sm">{value} <span className="text-faint">/ {total}</span></div>
        {sub && <div className="mt-0.5 max-w-[7rem] text-xs leading-tight text-muted">{sub}</div>}
      </figcaption>
    </figure>
  );
}

function path(values: number[], w: number, h: number, max: number, flip = false): string {
  if (values.length === 0) return "";
  const step = values.length > 1 ? w / (values.length - 1) : w;
  return values.map((v, i) => {
    const y = max > 0 ? (v / max) * h : 0;
    return `${i === 0 ? "M" : "L"}${(i * step).toFixed(1)},${(flip ? y : h - y).toFixed(1)}`;
  }).join(" ");
}

/** A line chart with a labelled scale and time axis (start and end), so values can be read, not guessed. */
export function Chart({ values, max, unit = "", start, end, label }: { values: number[]; max?: number; unit?: string; start: string; end: string; label: string }) {
  const W = 400, H = 90;
  const top = Math.max(max ?? Math.max(1, ...values), 1);
  const line = path(values, W, H, top);
  const last = values.at(-1) ?? 0;
  return (
    <figure aria-label={`${label}: latest ${last}${unit}, scale 0 to ${top}${unit}, ${start} to ${end}`}>
      <div className="flex items-stretch gap-3">
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="h-28 flex-1 overflow-visible">
          <line x1="0" x2={W} y1="0.5" y2="0.5" stroke="var(--color-line)" strokeDasharray="3 4" />
          <line x1="0" x2={W} y1={H} y2={H} stroke="var(--color-line)" />
          {line && <path d={`${line} L${W},${H} L0,${H} Z`} fill="var(--color-chart)" opacity="0.07" />}
          {line && <path d={line} fill="none" stroke="var(--color-chart)" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />}
        </svg>
        <div className="flex w-14 flex-col justify-between text-right text-xs text-muted">
          <span>{top}{unit}</span><span className="text-base font-medium text-text">{last}{unit}</span><span>0</span>
        </div>
      </div>
      <div className="mt-1.5 flex justify-between pr-[4.25rem] text-[11px] text-faint"><span>{start}</span><span>{end}</span></div>
    </figure>
  );
}

/** Two series mirrored around one axis (like download/upload): `up` above the line, `down` below. */
export function Mirror({ up, down, upLabel, downLabel, start, end }: { up: number[]; down: number[]; upLabel: string; downLabel: string; start: string; end: string }) {
  const W = 400, H = 60;
  const top = Math.max(1, ...up, ...down);
  const total = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
  return (
    <figure aria-label={`${upLabel} ${total(up)}, ${downLabel} ${total(down)}, ${start} to ${end}`}>
      <div className="mb-2 text-sm text-muted">{upLabel}</div>
      <div className="flex items-center gap-3">
        <div className="flex-1">
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="block h-16 w-full overflow-visible">
            <path d={path(up, W, H, top)} fill="none" stroke="var(--color-good)" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
          </svg>
          <div className="h-px bg-line" />
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="block h-16 w-full overflow-visible">
            <path d={path(down, W, H, top, true)} fill="none" stroke="var(--color-bad)" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
          </svg>
        </div>
        <div className="flex w-20 flex-col gap-14 text-right text-sm">
          <span><b className="font-medium">{total(up)}</b> <span className="text-xs text-muted">total</span></span>
          <span><b className="font-medium">{total(down)}</b> <span className="text-xs text-muted">total</span></span>
        </div>
      </div>
      <div className="mt-1 text-sm text-muted">{downLabel}</div>
      <div className="mt-3 flex justify-between border-t border-line pr-[5.75rem] pt-2 text-[11px] text-faint"><span>{start}</span><span>{end}</span></div>
    </figure>
  );
}
