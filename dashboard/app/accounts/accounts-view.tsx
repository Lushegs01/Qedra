"use client";
import { useState } from "react";
import { btn, btnDanger, btnGhost, H1, Notice, Panel } from "@/components/ui";
import type { AccountView } from "@/lib/accounts";

export type Row = AccountView & { shadowed: boolean };

const ROLES = [
  { id: "viewer", label: "Viewer", hint: "sees scans" },
  { id: "scanner", label: "Scanner", hint: "starts scans" },
  { id: "policy_editor", label: "Policy editor", hint: "edits policies" },
] as const;

const when = (s: number) => new Date(s * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

function RolePicker({ value, onChange, name }: { value: string[]; onChange: (v: string[]) => void; name: string }) {
  return (
    <fieldset className="flex flex-wrap gap-2">
      <legend className="sr-only">Roles for {name}</legend>
      {ROLES.map((r) => {
        const on = value.includes(r.id);
        return (
          <label key={r.id} title={r.hint}
            className={`flex cursor-pointer items-center gap-2 border px-3 py-1.5 text-sm ${on ? "border-ink bg-ink text-paper" : "border-line bg-panel text-text hover:border-ink"}`}>
            <input type="checkbox" className="sr-only" checked={on}
              onChange={() => onChange(on ? value.filter((x) => x !== r.id) : [...value, r.id])} />
            <span aria-hidden="true" className={`size-2.5 ${on ? "bg-lime" : "border border-line"}`} />
            {r.label}
          </label>
        );
      })}
    </fieldset>
  );
}

/** A button that asks for a second click within 5 seconds before it acts. */
function Confirm({ label, armed: armedLabel, className, onConfirm, disabled }: { label: string; armed: string; className: string; onConfirm: () => void; disabled?: boolean }) {
  const [armed, setArmed] = useState(false);
  return (
    <button type="button" disabled={disabled} className={className}
      onClick={() => {
        if (armed) { setArmed(false); onConfirm(); return; }
        setArmed(true);
        setTimeout(() => setArmed(false), 5000);
      }}>
      {armed ? armedLabel : label}
    </button>
  );
}

function AccountRow({ a, busy, act }: { a: Row; busy: boolean; act: (op: string, id: string, roles?: string[]) => void }) {
  const [roles, setRoles] = useState<string[]>(a.status === "active" ? a.roles : ["viewer"]);
  const changed = a.status === "active" && (roles.length !== a.roles.length || roles.some((r) => !a.roles.includes(r as never)));
  return (
    <li className="grid gap-4 border-b border-line px-7 py-5 last:border-b-0 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
      <div className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-3">
          <span className="font-semibold">{a.name}</span>
          <span className="font-mono text-sm text-muted">{a.id}</span>
          {a.resetPending && <span className="bg-warn-bg px-2 py-0.5 text-xs text-warn">reset link out</span>}
          {a.shadowed && <span className="bg-bad-bg px-2 py-0.5 text-xs text-bad">ignored: the users file has this id</span>}
        </div>
        <div className="mt-1 text-sm text-muted">
          Requested {when(a.created)}
          {a.decided_by && a.decided_at ? ` · last changed by ${a.decided_by}, ${when(a.decided_at)}` : ""}
        </div>
        <div className="mt-3"><RolePicker value={roles} onChange={setRoles} name={a.name} /></div>
      </div>
      <div className="flex flex-wrap gap-2 lg:justify-end">
        {a.status === "pending" && (
          <>
            <button type="button" disabled={busy || !roles.length} className={btn} onClick={() => act("activate", a.id, roles)}>Approve</button>
            <Confirm label="Reject" armed="Confirm reject" className={btnDanger} disabled={busy} onConfirm={() => act("delete", a.id)} />
          </>
        )}
        {a.status === "active" && (
          <>
            {changed && <button type="button" disabled={busy || !roles.length} className={btn} onClick={() => act("activate", a.id, roles)}>Save roles</button>}
            <button type="button" disabled={busy} className={btnGhost} onClick={() => act("reset", a.id)}>Reset link</button>
            <Confirm label="Disable" armed="Confirm disable" className={btnDanger} disabled={busy} onConfirm={() => act("disable", a.id)} />
          </>
        )}
        {a.status === "disabled" && (
          <>
            <button type="button" disabled={busy || !roles.length} className={btnGhost} onClick={() => act("activate", a.id, roles)}>Re-enable</button>
            <Confirm label="Delete" armed="Confirm delete" className={btnDanger} disabled={busy} onConfirm={() => act("delete", a.id)} />
          </>
        )}
      </div>
    </li>
  );
}

function Link({ link, who, onClose }: { link: string; who: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div role="status" className="mb-6 border border-ink bg-panel p-5">
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="font-semibold">Reset link for {who}</div>
          <p className="mt-1 text-sm text-muted">Shown once. It works once and expires in 30 minutes. Send it to them privately, not in a shared channel.</p>
        </div>
        <button type="button" onClick={onClose} className="text-sm text-muted hover:text-ink">Close</button>
      </div>
      <div className="mt-3 flex gap-2">
        <input readOnly value={link} onFocus={(e) => e.currentTarget.select()} aria-label="Reset link"
          className="min-w-0 flex-1 border border-line bg-canvas px-3 py-2 font-mono text-xs" />
        <button type="button" className={btn}
          onClick={async () => { await navigator.clipboard.writeText(link); setCopied(true); }}>
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
    </div>
  );
}

export default function AccountsView({ initial, initialError }: { initial: Row[]; initialError: string | null }) {
  const [rows, setRows] = useState(initial);
  const [error, setError] = useState(initialError);
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState<{ link: string; who: string } | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function act(op: string, id: string, roles?: string[]) {
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      const res = await fetch("/auth/accounts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op, id, roles }) });
      const body = (await res.json()) as { accounts?: Row[]; link?: string; detail?: string };
      if (!res.ok) throw new Error(body.detail ?? res.statusText);
      setRows(body.accounts ?? []);
      const name = rows.find((r) => r.id === id)?.name ?? id;
      if (body.link) setLink({ link: body.link, who: name });
      else setDone({ activate: `${name} is active.`, disable: `${name} is disabled and signed out.`, delete: `${name} was removed.` }[op] ?? null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const groups = [
    { status: "pending", title: "Waiting for approval", empty: "Nobody is waiting." },
    { status: "active", title: "Active", empty: "No self-service accounts are active yet." },
    { status: "disabled", title: "Disabled", empty: null },
  ] as const;
  const pending = rows.filter((r) => r.status === "pending").length;

  return (
    <>
      <H1 count={pending || undefined}>Accounts</H1>
      <p className="-mt-2 mb-6 max-w-3xl text-sm text-muted">
        People who signed up on this dashboard. Approving gives them the roles you pick; they can hold viewer, scanner
        and policy editor. Approvers, auditors and admins need their own Guard token, so they are added in the users file.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
      {done && <Notice kind="success">{done}</Notice>}
      {link && <Link link={link.link} who={link.who} onClose={() => setLink(null)} />}
      <div className="space-y-6">
        {groups.map((g) => {
          const list = rows.filter((r) => r.status === g.status);
          if (!list.length && !g.empty) return null;
          return (
            <Panel key={g.status} title={<>{g.title} <span className="font-normal text-muted">{list.length}</span></>}>
              {list.length
                ? <ul className="-mx-7 -mb-7 border-t border-line">{list.map((a) => <AccountRow key={`${a.id}:${a.status}:${a.decided_at ?? 0}`} a={a} busy={busy} act={act} />)}</ul>
                : <p className="text-sm text-muted">{g.empty}</p>}
            </Panel>
          );
        })}
      </div>
    </>
  );
}
