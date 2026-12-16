import type { ReactNode } from "react";
import { Split } from "@/components/split";
import { Forbidden, H1, Notice, Page } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import { configured, json } from "@/lib/backend";
import { hasRole } from "@/lib/session";
import type { JobRow } from "@/lib/types";
import ScanList from "./scan-list";

export const dynamic = "force-dynamic";

export default async function ScansLayout({ children }: { children: ReactNode }) {
  const { user, ok } = await requirePage("viewer", "/scans");
  if (!ok) return <Page><H1>Scans</H1><Forbidden role="viewer" /></Page>;
  if (!configured("api", user)) return <Page><H1>Scans</H1><Notice kind="warn">QEDRA_API_URL / QEDRA_API_TOKEN not set.</Notice></Page>;
  let jobs: JobRow[] = [];
  let err = "";
  try {
    jobs = await json<JobRow[]>("api", "/v1/jobs?kind=scan", user);
  } catch (e) {
    err = (e as Error).message;
  }
  return <Split list={<ScanList initial={jobs} initialError={err} canScan={hasRole(user, "scanner")} />}>{children}</Split>;
}
