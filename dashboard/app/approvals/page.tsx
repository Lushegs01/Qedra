import { Forbidden, H1, Page } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import Inbox from "./inbox";

export const dynamic = "force-dynamic";

export default async function Approvals() {
  const { ok } = await requirePage("approver", "/approvals");
  if (!ok) return <Page><H1>Approvals</H1><Forbidden role="approver" /></Page>;
  return <Inbox />;
}
