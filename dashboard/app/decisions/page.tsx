import { Forbidden, H1 } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import Feed from "./feed";

export const dynamic = "force-dynamic";

export default async function Decisions() {
  const { ok } = await requirePage("auditor", "/decisions");
  if (!ok) return (<><H1>Live decision feed</H1><Forbidden role="auditor" /></>);
  return (<><H1>Live decision feed</H1><Feed /></>);
}
