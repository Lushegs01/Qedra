import { requirePage } from "@/lib/auth";
import { configured, json } from "@/lib/backend";
import { hasRole, type User } from "@/lib/session";
import { Card, H1, Notice } from "@/components/ui";

export const dynamic = "force-dynamic";

async function probe(b: "api" | "guard", user: User): Promise<string> {
  if (b === "guard" && !hasRole(user, "approver") && !hasRole(user, "auditor")) return "not used by your roles";
  if (!configured(b, user)) return "not configured";
  try {
    if (b === "api") await json("api", "/v1/jobs", user);
    else await json("guard", hasRole(user, "approver") ? "/v1/held" : "/v1/audit/verify", user);
    return "connected";
  } catch (e) {
    return `error: ${(e as Error).message}`;
  }
}

export default async function Overview() {
  const { user } = await requirePage("viewer", "/");
  const [api, guard] = await Promise.all([probe("api", user), probe("guard", user)]);
  return (
    <>
      <H1>Overview</H1>
      <p className="text-sm text-slate-600 mb-4">Signed in as <b>{user.name}</b> ({user.id}); roles: {user.roles.join(", ")}.</p>
      <div className="grid grid-cols-2 gap-6">
        <Card title="QEDRA API (Verify, policy analysis)">
          <p className="text-sm">Status: <b>{api}</b></p>
          <p className="text-xs text-slate-500 mt-2">Set QEDRA_API_URL and QEDRA_API_TOKEN.</p>
        </Card>
        <Card title="Guard gateway (approvals, decisions, audit)">
          <p className="text-sm">Status: <b>{guard}</b></p>
          <p className="text-xs text-slate-500 mt-2">Set QEDRA_GUARD_URL, and a Guard approver token per user (guard_token_env in the users file).</p>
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
