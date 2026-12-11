"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { btn, Card } from "@/components/ui";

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
    <Card title="New scan">
      <form onSubmit={submit} className="flex gap-3 items-end">
        <label className="text-sm flex-1">Project (relative to the API's root)
          <input className="mt-1 w-full rounded border border-slate-300 px-2 py-1 font-mono" value={project} onChange={(e) => setProject(e.target.value)} placeholder="examples/vault-exploit/project" required />
        </label>
        <label className="text-sm w-56">Fixture contract
          <input className="mt-1 w-full rounded border border-slate-300 px-2 py-1 font-mono" value={fixture} onChange={(e) => setFixture(e.target.value)} placeholder="VaultFixture" required />
        </label>
        <button className={btn} disabled={busy}>{busy ? "Submitting…" : "Scan"}</button>
      </form>
      {msg && <p className="text-sm text-red-700 mt-2">{msg}</p>}
    </Card>
  );
}
