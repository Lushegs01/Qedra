import ScanView from "./scan-view";

export const dynamic = "force-dynamic";

// The scans layout has already checked the viewer role.
export default async function ScanPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ScanView key={id} id={id} />;
}
