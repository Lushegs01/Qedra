"use client";
import { useEffect, useRef, useState } from "react";
import { Badge, Gauge, Meter, Mirror, Notice, toneOf } from "@/components/ui";
import { type AuditEntry, describe, outcomeOf, when } from "@/lib/audit";

const KINDS = new Set(["decision", "re_decision", "idempotent_retry", "approval_refused", "rejection", "released", "expired", "engine_error", "nonce_reused"]);
const WINDOW_MIN = 30;

/** Per-minute counts of allowed and denied outcomes over the last WINDOW_MIN minutes. */
function buckets(rows: AuditEntry[], now: number) {
  const allow = new Array(WINDOW_MIN).fill(0) as number[];
  const deny = new Array(WINDOW_MIN).fill(0) as number[];
  for (const e of rows) {
    const o = outcomeOf(e);
    if (!o) continue;
    const ago = Math.floor((now - e.at_us / 1000) / 60000);
    if (ago < 0 || ago >= WINDOW_MIN) continue;
    const i = WINDOW_MIN - 1 - ago;
    const t = toneOf(o);
    if (t === "good") allow[i] += 1;
    else if (t === "bad") deny[i] += 1;
  }
  return { allow, deny };
}

export default function Feed() {
  const [rows, setRows] = useState<AuditEntry[]>([]);
  const [err, setErr] = useState("");
  const [now, setNow] = useState(() => Date.now());
  const after = useRef(0);

  useEffect(() => {
    let stop = false;
    async function tick() {
      try {
        const res = await fetch(`/api/guard/v1/audit?after=${after.current}&limit=500`);
        const j = await res.json();
        if (!res.ok) throw new Error(String(j.detail ?? res.statusText));
        const got = j as AuditEntry[];
        if (got.length) {
          after.current = got[got.length - 1].seq;
          setRows((r) => [...got.filter((e) => KINDS.has(e.kind)).reverse(), ...r].slice(0, 500));
        }
        setErr("");
      } catch (e) {
        setErr((e as Error).message);
      }
      setNow(Date.now());
      if (!stop) setTimeout(tick, 2000);
    }
    tick();
    return () => { stop = true; };
  }, []);

  const outcomes = rows.map(outcomeOf).filter((o): o is string => !!o);
  const count = (t: string) => outcomes.filter((o) => toneOf(o) === t).length;
  const { allow, deny } = buckets(rows, now);

  return (
    <>
      {err && <Notice kind="error">{err}</Notice>}
      <div className="mb-6 grid grid-cols-1 overflow-hidden rounded-xl border border-line bg-panel lg:grid-cols-[1.6fr_1fr]">
        <section className="border-b border-line p-7 lg:border-b-0 lg:border-r">
          <h2 className="mb-5 text-[17px] font-semibold">Outcomes per minute</h2>
          <Mirror up={allow} down={deny} upLabel="allowed" downLabel="denied" start={`${WINDOW_MIN} min ago`} end="now" />
        </section>
        <section className="p-7">
          <h2 className="mb-3 text-[17px] font-semibold">Allowed</h2>
          <Gauge value={count("good")} total={outcomes.length} label="Share allowed" sub="recent outcomes" />
          <div className="mt-2 space-y-4">
            <Meter label="Denied" value={count("bad")} max={outcomes.length} tone="bad" />
            <Meter label="Held for approval" value={count("warn")} max={outcomes.length} tone="warn" />
          </div>
        </section>
      </div>
      <section className="overflow-hidden rounded-xl border border-line bg-panel">
        <div className="flex items-center justify-between border-b border-line px-7 py-5">
          <h2 className="text-[17px] font-semibold">Newest first</h2>
          <span className="flex items-center gap-2 text-sm text-muted"><span className="size-2 animate-pulse rounded-full bg-good" />Live, every 2 s</span>
        </div>
        <table className="w-full text-sm">
          <thead className="bg-canvas text-left text-xs uppercase tracking-wider text-muted">
            <tr><th className="w-20 px-7 py-3 font-semibold">#</th><th className="w-52 font-semibold">Time (UTC)</th><th className="w-40 font-semibold">Outcome</th><th className="pr-7 font-semibold">Detail</th></tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.seq} className="border-t border-line align-top hover:bg-canvas/60">
                <td className="px-7 py-3 font-mono text-faint">{e.seq}</td>
                <td className="py-3 font-mono text-xs text-muted">{when(e.at_us)}</td>
                <td className="py-3">{outcomeOf(e) ? <Badge value={outcomeOf(e)!} /> : <span className="text-xs text-muted">{e.kind.replaceAll("_", " ")}</span>}</td>
                <td className="py-3 pr-7">{describe(e)}</td>
              </tr>
            ))}
            {rows.length === 0 && !err && <tr><td colSpan={4} className="px-7 py-6 text-muted">No decisions yet.</td></tr>}
          </tbody>
        </table>
      </section>
    </>
  );
}
