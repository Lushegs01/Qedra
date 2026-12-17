import { Forbidden, H1, Notice, Page } from "@/components/ui";
import { fileUsers, nowS, requirePage } from "@/lib/auth";
import { view } from "@/lib/accounts";
import { readStore, selfServiceOn } from "@/lib/accounts-store";
import AccountsView, { type Row } from "./accounts-view";

export const dynamic = "force-dynamic";

export default async function Accounts() {
  const { user, ok } = await requirePage("admin", "/accounts");
  if (!ok || user.selfService) return <Page><H1>Accounts</H1><Forbidden role="admin" /></Page>;
  if (!selfServiceOn())
    return (
      <Page>
        <H1>Accounts</H1>
        <Notice kind="info">
          Self-service sign-up is off. Set <code>QEDRA_DASHBOARD_ACCOUNTS_FILE</code> to a writable file path and restart the
          dashboard to let people request accounts here. People in the users file are managed by editing that file.
        </Notice>
      </Page>
    );
  let rows: Row[] = [];
  let error: string | null = null;
  try {
    const file = fileUsers();
    rows = view(readStore(), nowS()).map((a) => ({ ...a, shadowed: file.has(a.id) }));
  } catch (e) {
    console.error(`qedra-dashboard: accounts file error: ${(e as Error).message}`);
    error = "The accounts file could not be read. See the server log.";
  }
  return <Page><AccountsView initial={rows} initialError={error} /></Page>;
}
