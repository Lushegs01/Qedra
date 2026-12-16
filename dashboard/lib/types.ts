import type { Scope } from "./scope";

export type Step = { sender: string; call: string; english: string };
export type Property = {
  id: string; statement: string; economic: boolean;
  /** false: the template does not apply. null: the applicability probe failed, so the property counts (as UNKNOWN). */
  applies: boolean | null;
  outcome: "PROVEN" | "VIOLATED" | "UNKNOWN"; unknown_reason: string | null; checker: string | null;
  detail: string; scope: Scope | null; poc_test: string | null; poc_steps: Step[];
};
export type Fix = {
  finding: string; source: string; explanation: string; diff: string; applied: boolean; compiles: boolean;
  poc_passes: boolean; recheck_outcome: string | null; recheck_detail: string; verified: boolean; error: string | null;
};
export type VerifyReport = {
  schema: string; generated_at: string; project: string; fixture: string; properties: Property[];
  poc_source: string | null; fix: Fix | null; seconds: number; cost_usd: string;
  removed_tests: string[]; excluded_from_symbolic: string[];
};
export type Job = {
  id: string; kind: string; status: "queued" | "running" | "done" | "failed"; params: Record<string, unknown>;
  result: Record<string, unknown> | null; error: string | null; created_at: string; finished_at: string | null;
};
/** A job as the list endpoint returns it: no result, but a verdict summary for finished scans. */
export type JobRow = Omit<Job, "result"> & { summary?: { PROVEN: number; VIOLATED: number; UNKNOWN: number } | null };
