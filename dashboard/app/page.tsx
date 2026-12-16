import { requirePage } from "@/lib/auth";
import { configured, json } from "@/lib/backend";
import { hasRole, type User } from "@/lib/session";
import { Badge, Dot, H1, Info, Page, type Tone } from "@/components/ui";

export const dynamic = "force-dynamic";

type Probe = { text: string; tone: Tone };

async function probe(b: "api" | "guard", user: User): Promise<Probe> {
  if (b === "guard" && !hasRole(user, "approver") && !hasRole(user, "auditor")) return { text: "not used by your roles", tone: "neutral" };
  if (!configured(b, user)) return { text: "not configured", tone: "warn" };
  try {
    if (b === "api") await json("api", "/v1/jobs", user);
    else await json("guard", hasRole(user, "approver") ? "/v1/held" : "/v1/audit/verify", user);
    return { text: "connected", tone: "good" };
  } catch (e) {
    return { text: `error: ${(e as Error).message}`, tone: "bad" };
  }
}

function Service({ title, p, setup }: { title: string; p: Probe; setup: string }) {
  return (
    <section className="border-b border-line p-7 lg:border-b-0 lg:[&:not(:last-child)]:border-r">
      <h2 className="mb-5 text-[17px] font-semibold">{title}</h2>
      <Info rows={[["Status", <span key="s" className="inline-flex items-center gap-2.5"><Dot tone={p.tone} label={p.text} />{p.text}</span>], ["Setup", <span key="e" className="text-sm text-muted">{setup}</span>]]} />
    </section>
  );
}

export default async function Overview() {
  const { user } = await requirePage("viewer", "/");
  const [api, guard] = await Promise.all([probe("api", user), probe("guard", user)]);
  return (
    <Page>
      <H1>Overview</H1>
      <p className="-mt-4 mb-7 text-muted">Signed in as <b className="text-text">{user.name}</b> ({user.id}) · roles: {user.roles.join(", ")}</p>
      <div className="mb-6 grid grid-cols-1 overflow-hidden rounded-xl border border-line bg-panel lg:grid-cols-2">
        <Service title="QEDRA API · Verify, policy analysis" p={api} setup="QEDRA_API_URL and QEDRA_API_TOKEN" />
        <Service title="Guard gateway · approvals, decisions, audit" p={guard} setup="QEDRA_GUARD_URL, and a Guard approver token per user (guard_token_env in the users file)" />
      </div>
      <section className="rounded-xl border border-line bg-panel p-7">
        <h2 className="mb-5 text-[17px] font-semibold">What the verdicts mean</h2>
        <ul className="space-y-4 text-[15px]">
          <li className="flex gap-4"><span className="w-28 shrink-0"><Badge value="PROVEN" /></span><span>Established by a solver, only within the scope shown in its tooltip.</span></li>
          <li className="flex gap-4"><span className="w-28 shrink-0"><Badge value="VIOLATED" /></span><span>A concrete counterexample that reproduces as a Foundry test (downloadable PoC).</span></li>
          <li className="flex gap-4"><span className="w-28 shrink-0"><Badge value="UNKNOWN" /></span><span>Timeout or out of scope. Never treated as safe.</span></li>
        </ul>
      </section>
    </Page>
  );
}
