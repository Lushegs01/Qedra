#!/usr/bin/env node
/**
 * qedra-mcp-proxy: run an upstream MCP server behind QEDRA Guard, over stdio.
 *
 *   QEDRA_GATEWAY_URL=http://127.0.0.1:8787 QEDRA_GATEWAY_TOKEN=... \
 *   QEDRA_IDEMPOTENCY_FIELDS=transfer_funds=reference \
 *     qedra-mcp-proxy -- node upstream-server.js
 *
 * The token comes only from the environment, never from arguments (they show up in process listings).
 * The upstream server gets the MCP SDK's minimal default environment plus only the variables named in
 * QEDRA_UPSTREAM_ENV (comma-separated); the proxy's own QEDRA_* variables are never passed on.
 */

import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport, getDefaultEnvironment } from "@modelcontextprotocol/sdk/client/stdio.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";

import { GuardClient } from "./client.js";
import { createGuardProxy } from "./proxy.js";

function fail(msg: string): never {
  process.stderr.write(`qedra-mcp-proxy: ${msg}\n`);
  process.exit(2);
}

async function main(): Promise<void> {
  const sep = process.argv.indexOf("--");
  const cmd = sep >= 0 ? process.argv.slice(sep + 1) : [];
  const [command, ...args] = cmd;
  if (command === undefined) fail("usage: qedra-mcp-proxy -- <upstream command> [args...]");
  const baseUrl = process.env["QEDRA_GATEWAY_URL"] ?? fail("QEDRA_GATEWAY_URL is not set");
  const token = process.env["QEDRA_GATEWAY_TOKEN"] ?? fail("QEDRA_GATEWAY_TOKEN is not set");
  const idempotencyFields: Record<string, string> = {};
  for (const pair of (process.env["QEDRA_IDEMPOTENCY_FIELDS"] ?? "").split(",").filter(Boolean)) {
    const [tool, field] = pair.split("=");
    if (!tool || !field) fail(`bad QEDRA_IDEMPOTENCY_FIELDS entry ${JSON.stringify(pair)}`);
    idempotencyFields[tool] = field;
  }
  const upstreamEnv: Record<string, string> = getDefaultEnvironment();
  for (const name of (process.env["QEDRA_UPSTREAM_ENV"] ?? "").split(",").filter(Boolean)) {
    if (name.startsWith("QEDRA_")) fail(`refusing to pass ${name} to the upstream server`);
    const value = process.env[name];
    if (value !== undefined) upstreamEnv[name] = value;
  }
  const upstream = new Client({ name: "qedra-guard-proxy", version: "0.0.1" });
  await upstream.connect(new StdioClientTransport({ command, args, env: upstreamEnv }));
  const server = createGuardProxy({ guard: new GuardClient({ baseUrl, token }), upstream, idempotencyFields });
  await server.connect(new StdioServerTransport());
}

main().catch((e: unknown) => fail(e instanceof Error ? e.message : String(e)));
