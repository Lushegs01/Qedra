export type AuditEntry = { seq: number; at_us: number; tenant: string; kind: string; payload: Record<string, unknown>; hash: string; prev_hash: string };

export function when(at_us: number): string {
  return new Date(Math.floor(at_us / 1000)).toISOString().replace("T", " ").replace("Z", "");
}

/** One-line description of an audit entry for the feed. Inputs in payloads are already masked at write time. */
export function describe(e: AuditEntry): string {
  const p = e.payload;
  const s = (k: string) => (p[k] === undefined || p[k] === null ? "" : String(p[k]));
  switch (e.kind) {
    case "decision":
    case "re_decision":
    {
      const inputs = p.inputs && typeof p.inputs === "object" ? Object.entries(p.inputs as Record<string, unknown>).map(([k, v]) => `${k}=${String(v)}`).join(", ") : "";
      return `${s("tool")} by ${s("actor")}: ${s("outcome")}${s("reason") ? ` (${s("reason")})` : ""}${s("system_reason") ? ` [${s("system_reason")}]` : ""}${inputs ? ` — ${inputs}` : ""}`;
    }
    case "policy_activated":
      return `policy ${s("policy") || s("name")} activated${s("version") ? ` (version ${s("version").slice(0, 12)})` : ""}`;
    default:
      return Object.entries(p).filter(([k]) => k !== "inputs").map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(" ").slice(0, 200);
  }
}

export function outcomeOf(e: AuditEntry): string | null {
  const o = e.payload.outcome;
  return typeof o === "string" ? o : null;
}
