import { Forbidden, H1 } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import AuditView from "./audit-view";

export const dynamic = "force-dynamic";

export default async function Audit() {
  const { ok } = await requirePage("auditor", "/audit");
  if (!ok) return (<><H1>Audit log</H1><Forbidden role="auditor" /></>);
  return (<><H1>Audit log</H1><AuditView /></>);
}
