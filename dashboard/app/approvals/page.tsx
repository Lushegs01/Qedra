import { Forbidden, H1 } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import Inbox from "./inbox";

export const dynamic = "force-dynamic";

export default async function Approvals() {
  const { ok } = await requirePage("approver", "/approvals");
  if (!ok) return (<><H1>Approvals inbox</H1><Forbidden role="approver" /></>);
  return (<><H1>Approvals inbox</H1><Inbox /></>);
}
