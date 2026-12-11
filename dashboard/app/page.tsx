import { configured, json } from "@/lib/backend";
import { Card, H1, Notice } from "@/components/ui";

export const dynamic = "force-dynamic";

async function probe(b: "api" | "guard"): Promise<string> {
  if (!configured(b)) return "not configured";
  try {
    if (b === "api") await json("api", "/v1/jobs");
    else await json("guard", "/v1/held");
    return "connected";
  } catch (e) {
    return `error: ${(e as Error).message}`;
  }
}

export default async function Overview() {
  const [api, guard] = await Promise.all([probe("api"), probe("guard")]);
  return (
    <>
      <H1>Overview</H1>
      <Notice kind="warn">
        This dashboard has no login of its own. Run it on 127.0.0.1 (the default) or behind your own authenticating proxy.
      </Notice>
      <div className="grid grid-cols-2 gap-6">
        <Card title="QEDRA API (Verify, policy analysis)">
          <p className="text-sm">Status: <b>{api}</b></p>
          <p className="text-xs text-slate-500 mt-2">Set QEDRA_API_URL and QEDRA_API_TOKEN.</p>
        </Card>
        <Card title="Guard gateway (approvals, decisions, audit)">
          <p className="text-sm">Status: <b>{guard}</b></p>
          <p className="text-xs text-slate-500 mt-2">Set QEDRA_GUARD_URL and QEDRA_APPROVER_TOKEN.</p>
        </Card>
      </div>
      <Card title="What the verdicts mean">
        <ul className="text-sm space-y-1 list-disc pl-5">
          <li><b>PROVEN</b>: established by a solver, only within the scope shown in its tooltip.</li>
          <li><b>VIOLATED</b>: a concrete counterexample that reproduces as a Foundry test (downloadable PoC).</li>
          <li><b>UNKNOWN</b>: timeout or out of scope. Never treated as safe.</li>
        </ul>
      </Card>
    </>
  );
}
