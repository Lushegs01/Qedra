/**
 * Demo upstream MCP server: the "real" payment tool an agent would use. It exposes transfer_funds and pays through
 * the mock bank's HTTP API (MOCK_BANK_URL). It has no idea QEDRA exists: Guard sits in front of it as a proxy.
 */
import { readFileSync } from "node:fs";

import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { CallToolRequestSchema, ListToolsRequestSchema, type Tool } from "@modelcontextprotocol/sdk/types.js";

const bankUrl = process.env["MOCK_BANK_URL"];
const toolsFile = process.env["DEMO_TOOLS_JSON"];
if (!bankUrl || !toolsFile) throw new Error("MOCK_BANK_URL and DEMO_TOOLS_JSON must be set");
const tools = (JSON.parse(readFileSync(toolsFile, "utf8")) as { tools: Tool[] }).tools;

const server = new Server({ name: "demo-bank", version: "0.0.1" }, { capabilities: { tools: {} } });
server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools }));
server.setRequestHandler(CallToolRequestSchema, async (req) => {
  if (req.params.name !== "transfer_funds") {
    return { isError: true, content: [{ type: "text", text: `unknown tool ${req.params.name}` }] };
  }
  const a = (req.params.arguments ?? {}) as Record<string, unknown>;
  const res = await fetch(`${bankUrl}/transfers`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      reference: a["reference"],
      amount_minor: a["amount_kobo"],
      currency: "NGN",
      account_number: a["to"],
      narration: a["narration"] ?? "",
    }),
  });
  const body = await res.text();
  return { isError: !res.ok, content: [{ type: "text", text: body }] };
});
await server.connect(new StdioServerTransport());
