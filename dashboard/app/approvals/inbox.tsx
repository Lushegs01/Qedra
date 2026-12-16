"use client";
import { useCallback, useEffect, useState } from "react";
import { Icon } from "@/components/icons";
import { EmptyPane, ListGroup, ListRow, Split, Tabs } from "@/components/split";
import { Badge, btn, btnDanger, btnGhost, Info, Notice, Panel } from "@/components/ui";

type Held = { action_id: string; tool: string; actor: string; required_roles: string[]; decision: Record<string, unknown> };
type Done = { id: string; tool: string; actor: string; text: string; ok: boolean; gist: string };

const fired = (d: Record<string, unknown>): string[] => {
  const f = d.fired;
  return Array.isArray(f) ? f.map((x) => (typeof x === "object" && x && "text" in x ? String((x as { text: unknown }).text) : String(x))) : [];
};

const show = (v: unknown) => (typeof v === "number" ? v.toLocaleString("en") : typeof v === "object" && v !== null ? JSON.stringify(v) : String(v));

/** The call's inputs as Guard recorded them (masked where the policy says so): on the decision, or on its evidence. */
function inputsOf(d: Record<string, unknown>): [string, unknown][] {
  const direct = d.inputs;
  if (direct && typeof direct === "object") return Object.entries(direct as Record<string, unknown>);
  const ev = Array.isArray(d.evidence) ? d.evidence : [];
  for (const e of ev) {
    const i = e && typeof e === "object" ? (e as { inputs?: unknown }).inputs : undefined;
    if (i && typeof i === "object") return Object.entries(i as Record<string, unknown>);
  }
  return [];
}

/** A short line that tells held actions of the same tool apart. */
const rank = (k: string) => (/amount|value|sum/i.test(k) ? 0 : /^(to|recipient|beneficiary|destination)$/i.test(k) ? 1 : 2);
const gist = (h: Held) => inputsOf(h.decision).filter(([k]) => k !== "reference").sort(([a], [b]) => rank(a) - rank(b)).slice(0, 2)
  .map(([k, v]) => (rank(k) === 0 ? show(v) : `${k} ${show(v)}`)).join(" · ") || `by ${h.actor}`;

/** Approving or rejecting takes two clicks: the first arms the button and says what will happen. */
function Confirmed({ cls, label, confirm, busy, onGo, icon }: { cls: string; label: string; confirm: string; busy: boolean; onGo: () => void; icon?: React.ReactNode }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 5000);
    return () => clearTimeout(t);
  }, [armed]);
  return (
    <button className={cls} disabled={busy} aria-live="polite" onClick={() => (armed ? (setArmed(false), onGo()) : setArmed(true))}>
      {icon}{armed ? confirm : label}
    </button>
  );
}

function Detail({ h, busy, act }: { h: Held; busy: boolean; act: (h: Held, what: "approve" | "reject") => void }) {
  const [tab, setTab] = useState<"overview" | "rules" | "record">("overview");
  const rules = fired(h.decision);
  const inputs = inputsOf(h.decision);
  return (
    <>
      <Tabs value={tab} onChange={setTab} tabs={[["overview", "Overview"], ["rules", "Rules fired", rules.length], ["record", "Decision record"]]} />
      {tab === "overview" && (
        <>
          <div className="grid grid-cols-1 xl:grid-cols-2">
            <Panel title="Action" className="xl:border-r">
              <Info rows={[
                ["Tool", <span key="t" className="font-mono text-sm">{h.tool}</span>],
                ["Started by", h.actor],
                ["Needs", h.required_roles.join(" and ") || "any approver"],
                ["Verdict", <Badge key="v" value="hold" />],
                ["Action id", <span key="i" className="font-mono text-xs">{h.action_id}</span>],
              ]} />
              <div className="mt-7 flex flex-wrap gap-2">
                <Confirmed cls={btn} label="Approve" confirm="Click again to approve" busy={busy} onGo={() => act(h, "approve")} />
                <Confirmed cls={btnDanger} label="Reject" confirm="Click again to reject" busy={busy} onGo={() => act(h, "reject")} icon={<Icon name="power" className="size-4" />} />
              </div>
            </Panel>
            <Panel title="Inputs">
              {inputs.length === 0 ? <p className="text-sm text-muted">The decision record carries no inputs.</p> : (
                <Info rows={inputs.map(([k, v]) => [k, <span key={k} className="font-mono text-sm">{show(v)}</span>])} />
              )}
              <p className="mt-6 text-xs text-muted">Inputs are masked where the policy says so.</p>
            </Panel>
          </div>
          <Panel title="Why it is held">
            {rules.length === 0 ? <p className="text-sm text-muted">No rule text in the record.</p> : (
              <ul className="space-y-2">{rules.map((f, i) => <li key={i} className="rounded-md bg-warn-bg px-3 py-2 font-mono text-[13px] text-warn">{f}</li>)}</ul>
            )}
            <p className="mt-5 text-sm text-muted">
              Approving does not simply release the call: the engine re-decides it against the current policy, aggregates and facts.
              The approver may not be the actor who started the action (maker-checker).
            </p>
          </Panel>
        </>
      )}
      {tab === "rules" && (
        <Panel>
          {rules.length === 0 ? <p className="text-sm text-muted">No rule text in the record.</p> : (
            <ol className="list-decimal space-y-2 pl-5">{rules.map((f, i) => <li key={i} className="font-mono text-sm">{f}</li>)}</ol>
          )}
        </Panel>
      )}
      {tab === "record" && <Panel><pre className="overflow-x-auto rounded-lg bg-canvas p-4 text-xs">{JSON.stringify(h.decision, null, 2)}</pre></Panel>}
    </>
  );
}

export default function Inbox() {
  const [items, setItems] = useState<Held[]>([]);
  const [err, setErr] = useState("");
  const [done, setDone] = useState<Done[]>([]);
  const [busy, setBusy] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/guard/v1/held");
      const j = await res.json();
      if (!res.ok) return setErr(String(j.detail ?? res.statusText));
      setErr("");
      setItems(j as Held[]);
      window.dispatchEvent(new CustomEvent("qedra:held", { detail: (j as Held[]).length }));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);

  async function act(h: Held, what: "approve" | "reject") {
    const id = h.action_id;
    setBusy(id);
    const res = await fetch(`/api/guard/v1/held/${encodeURIComponent(id)}/${what}`, { method: "POST" });
    const j = await res.json();
    setBusy("");
    // Approval re-decides against current policy and state (spec 5.4); show exactly what the engine said.
    const text = res.ok ? `${what === "approve" ? "Approved" : "Rejected"}: verdict ${j.verdict}${j.reason ? ` (${j.reason})` : ""}`
      : `${res.status}: ${String(j.detail ?? j.reason ?? res.statusText)}${j.verdict ? ` — verdict ${j.verdict}` : ""}`;
    setSel(id); // show the engine's re-decision for this action, even when it was selected by default
    setDone((d) => [{ id, tool: h.tool, actor: h.actor, gist: gist(h), text, ok: res.ok && j.verdict === "allow" }, ...d].slice(0, 20));
    load();
  }

  const current = items.find((h) => h.action_id === sel) ?? (sel === null ? items[0] : undefined);
  const decided = done.find((d) => d.id === sel);

  const list = (
    <div className="flex-1 overflow-y-auto">
      {err && <div className="px-6 pt-6"><Notice kind="error">{err}</Notice></div>}
      <ListGroup title="Held" count={items.length} empty={loaded ? "Nothing is waiting." : "Loading…"}>
        {items.map((h) => (
          <ListRow key={h.action_id} onClick={() => setSel(h.action_id)} selected={current?.action_id === h.action_id && !decided}
            title={h.tool} sub={gist(h)} chip={h.required_roles.join(" + ") || "approver"} tone="warn" toneLabel="Held for approval" />
        ))}
      </ListGroup>
      <ListGroup title="Decided" count={done.length} empty="Decisions you make here appear in this list.">
        {done.map((d) => (
          <ListRow key={d.id} onClick={() => setSel(d.id)} selected={sel === d.id} title={d.tool} sub={d.gist}
            chip={d.ok ? "allowed" : "not allowed"} tone={d.ok ? "good" : "bad"} toneLabel={d.text} />
        ))}
      </ListGroup>
      <div className="px-6 pb-6"><button className={`${btnGhost} w-full`} onClick={load}><Icon name="refresh" className="size-4" />Refresh</button></div>
    </div>
  );

  let detail: React.ReactNode;
  if (decided) {
    detail = (
      <Panel title="The engine's re-decision">
        <Notice kind={decided.ok ? "info" : "warn"}>{decided.text}</Notice>
        <Info rows={[["Tool", <span key="t" className="font-mono text-sm">{decided.tool}</span>], ["Started by", decided.actor], ["Action id", <span key="i" className="font-mono text-xs">{decided.id}</span>]]} />
      </Panel>
    );
  } else if (current) {
    detail = <Detail key={current.action_id} h={current} busy={busy === current.action_id} act={act} />;
  } else {
    detail = <EmptyPane title={items.length ? "Select a held action" : "Nothing is waiting"}>Held actions appear here within 5 s of being held.</EmptyPane>;
  }

  return <Split list={list}>{detail}</Split>;
}
