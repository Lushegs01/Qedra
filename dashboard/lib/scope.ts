// Plain-language rendering of a machine-readable Scope (spec 5.1) for badge tooltips.
export type Scope = Record<string, unknown> & { assumptions?: unknown[]; notes?: string | null };

export function scopeText(s: Scope | null | undefined): string {
  if (!s) return "";
  const parts: string[] = [];
  const add = (k: string, label: string) => {
    const v = s[k];
    if (v !== null && v !== undefined && v !== "none" && v !== "not_applicable" && !(Array.isArray(v) && v.length === 0)) parts.push(`${label}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`);
  };
  add("max_sequence_length", "max transactions");
  add("max_call_depth", "max call depth");
  add("max_loop_iterations", "max loop iterations");
  add("fork_block_range", "fork blocks");
  add("time_window", "time window");
  add("currency_set", "currencies");
  add("solver", "solver");
  add("solver_version", "solver version");
  if (Array.isArray(s.assumptions) && s.assumptions.length)
    parts.push("assumes: " + s.assumptions.map((a) => (typeof a === "object" && a && "name" in a ? String((a as { name: unknown }).name) : JSON.stringify(a))).join(", "));
  if (s.notes) parts.push(String(s.notes));
  return parts.join("\n");
}
