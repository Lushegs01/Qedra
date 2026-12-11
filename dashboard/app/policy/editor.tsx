"use client";
import { useEffect, useRef, useState } from "react";
import { Badge, btn, Card, Notice } from "@/components/ui";

export type Preset = { name: string; file: string; source: string; tools: string; overlay: string; binding: string; facts: string };
type ParseError = { line: number; column: number; message: string };
type Parse = { ok: boolean; errors: ParseError[]; policy?: string; rules?: number; goals?: number };
type Rule = { index: number; kind: string; text: string; line: number; status: string; contradiction: boolean; by_rules: number[]; unknown_reason: string | null; detail: string; witness: string[] };
type Goal = { index: number; text: string; line: number; within: number; status: string; summary: string; unknown_reason: string | null; sequence: string[]; replayed: boolean | null; assumptions: string[] };
type Report = { policy: string; target: string; bound: number; nothing_allowed: boolean | null; rules: Rule[]; goals: Goal[]; unmentioned_fields: string[]; unmentioned_currencies: string[]; missing_facts: string[] };

const area = "w-full rounded border border-slate-300 p-2 font-mono text-xs";

function parseJson(label: string, text: string): { value?: unknown; error?: string } {
  if (!text.trim()) return {};
  try { return { value: JSON.parse(text) }; } catch (e) { return { error: `${label}: ${(e as Error).message}` }; }
}

export default function Editor({ presets }: { presets: Preset[] }) {
  const first = presets[0];
  const [file, setFile] = useState(first?.file ?? "policy.plx");
  const [source, setSource] = useState(first?.source ?? "");
  const [tools, setTools] = useState(first?.tools ?? "");
  const [overlay, setOverlay] = useState(first?.overlay ?? "");
  const [binding, setBinding] = useState(first?.binding ?? "");
  const [facts, setFacts] = useState(first?.facts ?? "");
  const [bound, setBound] = useState(4);
  const [parse, setParse] = useState<Parse | null>(null);
  const [jsonErr, setJsonErr] = useState("");
  const [job, setJob] = useState<{ id: string; status: string; error?: string | null } | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  function body(): Record<string, unknown> | null {
    const parts = { tools: parseJson("tools", tools), overlay: parseJson("overlay", overlay), binding: parseJson("binding", binding), facts: parseJson("facts", facts) };
    const errs = Object.values(parts).map((p) => p.error).filter(Boolean);
    setJsonErr(errs.join("; "));
    if (errs.length) return null;
    const b: Record<string, unknown> = { source, file, bound };
    for (const [k, v] of Object.entries(parts)) if (v.value !== undefined) b[k] = v.value;
    return b;
  }

  // Live syntax and type feedback (fast, synchronous on the API). Analysis is a separate job.
  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      const b = body();
      if (!b) return setParse(null);
      const res = await fetch("/api/api/v1/policy/parse", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });
      const j = await res.json();
      setParse(res.ok ? (j as Parse) : { ok: false, errors: [{ line: 0, column: 0, message: String(j.detail ?? res.statusText) }] });
    }, 400);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source, tools, overlay, binding, facts, file]);

  async function analyse() {
    const b = body();
    if (!b) return;
    setReport(null);
    const res = await fetch("/api/api/v1/policy/analyses", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });
    const j = await res.json();
    if (!res.ok) return setJob({ id: "", status: "failed", error: String(j.detail ?? res.statusText) });
    const id = j.job as string;
    setJob({ id, status: "queued" });
    const poll = async () => {
      const r = await fetch(`/api/api/v1/jobs/${id}`);
      const jj = await r.json();
      setJob({ id, status: jj.status, error: jj.error });
      if (jj.status === "done") setReport(jj.result.report as Report);
      else if (jj.status === "queued" || jj.status === "running") setTimeout(poll, 1500);
    };
    poll();
  }

  function load(p: Preset) {
    setFile(p.file); setSource(p.source); setTools(p.tools); setOverlay(p.overlay); setBinding(p.binding); setFacts(p.facts);
    setReport(null); setJob(null);
  }

  return (
    <>
      {presets.length > 0 && (
        <div className="mb-4 flex gap-2 text-sm">Load example:
          {presets.map((p) => <button key={p.name} className="text-sky-700 hover:underline" onClick={() => load(p)}>{p.name}</button>)}
        </div>
      )}
      <div className="grid grid-cols-3 gap-4">
        <div className="col-span-2">
          <Card title={file} right={parse && (parse.ok ? <Badge value="valid" title="parses and type-checks" /> : <Badge value="invalid" title="does not parse or type-check" />)}>
            <textarea className={`${area} h-96`} spellCheck={false} value={source} onChange={(e) => setSource(e.target.value)} />
            {parse?.ok && <p className="text-sm text-emerald-700 mt-2">Policy <b>{parse.policy}</b>: {parse.rules} rules, {parse.goals} goals. Parses and type-checks.</p>}
            {parse && !parse.ok && (
              <ul className="text-sm text-red-700 mt-2 space-y-0.5">
                {parse.errors.map((e, i) => <li key={i}>{e.line > 0 && <span className="font-mono">{e.line}:{e.column} </span>}{e.message}</li>)}
              </ul>
            )}
            {jsonErr && <Notice kind="error">{jsonErr}</Notice>}
            <div className="mt-3 flex items-center gap-3">
              <button className={btn} onClick={analyse} disabled={!parse?.ok || job?.status === "running" || job?.status === "queued"}>Analyse (consistency + loopholes)</button>
              <label className="text-sm">consistency bound (prior actions) <input type="number" min={1} max={16} value={bound} onChange={(e) => setBound(Number(e.target.value))} className="w-16 rounded border border-slate-300 px-1" /></label>
              {job && <Badge value={job.status} title={job.error ?? undefined} />}
            </div>
            {job?.error && <p className="text-sm text-red-700 mt-2">{job.error}</p>}
          </Card>
        </div>
        <div>
          {([["Tool schemas (MCP/OpenAPI JSON)", tools, setTools], ["Money overlay (JSON)", overlay, setOverlay], ["Chain binding (JSON)", binding, setBinding], ["Facts: rates, allowlists (JSON)", facts, setFacts]] as const).map(([label, v, set]) => (
            <label key={label} className="block text-xs font-medium mb-3">{label}
              <textarea className={`${area} h-20 mt-1`} spellCheck={false} value={v} onChange={(e) => set(e.target.value)} />
            </label>
          ))}
        </div>
      </div>
      {report && <ReportView r={report} />}
    </>
  );
}

function ReportView({ r }: { r: Report }) {
  return (
    <>
      {r.missing_facts.length > 0 && <Notice kind="warn">Missing facts: {r.missing_facts.join(", ")}. Rules that use them cannot allow anything at runtime (fail closed).</Notice>}
      {r.nothing_allowed && <Notice kind="error">No input is allowed by this policy.</Notice>}
      <Card title="Goals (loophole search, each within its own action bound)">
        {r.goals.length === 0 && <p className="text-sm text-slate-500">No goals declared, so no loophole search ran. Add <span className="font-mono">goal &quot;…&quot; within N actions ensure …</span>.</p>}
        {r.goals.map((g) => (
          <div key={g.index} className="border-t border-slate-100 py-2 text-sm">
            <div className="flex gap-2 items-center"><Badge value={g.status} title={g.assumptions.join("\n")} /><span>{g.text}</span><span className="text-slate-400">line {g.line}, within {g.within}</span></div>
            <p className="text-slate-600 mt-1">{g.summary}</p>
            {g.sequence.length > 0 && (
              <ol className="list-decimal pl-6 mt-1 font-mono text-xs space-y-0.5">{g.sequence.map((s, i) => <li key={i}>{s}</li>)}</ol>
            )}
            {g.replayed !== null && <p className="text-xs mt-1">{g.replayed ? "Replayed through the runtime engine: every step was allowed." : "Did NOT replay through the runtime engine."}</p>}
          </div>
        ))}
      </Card>
      <Card title={`Rules (consistency over up to ${r.bound} prior actions; dead and redundant rules)`}>
        {r.rules.map((x) => (
          <div key={x.index} className="border-t border-slate-100 py-2 text-sm">
            <div className="flex gap-2 items-center"><Badge value={x.status} /><span className="font-mono text-xs">{x.text}</span></div>
            {x.detail && <p className="text-slate-600 mt-1">{x.detail}</p>}
            {x.witness.length > 0 && <ol className="list-decimal pl-6 mt-1 font-mono text-xs">{x.witness.map((w, i) => <li key={i}>{w}</li>)}</ol>}
          </div>
        ))}
      </Card>
      {(r.unmentioned_fields.length > 0 || r.unmentioned_currencies.length > 0) && (
        <Card title="Coverage gaps">
          {r.unmentioned_fields.length > 0 && <p className="text-sm">Fields no rule mentions: <span className="font-mono">{r.unmentioned_fields.join(", ")}</span></p>}
          {r.unmentioned_currencies.length > 0 && <p className="text-sm">Currencies no rule mentions: {r.unmentioned_currencies.join(", ")}</p>}
        </Card>
      )}
    </>
  );
}
