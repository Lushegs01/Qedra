import { Mark } from "@/components/logo";
import { btn, btnGhost, input, Notice } from "@/components/ui";
import { safeNext, sso } from "@/lib/auth";

export const dynamic = "force-dynamic";

const ERRORS: Record<string, string> = {
  invalid: "Wrong user id, password or two-factor code.",
  locked: "Too many failed attempts for this user. Try again in 15 minutes.",
  config: "Sign-in is not configured on this server (users file or session secret). See the server log.",
  sso_off: "Single sign-on is not configured on this server.",
  sso_failed: "Single sign-on did not complete. Try again, or ask an administrator to check the server log.",
  sso_unknown: "Your identity provider signed you in, but that identity is not a dashboard user. Ask an administrator to add it.",
};

export default async function Login({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  const sp = await searchParams;
  const error = sp.error ? ERRORS[sp.error] : undefined;
  const next = safeNext(sp.next);
  const provider = sso();
  return (
    <div className="w-full max-w-sm">
      <div className="mb-10 flex flex-col items-center gap-4 text-paper">
        <Mark className="size-16" title="QEDRA" />
        <span className="text-[28px] font-semibold leading-none tracking-[-0.04em]">qedra</span>
      </div>
      <div className="bg-panel p-8">
        <h1 className="mb-6 text-[24px] font-semibold tracking-tight">Sign in</h1>
        {error && <Notice kind="error">{error}</Notice>}
        <form method="post" action="/auth/login" className="space-y-4">
          <input type="hidden" name="next" value={next} />
          <label className="block text-sm font-medium">User id
            <input name="id" autoComplete="username" required className={input} />
          </label>
          <label className="block text-sm font-medium">Password
            <input name="password" type="password" autoComplete="current-password" required className={input} />
          </label>
          <label className="block text-sm font-medium">Two-factor code <span className="font-normal text-muted">(if enrolled)</span>
            <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} className={input} />
          </label>
          <button type="submit" className={`${btn} w-full py-3.5`}>Sign in</button>
        </form>
        {provider && (
          <div className="mt-6 border-t border-line pt-6">
            <a href={`/auth/sso/start?next=${encodeURIComponent(next)}`} className={`${btnGhost} w-full`}>
              Sign in with {provider.label}
            </a>
          </div>
        )}
      </div>
    </div>
  );
}
