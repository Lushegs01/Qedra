import Link from "next/link";
import { configured, json } from "@/lib/backend";
import { requirePage } from "@/lib/auth";
import { hasRole } from "@/lib/session";
import { Badge, Card, Forbidden, H1, Notice } from "@/components/ui";
import ScanForm from "./scan-form";

export const dynamic = "force-dynamic";

type Job = { id: string; kind: string; status: string; created_at?: string; params?: Record<string, unknown>; error?: string | null };

export default async function Scans() {
  const { user, ok } = await requirePage("viewer", "/scans");
  if (!ok) return (<><H1>Scans</H1><Forbidden role="viewer" /></>);
  if (!configured("api", user)) return (<><H1>Scans</H1><Notice kind="warn">QEDRA_API_URL / QEDRA_API_TOKEN not set.</Notice></>);
  let jobs: Job[] = [];
  let err = "";
  try {
    jobs = await json<Job[]>("api", "/v1/jobs?kind=scan", user);
  } catch (e) {
    err = (e as Error).message;
  }
  return (
    <>
      <H1>Scans</H1>
      {err && <Notice kind="error">{err}</Notice>}
      {hasRole(user, "scanner") ? <ScanForm /> : <Notice>Starting scans needs the scanner role.</Notice>}
      <Card title="Scan jobs">
        <table className="w-full text-sm">
          <thead className="text-left text-slate-500"><tr><th className="py-1">Job</th><th>Project</th><th>Fixture</th><th>Status</th><th>Created</th></tr></thead>
          <tbody>
            {jobs.map((j) => (
              <tr key={j.id} className="border-t border-slate-100">
                <td className="py-1.5"><Link className="text-sky-700 hover:underline font-mono" href={`/scans/${j.id}`}>{j.id.slice(0, 12)}</Link></td>
                <td>{String(j.params?.project ?? "")}</td>
                <td>{String(j.params?.fixture ?? "")}</td>
                <td><Badge value={j.status} title={j.error ?? undefined} /></td>
                <td className="text-slate-500">{j.created_at ?? ""}</td>
              </tr>
            ))}
            {jobs.length === 0 && !err && <tr><td colSpan={5} className="py-3 text-slate-500">No scans yet.</td></tr>}
          </tbody>
        </table>
      </Card>
    </>
  );
}
