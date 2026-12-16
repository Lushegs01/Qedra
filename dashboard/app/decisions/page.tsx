import { Forbidden, H1, Page } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import Feed from "./feed";

export const dynamic = "force-dynamic";

export default async function Decisions() {
  const { ok } = await requirePage("auditor", "/decisions");
  if (!ok) return <Page><H1>Decision feed</H1><Forbidden role="auditor" /></Page>;
  return <Page><H1>Decision feed</H1><Feed /></Page>;
}
