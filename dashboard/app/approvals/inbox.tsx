"use client";
import { useCallback, useEffect, useState } from "react";
import { Badge, btn, btnGhost, Card, Notice } from "@/components/ui";

type Held = { action_id: string; tool: string; actor: string; required_roles: string[]; decision: Record<string, unknown> };

export default function Inbox() {
  const [items, setItems] = useState<Held[]>([]);
  const [err, setErr] = useState("");
  const [done, setDone] = useState<{ id: string; tool: string; text: string; ok: boolean }[]>([]);
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    const res = await fetch("/api/guard/v1/held");
    const j = await res.json();
    if (!res.ok) return setErr(String(j.detail ?? res.statusText));
    setErr("");
    setItems(j as Held[]);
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
    setDone((d) => [{ id, tool: h.tool, text, ok: res.ok && j.verdict === "allow" }, ...d].slice(0, 20));
    load();
  }

  const fired = (d: Record<string, unknown>) => {
    const f = d.fired;
    return Array.isArray(f) ? f.map((x) => (typeof x === "object" && x && "text" in x ? String((x as { text: unknown }).text) : String(x))) : [];
  };

  return (
    <>
      {err && <Notice kind="error">{err}</Notice>}
      <Notice>
        Approving does not simply release the call: the engine re-decides it against the current policy, aggregates and facts.
        The approver may not be the actor who started the action (maker-checker).
      </Notice>
      <Card title={`Held for approval (${items.length})`} right={<button className={btnGhost} onClick={load}>Refresh</button>}>
        {items.length === 0 && <p className="text-sm text-slate-500">Nothing is waiting.</p>}
        {items.map((h) => (
          <div key={h.action_id} className="border-t border-slate-100 py-3 text-sm">
            <div className="flex items-center gap-3">
              <Badge value="hold" />
              <span className="font-mono">{h.tool}</span>
              <span className="text-slate-500">by {h.actor}</span>
              <span className="text-slate-500">needs: {h.required_roles.join(" AND ")}</span>
              <span className="flex-1" />
              <button className={btn} disabled={busy === h.action_id} onClick={() => act(h, "approve")}>Approve</button>
              <button className={btnGhost} disabled={busy === h.action_id} onClick={() => act(h, "reject")}>Reject</button>
            </div>
            <ul className="mt-1 ml-16 font-mono text-xs text-slate-600">{fired(h.decision).map((f, i) => <li key={i}>{f}</li>)}</ul>
            <div className="ml-16 text-xs text-slate-400 font-mono">{h.action_id}</div>
          </div>
        ))}
      </Card>
      {done.length > 0 && (
        <Card title="Just decided (the engine's re-decision)">
          {done.map((d) => (
            <div key={d.id} className="border-t border-slate-100 py-2 text-sm flex gap-3 items-center">
              <Badge value={d.ok ? "allow" : "deny"} /><span className="font-mono">{d.tool}</span><span>{d.text}</span>
              <span className="text-xs text-slate-400 font-mono">{d.id}</span>
            </div>
          ))}
        </Card>
      )}
    </>
  );
}
