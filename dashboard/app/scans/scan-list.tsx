"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { ListGroup, ListRow } from "@/components/split";
import { btn, Notice, type Tone } from "@/components/ui";
import type { JobRow } from "@/lib/types";

/** A row's health: what the scan found, not what it was given. */
export function health(j: JobRow): { tone: Tone; label: string } {
  if (j.status === "running") return { tone: "live", label: "Running" };
  if (j.status === "queued") return { tone: "neutral", label: "Queued" };
  if (j.status === "failed") return { tone: "bad", label: "Scan failed" };
  const s = j.summary;
  if (!s) return { tone: "neutral", label: "Done" };
  if (s.VIOLATED > 0) return { tone: "bad", label: `${s.VIOLATED} violated` };
  if (s.UNKNOWN > 0) return { tone: "warn", label: `${s.UNKNOWN} unknown` };
  return { tone: "good", label: "All proven" };
}

function chip(j: JobRow): string {
  if (j.status !== "done") return j.status;
  const s = j.summary;
  if (!s) return "done";
  const parts = [s.VIOLATED && `${s.VIOLATED} violated`, s.UNKNOWN && `${s.UNKNOWN} unknown`, s.PROVEN && `${s.PROVEN} proven`].filter(Boolean);
  return parts.length ? parts.slice(0, 2).join(", ") : "nothing applied";
}

/** The project's folder name (skipping a trailing "project" folder), else the fixture. */
const name = (j: JobRow) => String(j.params?.project ?? "").split("/").filter((s) => s && s !== "project").at(-1) || String(j.params?.fixture ?? "") || "scan";

export default function ScanList({ initial, initialError, canScan }: { initial: JobRow[]; initialError: string; canScan: boolean }) {
  const [jobs, setJobs] = useState(initial);
  const [err, setErr] = useState(initialError);
  const here = usePathname();

  // Refresh while anything is pending, and whenever the user navigates (a new scan appears at once).
  useEffect(() => {
    let stop = false;
    let t: ReturnType<typeof setTimeout>;
    async function tick() {
      try {
        const res = await fetch("/api/api/v1/jobs?kind=scan");
        const j = await res.json();
        if (stop) return;
        if (!res.ok) throw new Error(String(j.detail ?? res.statusText));
        setJobs(j as JobRow[]);
        setErr("");
        if ((j as JobRow[]).some((x) => x.status === "queued" || x.status === "running")) t = setTimeout(tick, 3000);
      } catch (e) {
        if (!stop) setErr((e as Error).message);
      }
    }
    tick();
    return () => { stop = true; clearTimeout(t); };
  }, [here]);

  const pending = jobs.filter((j) => j.status === "queued" || j.status === "running");
  const finished = jobs.filter((j) => j.status === "done" || j.status === "failed");
  const row = (j: JobRow) => {
    const h = health(j);
    return (
      <ListRow key={j.id} href={`/scans/${j.id}`} selected={here === `/scans/${j.id}`} title={name(j)}
        sub={`${String(j.params?.fixture ?? "")} · ${j.id.slice(0, 8)}`} chip={chip(j)} tone={h.tone} toneLabel={h.label} />
    );
  };

  return (
    <>
      <div className="flex-1 overflow-y-auto">
        {err && <div className="px-6 pt-6"><Notice kind="error">{err}</Notice></div>}
        <ListGroup title="Running scans" count={pending.length} empty="Nothing is running.">{pending.map(row)}</ListGroup>
        <ListGroup title="Finished scans" count={finished.length} empty="No scans yet.">{finished.map(row)}</ListGroup>
      </div>
      {canScan && (
        <div className="p-6">
          <Link href="/scans" className={`${btn} w-full py-4 text-sm`}><Icon name="plus" /> New scan</Link>
        </div>
      )}
    </>
  );
}
