/**
 * QEDRA Guard TypeScript SDK: a client for the off-chain Guard gateway (spec 8.2).
 *
 * Fail closed: anything other than an HTTP 200 answer whose verdict is exactly "allow" and that is not a duplicate is
 * treated as "do not execute". An unreachable gateway, a timeout, a malformed body or an unknown verdict all come
 * back as a deny decision, never as an exception the caller might swallow and proceed past.
 */

export type Verdict = "allow" | "deny" | "hold";

export interface Decision {
  actionId: string | null;
  verdict: Verdict;
  reason: string | null;
  requiredRoles: string[];
  duplicateOf: string | null;
  /** HTTP status from the gateway, or 0 when it could not be reached. */
  status: number;
}

export interface Claimed {
  actionId: string;
  tool: string;
  arguments: Record<string, unknown>;
}

export interface GuardClientOptions {
  baseUrl: string;
  token: string;
  timeoutMs?: number;
  fetch?: typeof fetch;
}

export class GuardError extends Error {
  constructor(
    message: string,
    readonly decision: Decision,
  ) {
    super(message);
    this.name = new.target.name;
  }
}
export class GuardDeniedError extends GuardError {}
export class GuardHeldError extends GuardError {}
export class GuardDuplicateError extends GuardError {}

const VERDICTS = new Set<string>(["allow", "deny", "hold"]);

function denied(reason: string, status = 0): Decision {
  return { actionId: null, verdict: "deny", reason, requiredRoles: [], duplicateOf: null, status };
}

function str(v: unknown): string | null {
  return typeof v === "string" ? v : null;
}

/** Normalise a gateway answer. Only a well-formed 200 "allow" stays "allow". */
export function toDecision(status: number, body: unknown): Decision {
  if (typeof body !== "object" || body === null) return denied("malformed gateway response", status);
  const b = body as Record<string, unknown>;
  const v = str(b["verdict"]);
  if (v === null || !VERDICTS.has(v)) return denied("malformed gateway response", status);
  const roles = Array.isArray(b["required_roles"]) ? b["required_roles"].filter((r) => typeof r === "string") : [];
  const d: Decision = {
    actionId: str(b["action_id"]),
    verdict: v as Verdict,
    reason: str(b["reason"]),
    requiredRoles: roles,
    duplicateOf: str(b["duplicate_of"]),
    status,
  };
  if (d.verdict === "allow" && (status !== 200 || d.duplicateOf !== null || d.actionId === null)) {
    return { ...d, verdict: "deny", reason: d.duplicateOf ? "duplicate retry" : "inconsistent gateway response" };
  }
  if (d.verdict === "hold" && status !== 202) return { ...d, verdict: "deny" };
  return d;
}

export class GuardClient {
  private readonly baseUrl: string;
  private readonly token: string;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof fetch;

  constructor(opts: GuardClientOptions) {
    this.baseUrl = opts.baseUrl.replace(/\/+$/, "");
    this.token = opts.token;
    this.timeoutMs = opts.timeoutMs ?? 5_000;
    this.fetchImpl = opts.fetch ?? fetch;
  }

  /** Decide a proposed call. Never throws: failures come back as a deny decision. */
  async check(tool: string, args: Record<string, unknown>, idempotencyKey?: string): Promise<Decision> {
    const body: Record<string, unknown> = { tool, arguments: args };
    if (idempotencyKey !== undefined) body["idempotency_key"] = idempotencyKey;
    try {
      const [status, json] = await this.post("/v1/check", body);
      return toDecision(status, json);
    } catch (e) {
      return denied(`gateway unreachable: ${e instanceof Error ? e.name : "error"}`);
    }
  }

  /** Claim an approved held call for execution, exactly once. Throws GuardDeniedError when it cannot be claimed. */
  async claim(actionId: string): Promise<Claimed> {
    let status = 0;
    let json: unknown;
    try {
      [status, json] = await this.post(`/v1/held/${encodeURIComponent(actionId)}/claim`, {});
    } catch (e) {
      throw new GuardDeniedError("gateway unreachable", denied("gateway unreachable"));
    }
    const b = (typeof json === "object" && json !== null ? json : {}) as Record<string, unknown>;
    const tool = str(b["tool"]);
    const args = b["arguments"];
    if (status !== 200 || b["verdict"] !== "allow" || tool === null || typeof args !== "object" || args === null) {
      const reason = str(b["reason"]) ?? "claim refused";
      throw new GuardDeniedError(reason, denied(reason, status));
    }
    return { actionId, tool, arguments: args as Record<string, unknown> };
  }

  /** Record the outcome of executing an allowed or claimed call. Best effort: never throws. */
  async reportExecution(actionId: string, ok: boolean, detail = ""): Promise<boolean> {
    try {
      const [status] = await this.post(`/v1/actions/${encodeURIComponent(actionId)}/executed`, {
        ok,
        detail: detail.slice(0, 200),
      });
      return status === 200;
    } catch {
      return false;
    }
  }

  private async post(path: string, body: unknown): Promise<[number, unknown]> {
    const res = await this.fetchImpl(this.baseUrl + path, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${this.token}` },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(this.timeoutMs),
    });
    let json: unknown = null;
    try {
      json = await res.json();
    } catch {
      json = null;
    }
    return [res.status, json];
  }
}

/**
 * Wrap a tool function so it runs only after Guard allows the call. Every other outcome throws:
 * GuardHeldError (with the action id to approve), GuardDuplicateError, or GuardDeniedError.
 */
export function guarded<A extends Record<string, unknown>, R>(
  client: GuardClient,
  tool: string,
  fn: (args: A) => Promise<R>,
  options: { idempotencyKey?: (args: A) => string | undefined } = {},
): (args: A) => Promise<R> {
  return async (args: A) => {
    const d = await client.check(tool, args, options.idempotencyKey?.(args));
    if (d.duplicateOf !== null) throw new GuardDuplicateError(`${tool}: retry of ${d.duplicateOf}`, d);
    if (d.verdict === "hold") throw new GuardHeldError(`${tool}: held for ${d.requiredRoles.join(", ")}`, d);
    if (d.verdict !== "allow" || d.actionId === null) throw new GuardDeniedError(`${tool}: denied (${d.reason})`, d);
    let out: R;
    try {
      out = await fn(args);
    } catch (e) {
      await client.reportExecution(d.actionId, false, e instanceof Error ? e.name : "error");
      throw e;
    }
    await client.reportExecution(d.actionId, true);
    return out;
  };
}
