"use client";
import { useEffect, useState } from "react";
import { Badge, Card, H1, Notice, btnGhost } from "@/components/ui";
import { scopeText } from "@/lib/scope";
import type { Job, Property, VerifyReport } from "@/lib/types";

function tooltip(p: Property): string {
  if (p.outcome === "PROVEN") return "Proven within this scope only:\n" + scopeText(p.scope);
  if (p.outcome === "UNKNOWN") return `Not established (${p.unknown_reason ?? "unknown"}). Never treated as safe.`;
  return "A concrete counterexample that reproduces as a Foundry test.";
}

function PropertyRow({ p }: { p: Property }) {
  const [open, setOpen] = useState(p.outcome === "VIOLATED");
  return (
    <div className="border-t border-slate-100 py-3">
      <button className="flex w-full items-start gap-3 text-left" onClick={() => setOpen(!open)}>
        <Badge value={p.outcome} title={tooltip(p)} />
        <div className="flex-1">
          <div className="font-mono text-sm">{p.id}{p.economic && <span className="ml-2 text-xs text-violet-700">economic</span>}</div>
          <div className="text-sm text-slate-600">{p.statement}</div>
        </div>
        <span className="text-xs text-slate-400">{p.checker ?? ""}</span>
      </button>
      {open && (
        <div className="mt-2 ml-20 text-sm space-y-2">
          {p.detail && <p className="text-slate-600">{p.detail}</p>}
          {p.outcome === "PROVEN" && <pre className="whitespace-pre-wrap rounded bg-emerald-50 p-2 text-xs">{scopeText(p.scope)}</pre>}
          {p.poc_steps.length > 0 && (
            <div>
              <div className="font-medium mb-1">Attack trace ({p.poc_steps.length} steps)</div>
              <ol className="list-decimal pl-5 space-y-1">
                {p.poc_steps.map((s, i) => (
                  <li key={i}><span>{s.english}</span><div className="font-mono text-xs text-slate-400 break-all">{s.call}</div></li>
                ))}
              </ol>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Report({ id, r, index }: { id: string; r: VerifyReport; index: number }) {
  const counts = { PROVEN: 0, VIOLATED: 0, UNKNOWN: 0 } as Record<string, number>;
  r.properties.filter((p) => p.applies).forEach((p) => (counts[p.outcome] += 1));
  const base = `/api/api/v1/jobs/${id}`;
  return (
    <>
      <Card title={`${r.project} · ${r.fixture}`} right={
        <div className="flex gap-2">
          {r.poc_source && <a className={btnGhost} href={`${base}/poc?index=${index}`}>Download PoC</a>}
          {(["html", "md", "sarif", "json"] as const).map((f) => (
            <a key={f} className={btnGhost} href={`${base}/report?format=${f}&index=${index}`} target="_blank" rel="noreferrer">{f.toUpperCase()}</a>
          ))}
        </div>}>
        <div className="flex gap-4 text-sm mb-2">
          {Object.entries(counts).map(([k, v]) => <span key={k}><Badge value={k} /> {v}</span>)}
          <span className="text-slate-500">{r.seconds.toFixed(0)} s · ${r.cost_usd}</span>
        </div>
        {r.properties.filter((p) => p.applies).map((p) => <PropertyRow key={p.id} p={p} />)}
        {r.properties.some((p) => !p.applies) && (
          <p className="text-xs text-slate-500 mt-3">Not checked (template does not apply): {r.properties.filter((p) => !p.applies).map((p) => p.id).join(", ")}</p>
        )}
      </Card>
      {r.fix && (
        <Card title="Fix">
          <p className="text-sm mb-2">{r.fix.explanation}</p>
          <ul className="text-sm mb-3 space-y-0.5">
            <li>Applied: <b>{r.fix.applied ? "yes" : "no"}</b> · compiles: <b>{r.fix.compiles ? "yes" : "no"}</b> · PoC passes on the fixed code: <b>{r.fix.poc_passes ? "yes" : "no"}</b></li>
            <li>Re-check of <span className="font-mono">{r.fix.finding}</span>: {r.fix.recheck_outcome ? <Badge value={r.fix.recheck_outcome} /> : "not run"} <span className="text-slate-600">{r.fix.recheck_detail}</span></li>
            <li>{r.fix.verified ? <b className="text-emerald-700">Fix PROVEN within the re-check&apos;s scope.</b> : <b className="text-amber-700">Fix not proven: the PoC no longer works, but that is evidence, not a proof.</b>}</li>
            {r.fix.error && <li className="text-red-700">{r.fix.error}</li>}
          </ul>
          <pre className="overflow-x-auto rounded bg-slate-900 p-3 text-xs text-slate-100">{r.fix.diff}</pre>
        </Card>
      )}
    </>
  );
}

export default function ScanView({ id }: { id: string }) {
  const [job, setJob] = useState<Job | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let stop = false;
    async function tick() {
      const res = await fetch(`/api/api/v1/jobs/${id}`);
      const body = await res.json();
      if (stop) return;
      if (!res.ok) return setErr(String(body.detail ?? res.statusText));
      setJob(body as Job);
      if (body.status === "queued" || body.status === "running") setTimeout(tick, 3000);
    }
    tick();
    return () => { stop = true; };
  }, [id]);

  const reports = (job?.result?.reports ?? []) as VerifyReport[];
  return (
    <>
      <H1>Scan <span className="font-mono text-lg">{id.slice(0, 12)}</span> {job && <Badge value={job.status} />}</H1>
      {err && <Notice kind="error">{err}</Notice>}
      {job?.status === "failed" && <Notice kind="error">{job.error}</Notice>}
      {(job?.status === "queued" || job?.status === "running") && <Notice>Scanning… this page refreshes every 3 s. Halmos can take minutes.</Notice>}
      {reports.map((r, i) => <Report key={i} id={id} r={r} index={i} />)}
    </>
  );
}
