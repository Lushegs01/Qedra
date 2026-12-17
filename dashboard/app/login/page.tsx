import Link from "next/link";
import { Notice } from "@/components/ui";
import { safeNext, sso } from "@/lib/auth";
import { selfServiceOn } from "@/lib/accounts-store";
import { Forgot, Password } from "./fields";
import { AuthShell, field, submit } from "./shell";

export const dynamic = "force-dynamic";

const ERRORS: Record<string, string> = {
  invalid: "Wrong user id, password or two-factor code.",
  locked: "Too many failed attempts for this user. Try again in 15 minutes.",
  pending: "Your account is waiting for an administrator to approve it. You can sign in once they have.",
  disabled: "This account has been disabled. Ask your QEDRA administrator.",
  signup_off: "Self-service sign-up is not turned on for this dashboard. Ask your QEDRA administrator to add you.",
  config: "Sign-in is not configured on this server (users file or session secret). See the server log.",
  sso_off: "Single sign-on is not configured on this server.",
  sso_failed: "Single sign-on did not complete. Try again, or ask an administrator to check the server log.",
  sso_unknown: "Your identity provider signed you in, but that identity is not a dashboard user. Ask an administrator to add it.",
};

const NOTICES: Record<string, string> = {
  requested: "Account requested. An administrator has to approve it and choose your roles before you can sign in.",
  reset: "Password changed. Sign in with your new password.",
};

export default async function Login({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  const sp = await searchParams;
  const error = sp.error ? ERRORS[sp.error] : undefined;
  const notice = sp.notice ? NOTICES[sp.notice] : undefined;
  const next = safeNext(sp.next);
  const provider = sso();
  const signup = selfServiceOn();
  return (
    <AuthShell
      title="Welcome back"
      subtitle="Sign in to review scans, approvals and decisions."
      footer={signup
        ? <>No account yet? <Link href="/signup" className="font-medium text-ink underline-offset-4 hover:underline">Create one</Link></>
        : <>No account yet? <span className="font-medium text-ink">Ask your QEDRA administrator</span> to add you.</>}
    >
      {error && <Notice kind="error">{error}</Notice>}
      {!error && notice && <Notice kind="success">{notice}</Notice>}
      <form method="post" action="/auth/login" className="space-y-5">
        <input type="hidden" name="next" value={next} />
        <label className="block text-sm font-medium">User id
          <input name="id" autoComplete="username" required placeholder="Your user id" className={field} />
        </label>
        <label className="block text-sm font-medium">Password
          <Password />
        </label>
        <label className="block text-sm font-medium">Two-factor code <span className="font-normal text-muted">(if enrolled)</span>
          <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} placeholder="6 digits" className={field} />
        </label>
        <Forgot selfService={signup} />
        <button type="submit" className={submit}>Sign in</button>
      </form>
      {provider && (
        <>
          <div className="my-8 flex items-center gap-4 text-sm text-faint"><span className="h-px flex-1 bg-line" />Or continue with<span className="h-px flex-1 bg-line" /></div>
          <a href={`/auth/sso/start?next=${encodeURIComponent(next)}`}
            className="flex w-full items-center justify-center gap-3 border border-line py-4 text-[15px] font-medium hover:border-ink">
            <svg viewBox="0 0 24 24" className="size-5" fill="currentColor" aria-hidden="true"><path d="M7 14a3 3 0 1 1 2.8-4H21v3h-2v2h-3v-2H9.8A3 3 0 0 1 7 14Zm0-2a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z" /></svg>
            Continue with {provider.label}
          </a>
        </>
      )}
    </AuthShell>
  );
}
