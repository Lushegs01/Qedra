import type { ReactNode } from "react";
import { Logo } from "@/components/logo";
import Facets from "./facets";
import Story from "./story";

export const field = "mt-2 block w-full border border-line bg-panel px-4 py-3.5 text-[15px] outline-none placeholder:text-faint focus:border-ink";
export const submit = "block w-full bg-ink py-4 text-[15px] font-semibold text-paper transition-colors hover:bg-forest-2 focus-visible:outline-lime";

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

/** The two-panel frame shared by sign-in, sign-up and password reset: the story side, then a card with the form. */
export function AuthShell({ title, subtitle, children, footer }: { title: string; subtitle: string; children: ReactNode; footer?: ReactNode }) {
  const site = siteUrl();
  return (
    <div className="flex min-h-screen bg-ink">
      {/* Story side: logo, way back to the site, and the rotating headline, over the backdrop. */}
      <div className="relative hidden min-h-screen flex-1 flex-col justify-between overflow-hidden p-14 lg:flex">
        <Facets />
        <div className="relative flex items-center justify-between text-paper">
          <a href="/login" aria-label="QEDRA sign-in"><Logo /></a>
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
          <h1 className="text-[40px] font-semibold leading-tight tracking-[-0.03em]">{title}</h1>
          <p className="mt-2 text-[16px] text-muted">{subtitle}</p>
          <div className="mt-10">{children}</div>
          {footer && <p className="mt-10 text-center text-sm text-muted">{footer}</p>}
        </div>
      </div>
    </div>
  );
}
