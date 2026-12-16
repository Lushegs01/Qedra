"use client";
import { useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { EmptyPane, Tabs } from "@/components/split";
import { Badge, btnGhost, Gauge, Info, Meter, Notice, Panel } from "@/components/ui";
import { scopeText } from "@/lib/scope";
import type { Job, Property, VerifyReport } from "@/lib/types";

function tooltip(p: Property): string {
  if (p.outcome === "PROVEN") return "Proven within this scope only:\n" + scopeText(p.scope);
  if (p.outcome === "UNKNOWN") return `Not established (${p.unknown_reason ?? "unknown"}). Never treated as safe.`;
  return "A concrete counterexample that reproduces as a Foundry test.";
}

const ORDER = { VIOLATED: 0, UNKNOWN: 1, PROVEN: 2 } as const;

/** Only applies === false leaves a property out; null (the probe failed) stays in as UNKNOWN, as in the reports. */
const applies = (p: Property) => p.applies !== false;

function PropertyRow({ p }: { p: Property }) {
  const [open, setOpen] = useState(p.outcome === "VIOLATED");
  return (
    <li className="border-b border-line last:border-0">
      <button className="flex w-full items-start gap-4 px-7 py-4 text-left hover:bg-canvas" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="w-24 shrink-0 pt-0.5"><Badge value={p.outcome} title={tooltip(p)} /></span>
        <span className="min-w-0 flex-1">
          <span className="block font-mono text-sm">{p.id}{p.economic && <span className="ml-2 rounded bg-canvas px-1.5 py-0.5 font-sans text-[11px] text-muted">economic</span>}</span>
          <span className="mt-1 block text-[15px] text-muted">{p.statement}</span>
        </span>
        <span className="shrink-0 text-xs text-faint">{p.checker ?? ""}</span>
        <Icon name="chevron" className={`size-5 shrink-0 text-faint transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className="space-y-3 pb-5 pl-[9.75rem] pr-7 text-sm">
          {p.detail && <p className="text-muted">{p.detail}</p>}
          {p.outcome === "PROVEN" && <pre className="whitespace-pre-wrap rounded-md bg-good-bg p-3 text-xs text-good">{scopeText(p.scope)}</pre>}
          {p.outcome === "UNKNOWN" && <p className="text-warn">Not established ({p.unknown_reason ?? "unknown"}). Never treated as safe.</p>}
          {p.poc_steps.length > 0 && (
            <div>
              <div className="mb-2 font-medium">Attack trace ({p.poc_steps.length} steps)</div>
              <ol className="list-decimal space-y-2 pl-5">
                {p.poc_steps.map((s, i) => (
                  <li key={i}><span>{s.english}</span><div className="break-all font-mono text-xs text-faint">{s.call}</div></li>
                ))}
              </ol>
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function fmtTime(s: string | null | undefined): string {
  if (!s) return "–";
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? s : d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

function Overview({ job, r, base, index, show }: { job: Job; r: VerifyReport; base: string; index: number; show: () => void }) {
  const applicable = r.properties.filter(applies);
  const n = (o: Property["outcome"]) => applicable.filter((p) => p.outcome === o).length;
  const attention = applicable.filter((p) => p.outcome !== "PROVEN").sort((a, b) => ORDER[a.outcome] - ORDER[b.outcome]);
  return (
    <>
      <div className="grid grid-cols-1 xl:grid-cols-[1.1fr_1fr]">
        <Panel title="Info" className="xl:border-r">
          <Info rows={[
            ["Project", <span key="p" className="font-mono text-sm">{r.project}</span>],
            ["Fixture", <span key="f" className="font-mono text-sm">{r.fixture}</span>],
            ["Job", <span key="j" className="font-mono text-sm">{job.id.slice(0, 18)}</span>],
            ["Finished", fmtTime(job.finished_at)],
            ["Duration", `${r.seconds.toFixed(0)} s`],
            ["Cost", `$${r.cost_usd}`],
          ]} />
          <div className="mt-7 flex flex-wrap gap-2">
            {r.poc_source && <a className={btnGhost} href={`${base}/poc?index=${index}`}><Icon name="download" className="size-4" />PoC test</a>}
            {(["html", "sarif", "json", "md"] as const).map((f) => (
              <a key={f} className={btnGhost} href={`${base}/report?format=${f}&index=${index}`} target="_blank" rel="noreferrer">{f}</a>
            ))}
          </div>
        </Panel>
        <Panel title="Proven">
          <Gauge value={n("PROVEN")} total={applicable.length} label="Properties proven" sub="within scope" />
        </Panel>
      </div>
      <div className="grid grid-cols-1 xl:grid-cols-[1.1fr_1fr]">
        <Panel title="Verdicts" className="xl:border-r">
          <div className="space-y-5">
            <Meter label="Violated (reproducing exploit)" value={n("VIOLATED")} max={applicable.length} tone="bad" />
            <Meter label="Unknown (never treated as safe)" value={n("UNKNOWN")} max={applicable.length} tone="warn" />
            <Meter label="Proven (within scope)" value={n("PROVEN")} max={applicable.length} tone="good" />
          </div>
          {r.properties.some((p) => p.applies === false) && (
            <p className="mt-5 text-xs text-muted">Not checked (template does not apply): {r.properties.filter((p) => p.applies === false).map((p) => p.id).join(", ")}</p>
          )}
        </Panel>
        <Panel title="Needs attention" right={attention.length > 0 && <button className="text-sm text-muted underline hover:text-text" onClick={show}>All properties</button>}>
          {attention.length === 0 ? <p className="text-sm text-muted">Every applicable property is proven within its scope.</p> : (
            <ul className="space-y-3">
              {attention.slice(0, 5).map((p) => (
                <li key={p.id} className="flex items-start gap-3">
                  <span className="w-24 shrink-0"><Badge value={p.outcome} title={tooltip(p)} /></span>
                  <span className="min-w-0"><span className="block truncate font-mono text-sm">{p.id}</span><span className="block truncate text-sm text-muted">{p.statement}</span></span>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
    </>
  );
}

function Fix({ f }: { f: NonNullable<VerifyReport["fix"]> }) {
  const yes = (b: boolean) => <b className={b ? "text-good" : "text-bad"}>{b ? "yes" : "no"}</b>;
  return (
    <Panel title="Suggested fix">
      <p className="mb-5 text-[15px]">{f.explanation}</p>
      <Info rows={[
        ["Applied", yes(f.applied)],
        ["Compiles", yes(f.compiles)],
        ["PoC still passes", <b key="poc" className={f.poc_passes ? "text-bad" : "text-good"}>{f.poc_passes ? "yes (exploit still works)" : "no"}</b>],
        ["Re-check", <span key="rc">{f.recheck_outcome ? <Badge value={f.recheck_outcome} /> : "not run"} <span className="text-muted">{f.recheck_detail}</span></span>],
      ]} />
      <div className="my-5">
        {f.verified ? <Notice>Fix <b>PROVEN</b> within the re-check&apos;s scope.</Notice>
          : <Notice kind="warn">Fix not proven: the PoC no longer works, but that is evidence, not a proof.</Notice>}
        {f.error && <Notice kind="error">{f.error}</Notice>}
      </div>
      <pre className="overflow-x-auto rounded-lg bg-ink p-4 text-xs leading-relaxed text-white/90">{f.diff}</pre>
    </Panel>
  );
}

type Tab = "overview" | "properties" | "fix";

export default function ScanView({ id }: { id: string }) {
  const [job, setJob] = useState<Job | null>(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState<Tab>("overview");
  const [index, setIndex] = useState(0);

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

  if (err) return <div className="p-7"><Notice kind="error">{err}</Notice></div>;
  if (!job) return <EmptyPane title="Loading scan…" />;
  if (job.status === "failed") return <div className="p-7"><Notice kind="error"><b>Scan failed.</b> {job.error}</Notice></div>;
  if (job.status !== "done") {
    return <EmptyPane title={job.status === "queued" ? "Queued" : "Scanning…"}>This pane refreshes every 3 s. Symbolic checks can take minutes.</EmptyPane>;
  }

  const reports = (job.result?.reports ?? []) as VerifyReport[];
  const r = reports[Math.min(index, reports.length - 1)];
  if (!r) return <EmptyPane title="No reports">The scan finished without producing a report.</EmptyPane>;
  const applicable = r.properties.filter(applies).sort((a, b) => ORDER[a.outcome] - ORDER[b.outcome]);
  const tabs: [Tab, string, number?][] = [["overview", "Overview"], ["properties", "Properties", applicable.length]];
  if (r.fix) tabs.push(["fix", "Fix"]);
  const base = `/api/api/v1/jobs/${id}`;

  return (
    <>
      <Tabs tabs={tabs} value={tab} onChange={setTab} right={reports.length > 1 && (
        <select aria-label="Report" value={index} onChange={(e) => setIndex(Number(e.target.value))} className="rounded-md border border-line bg-panel px-2 py-1.5 text-sm">
          {reports.map((x, i) => <option key={i} value={i}>{x.fixture}</option>)}
        </select>
      )} />
      {tab === "overview" && <Overview job={job} r={r} base={base} index={index} show={() => setTab("properties")} />}
      {tab === "properties" && <ul>{applicable.map((p) => <PropertyRow key={p.id} p={p} />)}</ul>}
      {tab === "fix" && r.fix && <Fix f={r.fix} />}
    </>
  );
}
