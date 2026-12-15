import { H1, Notice } from "@/components/ui";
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
    <div className="max-w-sm">
      <H1>Sign in</H1>
      {error && <Notice kind="error">{error}</Notice>}
      <form method="post" action="/auth/login" className="space-y-3">
        <input type="hidden" name="next" value={next} />
        <label className="block text-sm">User id
          <input name="id" autoComplete="username" required className="mt-1 block w-full rounded border px-2 py-1" />
        </label>
        <label className="block text-sm">Password
          <input name="password" type="password" autoComplete="current-password" required className="mt-1 block w-full rounded border px-2 py-1" />
        </label>
        <label className="block text-sm">Two-factor code <span className="text-slate-500">(if enrolled)</span>
          <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} className="mt-1 block w-full rounded border px-2 py-1" />
        </label>
        <button type="submit" className="rounded bg-slate-900 px-3 py-1.5 text-sm text-white">Sign in</button>
      </form>
      {provider && (
        <div className="mt-6 border-t pt-4">
          <a href={`/auth/sso/start?next=${encodeURIComponent(next)}`} className="inline-block rounded border px-3 py-1.5 text-sm">
            Sign in with {provider.label}
          </a>
        </div>
      )}
    </div>
  );
}
