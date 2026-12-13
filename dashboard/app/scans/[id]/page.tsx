import { Forbidden, H1 } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import ScanView from "./scan-view";

export const dynamic = "force-dynamic";

export default async function ScanPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { ok } = await requirePage("viewer", `/scans/${encodeURIComponent(id)}`);
  if (!ok) return (<><H1>Scan</H1><Forbidden role="viewer" /></>);
  return <ScanView id={id} />;
}
