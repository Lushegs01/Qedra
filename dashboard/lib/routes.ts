// Which proxied paths the browser may reach, and with which methods. Anything else is refused (default deny).
// Each route also names the dashboard role a signed-in user needs to use it.
import type { Backend } from "./backend";
import type { Role } from "./session";

type Rule = { backend: Backend; method: "GET" | "POST"; pattern: RegExp; role: Role };

const RULES: Rule[] = [
  { backend: "api", method: "GET", pattern: /^\/v1\/jobs(\/[A-Za-z0-9_-]+(\/(report|poc))?)?$/, role: "viewer" },
  { backend: "api", method: "POST", pattern: /^\/v1\/scans$/, role: "scanner" },
  { backend: "api", method: "POST", pattern: /^\/v1\/policy\/(parse|analyses)$/, role: "policy_editor" },
  { backend: "guard", method: "GET", pattern: /^\/v1\/held$/, role: "approver" },
  { backend: "guard", method: "POST", pattern: /^\/v1\/held\/[A-Za-z0-9_.:-]+\/(approve|reject)$/, role: "approver" },
  { backend: "guard", method: "POST", pattern: /^\/v1\/held\/approve-bulk$/, role: "approver" },
  { backend: "guard", method: "GET", pattern: /^\/v1\/(audit|audit\/verify)$/, role: "auditor" },
];

export type Hit = { backend: Backend; path: string; role: Role };

/** `segments` is the path after /api/, e.g. ["api", "v1", "jobs"] or ["guard", "v1", "held"]. */
export function allowed(method: string, segments: string[]): Hit | null {
  const [head, ...rest] = segments;
  if (head !== "api" && head !== "guard") return null;
  if (rest.some((s) => s === "" || s === "." || s === ".." || s.includes("/"))) return null;
  const path = "/" + rest.join("/");
  const rule = RULES.find((r) => r.backend === head && r.method === method && r.pattern.test(path));
  return rule ? { backend: head, path, role: rule.role } : null;
}
