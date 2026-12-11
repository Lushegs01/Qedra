/**
 * QEDRA Guard MCP proxy (spec 8.2): sits between an agent host and an upstream MCP server and intercepts
 * `tools/call`. A call is forwarded upstream only after the Guard gateway allows it; otherwise the agent receives a
 * tool error naming the reason, and the upstream server never sees the call.
 *
 * `tools/list` is passed through, plus one tool, `qedra_execute_approved`, through which the agent can run a call
 * that was held and has since been approved (claimed from the gateway exactly once).
 *
 * The proxy forwards nothing on any error: an unreachable gateway, a malformed answer, or an exception while
 * checking all produce a tool error, never an upstream call. The model's explanation of a call is never sent to
 * the gateway; only the tool name and arguments are (spec 8.4).
 */

import type { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import {
  CallToolRequestSchema,
  type CallToolResult,
  ListToolsRequestSchema,
  type Tool,
} from "@modelcontextprotocol/sdk/types.js";

import type { Decision, GuardClient } from "./client.js";

export const EXECUTE_APPROVED = "qedra_execute_approved";

const EXECUTE_APPROVED_TOOL: Tool = {
  name: EXECUTE_APPROVED,
  description:
    "Run a tool call that QEDRA Guard held for approval, once a human approver has approved it. " +
    "Takes the action_id returned when the call was held.",
  inputSchema: {
    type: "object",
    properties: { action_id: { type: "string" } },
    required: ["action_id"],
    additionalProperties: false,
  },
};

export interface ProxyOptions {
  guard: GuardClient;
  upstream: Client;
  /** Per tool, the argument holding the caller's idempotency key (also configured on the gateway). */
  idempotencyFields?: Record<string, string>;
  name?: string;
}

function refusal(text: string, d?: Decision): CallToolResult {
  const meta = d ? { qedra: { verdict: d.verdict, action_id: d.actionId, reason: d.reason } } : undefined;
  return { isError: true, content: [{ type: "text", text }], ...(meta ? { _meta: meta } : {}) };
}

function explain(tool: string, d: Decision): CallToolResult {
  if (d.duplicateOf !== null) {
    return refusal(
      `QEDRA Guard: ${tool} was not executed again: it repeats action ${d.duplicateOf} (same idempotency key). ` +
        "Check the status of the original transfer instead.",
      d,
    );
  }
  if (d.verdict === "hold") {
    return refusal(
      `QEDRA Guard: ${tool} is held for approval by ${d.requiredRoles.join(" and ")} (action_id ${d.actionId}). ` +
        `It has NOT been executed. Once approved, call ${EXECUTE_APPROVED} with this action_id.`,
      d,
    );
  }
  return refusal(`QEDRA Guard: ${tool} was blocked and NOT executed. Reason: ${d.reason ?? "denied"}.`, d);
}

async function forward(opts: ProxyOptions, actionId: string, name: string, args: Record<string, unknown>) {
  let result: CallToolResult;
  try {
    result = (await opts.upstream.callTool({ name, arguments: args })) as CallToolResult;
  } catch (e) {
    await opts.guard.reportExecution(actionId, false, e instanceof Error ? e.name : "error");
    return refusal(`${name} failed upstream after Guard allowed it; it was not retried.`);
  }
  await opts.guard.reportExecution(actionId, result.isError !== true, result.isError ? "upstream tool error" : "");
  return result;
}

export function createGuardProxy(opts: ProxyOptions): Server {
  const server = new Server({ name: opts.name ?? "qedra-guard-proxy", version: "0.0.1" }, { capabilities: { tools: {} } });

  server.setRequestHandler(ListToolsRequestSchema, async (req) => {
    const up = await opts.upstream.listTools(req.params);
    const tools = up.tools.filter((t) => t.name !== EXECUTE_APPROVED);
    return { ...up, tools: [...tools, EXECUTE_APPROVED_TOOL] };
  });

  server.setRequestHandler(CallToolRequestSchema, async (req): Promise<CallToolResult> => {
    const name = req.params.name;
    const args = (req.params.arguments ?? {}) as Record<string, unknown>;
    try {
      if (name === EXECUTE_APPROVED) {
        const id = args["action_id"];
        if (typeof id !== "string" || id === "") return refusal("QEDRA Guard: action_id is required.");
        let claimed;
        try {
          claimed = await opts.guard.claim(id);
        } catch (e) {
          return refusal(`QEDRA Guard: action ${id} cannot be executed: ${e instanceof Error ? e.message : "refused"}.`);
        }
        return await forward(opts, claimed.actionId, claimed.tool, claimed.arguments);
      }
      const field = opts.idempotencyFields?.[name];
      const key = field !== undefined && typeof args[field] === "string" ? (args[field] as string) : undefined;
      const d = await opts.guard.check(name, args, key);
      if (d.verdict !== "allow" || d.duplicateOf !== null || d.actionId === null) return explain(name, d);
      return await forward(opts, d.actionId, name, args);
    } catch {
      return refusal(`QEDRA Guard: ${name} was blocked and NOT executed (guard error).`);
    }
  });

  return server;
}
