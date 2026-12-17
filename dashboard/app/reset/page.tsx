import Link from "next/link";
import type { Metadata } from "next";
import { Notice } from "@/components/ui";
import { nowS } from "@/lib/auth";
import { resetTarget } from "@/lib/accounts";
import { readStore, selfServiceOn } from "@/lib/accounts-store";
import { Password } from "../login/fields";
import { AuthShell, submit } from "../login/shell";

export const dynamic = "force-dynamic";
// The link carries a secret: never send it on to another site. Not "no-referrer": with it Chromium sends
// `Origin: null` on the form post, which the same-origin check refuses (D-158).
export const metadata: Metadata = { referrer: "same-origin" };

const ERRORS: Record<string, string> = {
  mismatch: "The two passwords do not match.",
  weak: "Use a password of at least 12 characters.",
  busy: "Too many reset attempts. Try again in a few minutes.",
  config: "Password reset is not working on this server. Ask your QEDRA administrator to check the server log.",
};

export default async function Reset({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  const sp = await searchParams;
  const token = sp.token ?? "";
  let who: { id: string; name: string } | null = null;
  try {
    const a = selfServiceOn() && token ? resetTarget(readStore(), token, nowS()) : null;
    who = a && { id: a.id, name: a.name };
  } catch (e) {
    console.error(`qedra-dashboard: reading the accounts file failed: ${(e as Error).message}`);
  }
  const back = <>Remembered it? <Link href="/login" className="font-medium text-ink underline-offset-4 hover:underline">Sign in</Link></>;
  if (!who)
    return (
      <AuthShell title="Link expired" subtitle="This reset link is invalid, has been used or has expired." footer={back}>
        <Notice kind="warn">Reset links work once and expire 30 minutes after they are issued. Ask your QEDRA administrator for a new one.</Notice>
      </AuthShell>
    );
  const error = sp.error ? ERRORS[sp.error] : undefined;
  return (
    <AuthShell title="Choose a new password" subtitle={`For ${who.name} (${who.id}). Setting it signs this account out everywhere.`} footer={back}>
      {error && <Notice kind="error">{error}</Notice>}
      <form method="post" action="/auth/reset" className="space-y-5">
        <input type="hidden" name="token" value={token} />
        <input type="text" name="username" autoComplete="username" value={who.id} readOnly hidden />
        <label className="block text-sm font-medium">New password
          <Password fresh />
        </label>
        <label className="block text-sm font-medium">Confirm new password
          <Password name="confirm" fresh placeholder="Type it again" />
        </label>
        <button type="submit" className={submit}>Set new password</button>
      </form>
    </AuthShell>
  );
}
