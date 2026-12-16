import { Logo } from "@/components/logo";
import { Notice } from "@/components/ui";
import { safeNext, sso } from "@/lib/auth";
import Facets from "./facets";
import { Forgot, Password } from "./fields";
import Story from "./story";

export const dynamic = "force-dynamic";

const ERRORS: Record<string, string> = {
  invalid: "Wrong user id, password or two-factor code.",
  locked: "Too many failed attempts for this user. Try again in 15 minutes.",
  config: "Sign-in is not configured on this server (users file or session secret). See the server log.",
  sso_off: "Single sign-on is not configured on this server.",
  sso_failed: "Single sign-on did not complete. Try again, or ask an administrator to check the server log.",
  sso_unknown: "Your identity provider signed you in, but that identity is not a dashboard user. Ask an administrator to add it.",
};

const field = "mt-2 block w-full border border-line bg-panel px-4 py-3.5 text-[15px] outline-none placeholder:text-faint focus:border-ink";

/** The public site, if the deployment names one (QEDRA_SITE_URL); only http(s) links are shown. */
function siteUrl(): string | null {
  const u = process.env.QEDRA_SITE_URL;
  if (!u) return null;
  try {
    return ["http:", "https:"].includes(new URL(u).protocol) ? u : null;
  } catch {
    return null;
  }
}

export default async function Login({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  const sp = await searchParams;
  const error = sp.error ? ERRORS[sp.error] : undefined;
  const next = safeNext(sp.next);
  const provider = sso();
  const site = siteUrl();
  return (
    <div className="flex min-h-screen bg-ink">
      {/* Story side: logo, way back to the site, and the rotating headline, over the backdrop. */}
      <div className="relative hidden min-h-screen flex-1 flex-col justify-between overflow-hidden p-14 lg:flex">
        <Facets />
        <div className="relative flex items-center justify-between text-paper">
          <Logo />
          {site && (
            <a href={site} className="flex items-center gap-2 text-sm text-paper/85 hover:text-paper">
              <svg viewBox="0 0 24 24" className="size-4" fill="currentColor" aria-hidden="true"><path d="M10 6 4 12l6 6 1.4-1.4L7.8 13H20v-2H7.8l3.6-3.6L10 6Z" /></svg>
              Back to website
            </a>
          )}
        </div>
        <div className="relative"><Story /></div>
      </div>
      {/* Form side: a card inset over the backdrop. */}
      <div className="flex w-full items-stretch bg-panel sm:bg-ink sm:p-4 lg:w-[46%] lg:max-w-[720px] lg:p-5">
        <div className="flex w-full flex-col justify-center bg-panel px-8 py-12 sm:px-16 lg:px-20">
          <div className="mb-10 text-ink lg:hidden"><Logo /></div>
          <h1 className="text-[40px] font-semibold leading-tight tracking-[-0.03em]">Welcome back</h1>
          <p className="mt-2 text-[16px] text-muted">Sign in to review scans, approvals and decisions.</p>
          <div className="mt-10">
            {error && <Notice kind="error">{error}</Notice>}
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
              <Forgot />
              <button type="submit" className="block w-full bg-ink py-4 text-[15px] font-semibold text-paper transition-colors hover:bg-forest-2 focus-visible:outline-lime">
                Sign in
              </button>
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
          </div>
          <p className="mt-10 text-center text-sm text-muted">No account yet? <span className="font-medium text-ink">Ask your QEDRA administrator</span> to add you.</p>
        </div>
      </div>
    </div>
  );
}
