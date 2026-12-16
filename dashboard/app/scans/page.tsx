import { EmptyPane } from "@/components/split";
import { currentUser } from "@/lib/auth";
import { hasRole } from "@/lib/session";
import ScanForm from "./scan-form";

export const dynamic = "force-dynamic";

// The layout already checked the viewer role; this pane is the new-scan form, or a pointer to the list.
export default async function Scans() {
  const user = await currentUser();
  if (user && hasRole(user, "scanner")) return <ScanForm />;
  return <EmptyPane title="Select a scan">Starting scans needs the scanner role.</EmptyPane>;
}
