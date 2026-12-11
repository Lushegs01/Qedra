// Which proxied paths the browser may reach, and with which methods. Anything else is refused (default deny).
import type { Backend } from "./backend";

type Rule = { backend: Backend; method: "GET" | "POST"; pattern: RegExp };

const RULES: Rule[] = [
  { backend: "api", method: "GET", pattern: /^\/v1\/jobs(\/[A-Za-z0-9_-]+(\/(report|poc))?)?$/ },
  { backend: "api", method: "POST", pattern: /^\/v1\/scans$/ },
  { backend: "api", method: "POST", pattern: /^\/v1\/policy\/(parse|analyses)$/ },
  { backend: "guard", method: "GET", pattern: /^\/v1\/(held|audit|audit\/verify)$/ },
  { backend: "guard", method: "POST", pattern: /^\/v1\/held\/[A-Za-z0-9_.:-]+\/(approve|reject)$/ },
];

/** `segments` is the path after /api/, e.g. ["api", "v1", "jobs"] or ["guard", "v1", "held"]. */
export function allowed(method: string, segments: string[]): { backend: Backend; path: string } | null {
  const [head, ...rest] = segments;
  if (head !== "api" && head !== "guard") return null;
  if (rest.some((s) => s === "" || s === "." || s === ".." || s.includes("/"))) return null;
  const path = "/" + rest.join("/");
  const ok = RULES.some((r) => r.backend === head && r.method === method && r.pattern.test(path));
  return ok ? { backend: head, path } : null;
}
