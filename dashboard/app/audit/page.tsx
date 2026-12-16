import { Forbidden, H1, Page } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import AuditView from "./audit-view";

export const dynamic = "force-dynamic";

export default async function Audit() {
  const { ok } = await requirePage("auditor", "/audit");
  if (!ok) return <Page><H1>Audit log</H1><Forbidden role="auditor" /></Page>;
  return <Page><H1>Audit log</H1><AuditView /></Page>;
}
