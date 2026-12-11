"use client";
import { Fragment, useCallback, useEffect, useState } from "react";
import { btn, btnGhost, Card, Notice } from "@/components/ui";
import { type AuditEntry, describe, when } from "@/lib/audit";

type Verify = { ok: boolean; head: string; problems: { seq: number; problem: string }[] };
const PAGE = 100;

export default function AuditView() {
  const [after, setAfter] = useState(0);
  const [rows, setRows] = useState<AuditEntry[]>([]);
  const [err, setErr] = useState("");
  const [check, setCheck] = useState<Verify | null>(null);
  const [open, setOpen] = useState<number | null>(null);

  const load = useCallback(async (from: number) => {
    const res = await fetch(`/api/guard/v1/audit?after=${from}&limit=${PAGE}`);
    const j = await res.json();
    if (!res.ok) return setErr(String(j.detail ?? res.statusText));
    setErr("");
    setRows(j as AuditEntry[]);
    setAfter(from);
  }, []);

  useEffect(() => { load(0); }, [load]);

  async function verify() {
    const res = await fetch("/api/guard/v1/audit/verify");
    const j = await res.json();
    if (!res.ok) return setErr(String(j.detail ?? res.statusText));
    setCheck(j as Verify);
  }

  function download(kind: "json" | "csv") {
    const body = kind === "json" ? JSON.stringify(rows, null, 2)
      : ["seq,at_us,tenant,kind,hash,prev_hash,payload", ...rows.map((r) => [r.seq, r.at_us, r.tenant, r.kind, r.hash, r.prev_hash, JSON.stringify(r.payload)].map((v) => `"${String(v).replaceAll('"', '""')}"`).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([body], { type: kind === "json" ? "application/json" : "text/csv" }));
    a.download = `qedra-audit-${after + 1}.${kind}`;
    a.click();
  }

  return (
    <>
      {err && <Notice kind="error">{err}</Notice>}
      <Card title="Tamper check" right={<button className={btn} onClick={verify}>Verify hash chain</button>}>
        {!check && <p className="text-sm text-slate-500">Recomputes every entry&apos;s hash and link on the server. Record the head hash elsewhere to detect truncation later.</p>}
        {check?.ok && <Notice kind="info">Chain intact. Head hash <span className="font-mono">{check.head}</span></Notice>}
        {check && !check.ok && (
          <Notice kind="error">
            Chain BROKEN at {check.problems.length} place(s):
            <ul className="list-disc pl-5">{check.problems.map((p, i) => <li key={i}>entry {p.seq}: {p.problem}</li>)}</ul>
          </Notice>
        )}
      </Card>
      <Card title={`Entries ${after + 1}–${after + rows.length}`} right={
        <div className="flex gap-2">
          <button className={btnGhost} disabled={after === 0} onClick={() => load(Math.max(0, after - PAGE))}>Previous</button>
          <button className={btnGhost} disabled={rows.length < PAGE} onClick={() => load(rows[rows.length - 1].seq)}>Next</button>
          <button className={btnGhost} disabled={!rows.length} onClick={() => download("json")}>Export JSON</button>
          <button className={btnGhost} disabled={!rows.length} onClick={() => download("csv")}>Export CSV</button>
        </div>}>
        <table className="w-full text-sm">
          <thead className="text-left text-slate-500"><tr><th className="py-1 w-16">#</th><th className="w-48">Time (UTC)</th><th className="w-36">Kind</th><th>Detail</th><th className="w-28">Hash</th></tr></thead>
          <tbody>
            {rows.map((e) => (
              <Fragment key={e.seq}>
                <tr className="border-t border-slate-100 align-top cursor-pointer hover:bg-slate-50" onClick={() => setOpen(open === e.seq ? null : e.seq)}>
                  <td className="py-1.5 font-mono text-slate-400">{e.seq}</td>
                  <td className="font-mono text-xs">{when(e.at_us)}</td>
                  <td className="text-xs">{e.kind}</td>
                  <td>{describe(e)}</td>
                  <td className="font-mono text-xs text-slate-400">{e.hash.slice(0, 10)}</td>
                </tr>
                {open === e.seq && (
                  <tr><td colSpan={5}><pre className="overflow-x-auto rounded bg-slate-50 p-2 text-xs">{JSON.stringify(e, null, 2)}</pre></td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </Card>
    </>
  );
}
