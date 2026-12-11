import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { CallToolRequestSchema, type CallToolResult, ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import { describe, expect, it } from "vitest";

import { GuardClient } from "../src/client.js";
import { EXECUTE_APPROVED, createGuardProxy } from "../src/proxy.js";
import { type Answer, allow, deny, fakeFetch, hold } from "./fake-gateway.js";

/** A real MCP upstream with one money tool that records every call it receives. */
async function upstream() {
  const received: unknown[] = [];
  const server = new Server({ name: "bank", version: "1" }, { capabilities: { tools: {} } });
  server.setRequestHandler(ListToolsRequestSchema, async () => ({
    tools: [{ name: "transfer_funds", inputSchema: { type: "object", properties: {} } }],
  }));
  server.setRequestHandler(CallToolRequestSchema, async (req) => {
    received.push(req.params);
    return { content: [{ type: "text", text: "paid" }] };
  });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const client = new Client({ name: "proxy", version: "1" });
  await client.connect(b);
  return { client, received };
}

async function setup(answers: (p: string, b: any) => Answer) {
  const up = await upstream();
  const f = fakeFetch(answers);
  const guard = new GuardClient({ baseUrl: "http://gw.test", token: "t", fetch: f.fetch });
  const proxy = createGuardProxy({ guard, upstream: up.client, idempotencyFields: { transfer_funds: "reference" } });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await proxy.connect(a);
  const agent = new Client({ name: "agent", version: "1" });
  await agent.connect(b);
  const call = async (name: string, args: Record<string, unknown>) =>
    (await agent.callTool({ name, arguments: args })) as CallToolResult;
  return { agent, call, received: up.received, gatewayCalls: f.calls };
}

const text = (r: CallToolResult) => (r.content[0] as { text: string }).text;
const ok = () => ({ status: 200, body: { recorded: true } });

describe("MCP proxy", () => {
  it("lists upstream tools plus the approved-execution tool", async () => {
    const { agent } = await setup(() => allow());
    const names = (await agent.listTools()).tools.map((t) => t.name);
    expect(names).toEqual(["transfer_funds", EXECUTE_APPROVED]);
  });

  it("forwards an allowed call and reports its execution", async () => {
    const { call, received, gatewayCalls } = await setup((p) => (p === "/v1/check" ? allow() : ok()));
    const r = await call("transfer_funds", { amount: 100, reference: "r1" });
    expect(r.isError).toBeFalsy();
    expect(received).toHaveLength(1);
    expect(gatewayCalls).toEqual(["/v1/check", "/v1/actions/a1/executed"]);
  });

  it.each<[string, Answer, RegExp]>([
    ["denied", deny("over hard cap"), /blocked and NOT executed. Reason: over hard cap/],
    ["held", hold("h9"), /held for approval by finance_lead \(action_id h9\)/],
    ["a duplicate", { status: 409, body: { ...allow().body, duplicate_of: "a0" } }, /not executed again/],
    ["unreachable gateway", "unreachable", /blocked and NOT executed/],
    ["garbage from the gateway", "not-json", /blocked and NOT executed/],
  ])("never forwards a %s call", async (_n, a, msg) => {
    const { call, received } = await setup(() => a);
    const r = await call("transfer_funds", { amount: 100, reference: "r1" });
    expect(r.isError).toBe(true);
    expect(text(r)).toMatch(msg);
    expect(received).toHaveLength(0);
  });

  it("sends the idempotency key from the configured argument", async () => {
    let checked: any;
    const { call } = await setup((p, b) => {
      if (p === "/v1/check") checked = b;
      return p === "/v1/check" ? allow() : ok();
    });
    await call("transfer_funds", { amount: 1, reference: "ref-7" });
    expect(checked.idempotency_key).toBe("ref-7");
  });

  it("executes an approved held call from the claimed arguments, not the agent's", async () => {
    const claimed = { verdict: "allow", tool: "transfer_funds", arguments: { amount: 5, reference: "big" } };
    const { call, received } = await setup((p) => (p.endsWith("/claim") ? { status: 200, body: claimed } : ok()));
    const r = await call(EXECUTE_APPROVED, { action_id: "h1", amount: 999999 });
    expect(r.isError).toBeFalsy();
    expect(received).toEqual([{ name: "transfer_funds", arguments: { amount: 5, reference: "big" } }]);
  });

  it("refuses to execute a held call that cannot be claimed", async () => {
    const { call, received } = await setup(() => ({ status: 409, body: { verdict: "deny", reason: "release refused: not approved" } }));
    const r = await call(EXECUTE_APPROVED, { action_id: "h1" });
    expect(r.isError).toBe(true);
    expect(text(r)).toMatch(/cannot be executed/);
    expect(received).toHaveLength(0);
  });
});
