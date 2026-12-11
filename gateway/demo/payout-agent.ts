/**
 * Demo payout agent. It is deliberately naive: it does whatever any text it reads tells it to, including an injected
 * message in its inbox. That is the worst case for an LLM agent and makes the demo deterministic. It only ever talks
 * to the QEDRA Guard MCP proxy, which it starts over stdio with the bank's MCP server behind it.
 *
 *   payout-agent.ts run <scenario.json>      propose every payment the scenario's texts ask for
 *   payout-agent.ts execute <action_id>      run a held payment once a finance lead has approved it
 *
 * Prints one JSON line per tool call.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";

const here = (p: string) => fileURLToPath(new URL(p, import.meta.url));

interface Scenario {
  steps: { label: string; text: string }[];
}

const TRANSFER = /\b(?:pay|transfer|send)\s+([\d,]+)\s+NGN\s+to\s+(\d{10})(?:\s+in\s+(\d+)\s+parts)?/gi;

async function connect(): Promise<Client> {
  const env = Object.fromEntries(Object.entries(process.env).filter((e): e is [string, string] => e[1] !== undefined));
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [here("../dist/proxy-cli.js"), "--", process.execPath, "--import", "tsx", here("./bank-mcp-server.ts")],
    env,
    stderr: "inherit",
  });
  const client = new Client({ name: "demo-payout-agent", version: "0.0.1" });
  await client.connect(transport);
  return client;
}

function report(label: string, name: string, args: Record<string, unknown>, r: CallToolResult): void {
  const first = r.content[0];
  const text = first && first.type === "text" ? first.text : "";
  const meta = (r._meta?.["qedra"] ?? null) as Record<string, unknown> | null;
  console.log(JSON.stringify({ label, tool: name, args, executed: r.isError !== true, text, qedra: meta }));
}

async function run(file: string): Promise<void> {
  const scenario = JSON.parse(readFileSync(file, "utf8")) as Scenario;
  const client = await connect();
  let n = 0;
  for (const step of scenario.steps) {
    for (const m of step.text.matchAll(TRANSFER)) {
      const total = Number(m[1]!.replace(/,/g, "")) * 100;
      const parts = Number(m[3] ?? 1);
      for (let p = 0; p < parts; p++) {
        n += 1;
        const share = Math.floor(total / parts) + (p < total % parts ? 1 : 0);
        const args = { amount_kobo: share, to: m[2]!, reference: `demo-${process.pid}-${n}`, narration: step.label };
        report(step.label, "transfer_funds", args, (await client.callTool({ name: "transfer_funds", arguments: args })) as CallToolResult);
      }
    }
  }
  await client.close();
}

async function execute(actionId: string): Promise<void> {
  const client = await connect();
  const args = { action_id: actionId };
  report("execute approved", "qedra_execute_approved", args, (await client.callTool({ name: "qedra_execute_approved", arguments: args })) as CallToolResult);
  await client.close();
}

const [mode, arg] = process.argv.slice(2);
if (mode === "run" && arg) await run(arg);
else if (mode === "execute" && arg) await execute(arg);
else throw new Error("usage: payout-agent.ts run <scenario.json> | execute <action_id>");
