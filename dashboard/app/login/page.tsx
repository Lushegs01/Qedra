import { H1, Notice } from "@/components/ui";
import { safeNext } from "@/lib/auth";

export const dynamic = "force-dynamic";

const ERRORS: Record<string, string> = {
  invalid: "Wrong user id or password.",
  locked: "Too many failed attempts for this user. Try again in 15 minutes.",
  config: "Sign-in is not configured on this server (users file or session secret). See the server log.",
};

export default async function Login({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  const sp = await searchParams;
  const error = sp.error ? ERRORS[sp.error] : undefined;
  return (
    <div className="max-w-sm">
      <H1>Sign in</H1>
      {error && <Notice kind="error">{error}</Notice>}
      <form method="post" action="/auth/login" className="space-y-3">
        <input type="hidden" name="next" value={safeNext(sp.next)} />
        <label className="block text-sm">User id
          <input name="id" autoComplete="username" required className="mt-1 block w-full rounded border px-2 py-1" />
        </label>
        <label className="block text-sm">Password
          <input name="password" type="password" autoComplete="current-password" required className="mt-1 block w-full rounded border px-2 py-1" />
        </label>
        <button type="submit" className="rounded bg-slate-900 px-3 py-1.5 text-sm text-white">Sign in</button>
      </form>
    </div>
  );
}
