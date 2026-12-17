import Link from "next/link";
import { redirect } from "next/navigation";
import { Notice } from "@/components/ui";
import { currentUser } from "@/lib/auth";
import { selfServiceOn } from "@/lib/accounts-store";
import { Password } from "../login/fields";
import { AuthShell, field, submit } from "../login/shell";

export const dynamic = "force-dynamic";

const ERRORS: Record<string, string> = {
  id: "User ids are 3 to 64 characters: lowercase letters, digits, dot, dash or underscore, starting with a letter or digit.",
  name: "Give your name (at most 80 characters).",
  mismatch: "The two passwords do not match.",
  weak: "Use a password of at least 12 characters.",
  taken: "That user id is taken. Choose another.",
  full: "Too many accounts are waiting for approval. Try again later, or ask your QEDRA administrator.",
  busy: "Too many sign-ups in the last hour. Try again later.",
  config: "Sign-up is not working on this server. Ask your QEDRA administrator to check the server log.",
};

export default async function SignUp({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  if (!selfServiceOn()) redirect("/login?error=signup_off");
  if (await currentUser()) redirect("/");
  const sp = await searchParams;
  const error = sp.error ? ERRORS[sp.error] : undefined;
  return (
    <AuthShell
      title="Create your account"
      subtitle="An administrator approves new accounts and chooses what each one can do."
      footer={<>Already have an account? <Link href="/login" className="font-medium text-ink underline-offset-4 hover:underline">Sign in</Link></>}
    >
      {error && <Notice kind="error">{error}</Notice>}
      <form method="post" action="/auth/signup" className="space-y-5">
        <label className="block text-sm font-medium">Full name
          <input name="name" autoComplete="name" required maxLength={80} defaultValue={sp.name ?? ""} placeholder="Your name" className={field} />
        </label>
        <label className="block text-sm font-medium">User id
          <input name="id" autoComplete="username" required minLength={3} maxLength={64} pattern="[a-z0-9][a-z0-9._\-]{2,63}"
            defaultValue={sp.id ?? ""} placeholder="e.g. amaka.obi" aria-describedby="id-help" className={field} />
          <span id="id-help" className="mt-1.5 block text-xs font-normal text-muted">Lowercase letters, digits, dot, dash or underscore. You sign in with this.</span>
        </label>
        <label className="block text-sm font-medium">Password
          <Password fresh />
        </label>
        <label className="block text-sm font-medium">Confirm password
          <Password name="confirm" fresh placeholder="Type it again" />
        </label>
        <button type="submit" className={submit}>Request account</button>
      </form>
    </AuthShell>
  );
}
