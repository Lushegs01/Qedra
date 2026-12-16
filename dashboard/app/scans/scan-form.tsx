"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Icon } from "@/components/icons";
import { btn, input, Panel } from "@/components/ui";

export default function ScanForm() {
  const router = useRouter();
  const [project, setProject] = useState("");
  const [fixture, setFixture] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMsg("");
    const res = await fetch("/api/api/v1/scans", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project, fixture }),
    });
    const body = (await res.json()) as { job?: string; detail?: unknown };
    setBusy(false);
    if (!res.ok) return setMsg(`Refused: ${typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)}`);
    router.push(`/scans/${body.job}`);
  }

  return (
    <div className="max-w-2xl">
      <div className="border-b border-line px-7 py-4 text-[17px] font-medium">New scan</div>
      <Panel>
        <p className="mb-6 text-sm text-muted">
          Proves or breaks each money-safety property of a Solidity project. Every answer is PROVEN (within a stated scope),
          VIOLATED (with a reproducing Foundry test) or UNKNOWN (never treated as safe).
        </p>
        <form onSubmit={submit} className="space-y-5">
          <label className="block text-sm font-medium">Project <span className="font-normal text-muted">(relative to the API&apos;s root)</span>
            <input className={`${input} font-mono`} value={project} onChange={(e) => setProject(e.target.value)} placeholder="examples/vault-exploit/project" required />
          </label>
          <label className="block text-sm font-medium">Fixture contract
            <input className={`${input} font-mono`} value={fixture} onChange={(e) => setFixture(e.target.value)} placeholder="VaultFixture" required />
          </label>
          <button className={btn} disabled={busy}><Icon name="plus" className="size-4" />{busy ? "Submitting…" : "Start scan"}</button>
        </form>
        {msg && <p role="alert" className="mt-4 text-sm text-bad">{msg}</p>}
      </Panel>
    </div>
  );
}
