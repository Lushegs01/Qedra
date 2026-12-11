import { describe, expect, it } from "vitest";

import { GuardClient, GuardDeniedError, GuardDuplicateError, GuardHeldError, guarded, toDecision } from "../src/client.js";
import { type Answer, allow, deny, fakeFetch, hold } from "./fake-gateway.js";

const client = (answers: (p: string, b: any) => Answer) => {
  const f = fakeFetch(answers);
  return { c: new GuardClient({ baseUrl: "http://gw.test/", token: "t", fetch: f.fetch }), calls: f.calls };
};

describe("toDecision fails closed", () => {
  it("keeps a well-formed allow", () => {
    expect(toDecision(200, allow().body).verdict).toBe("allow");
  });
  it.each([
    ["an allow with a non-200 status", 500, allow().body],
    ["an allow that is a duplicate", 200, { ...allow().body, duplicate_of: "x" }],
    ["an allow without an action id", 200, { ...allow().body, action_id: null }],
    ["an unknown verdict", 200, { ...allow().body, verdict: "ALLOW" }],
    ["a missing verdict", 200, { action_id: "a" }],
    ["a non-object body", 200, "allow"],
    ["a hold with a non-202 status", 200, hold().body],
  ])("denies %s", (_name, status, body) => {
    expect(toDecision(status as number, body).verdict).toBe("deny");
  });
});

describe("GuardClient", () => {
  it("sends the bearer token and the call, and nothing else", async () => {
    let seen: any;
    const f = async (_u: any, init?: RequestInit) => {
      seen = init;
      return new Response(JSON.stringify(allow().body), { status: 200 });
    };
    const c = new GuardClient({ baseUrl: "http://gw.test", token: "secret", fetch: f as typeof fetch });
    await c.check("transfer_funds", { amount: 1 }, "k1");
    expect(seen.headers.authorization).toBe("Bearer secret");
    expect(JSON.parse(seen.body)).toEqual({ tool: "transfer_funds", arguments: { amount: 1 }, idempotency_key: "k1" });
  });

  it.each<[string, Answer]>([
    ["unreachable", "unreachable"],
    ["not JSON", "not-json"],
    ["a 500", { status: 500, body: { verdict: "deny", reason: "gateway_error" } }],
  ])("turns a gateway that is %s into a deny", async (_n, a) => {
    const { c } = client(() => a);
    expect((await c.check("t", {})).verdict).toBe("deny");
  });

  it("claim throws unless the gateway hands back the call", async () => {
    const ok = client(() => ({ status: 200, body: { verdict: "allow", tool: "t", arguments: { a: 1 } } })).c;
    expect(await ok.claim("h1")).toEqual({ actionId: "h1", tool: "t", arguments: { a: 1 } });
    const refused = client(() => ({ status: 409, body: { verdict: "deny", reason: "release refused" } })).c;
    await expect(refused.claim("h1")).rejects.toBeInstanceOf(GuardDeniedError);
    await expect(client(() => "unreachable").c.claim("h1")).rejects.toBeInstanceOf(GuardDeniedError);
  });

  it("reportExecution never throws", async () => {
    expect(await client(() => "unreachable").c.reportExecution("a", true)).toBe(false);
  });
});

describe("guarded()", () => {
  const run = (a: Answer) => {
    const { c, calls } = client((p) => (p === "/v1/check" ? a : { status: 200, body: { recorded: true } }));
    const executed: unknown[] = [];
    const pay = guarded(c, "transfer_funds", async (args: { amount: number }) => {
      executed.push(args);
      return "paid";
    });
    return { pay, executed, calls };
  };

  it("executes on allow and reports it", async () => {
    const { pay, executed, calls } = run(allow());
    expect(await pay({ amount: 1 })).toBe("paid");
    expect(executed).toHaveLength(1);
    expect(calls).toEqual(["/v1/check", "/v1/actions/a1/executed"]);
  });
  it.each<[string, Answer, Function]>([
    ["deny", deny("over hard cap"), GuardDeniedError],
    ["hold", hold(), GuardHeldError],
    ["duplicate", { status: 409, body: { ...allow().body, duplicate_of: "a0" } }, GuardDuplicateError],
    ["an unreachable gateway", "unreachable", GuardDeniedError],
  ])("throws and does not execute on %s", async (_n, a, cls) => {
    const { pay, executed } = run(a);
    await expect(pay({ amount: 1 })).rejects.toBeInstanceOf(cls);
    expect(executed).toHaveLength(0);
  });
});
