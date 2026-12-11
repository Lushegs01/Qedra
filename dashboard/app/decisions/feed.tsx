"use client";
import { useEffect, useRef, useState } from "react";
import { Badge, Card, Notice } from "@/components/ui";
import { type AuditEntry, describe, outcomeOf, when } from "@/lib/audit";

const KINDS = new Set(["decision", "re_decision", "idempotent_retry", "approval_refused", "rejection", "released", "expired", "engine_error", "nonce_reused"]);

export default function Feed() {
  const [rows, setRows] = useState<AuditEntry[]>([]);
  const [err, setErr] = useState("");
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
      if (!stop) setTimeout(tick, 2000);
    }
    tick();
    return () => { stop = true; };
  }, []);

  return (
    <>
      {err && <Notice kind="error">{err}</Notice>}
      <Card title="Newest first (updates every 2 s)">
        <table className="w-full text-sm">
          <thead className="text-left text-slate-500"><tr><th className="py-1 w-16">#</th><th className="w-48">Time (UTC)</th><th className="w-32">Kind</th><th>Detail</th></tr></thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.seq} className="border-t border-slate-100 align-top">
                <td className="py-1.5 font-mono text-slate-400">{e.seq}</td>
                <td className="font-mono text-xs">{when(e.at_us)}</td>
                <td>{outcomeOf(e) ? <Badge value={outcomeOf(e)!} /> : <span className="text-xs">{e.kind}</span>}</td>
                <td>{describe(e)}</td>
              </tr>
            ))}
            {rows.length === 0 && !err && <tr><td colSpan={4} className="py-3 text-slate-500">No decisions yet.</td></tr>}
          </tbody>
        </table>
      </Card>
    </>
  );
}
