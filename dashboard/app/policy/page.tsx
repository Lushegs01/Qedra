import { readFile } from "node:fs/promises";
import path from "node:path";
import { Forbidden, H1, Page } from "@/components/ui";
import { requirePage } from "@/lib/auth";
import Editor, { type Preset } from "./editor";

export const dynamic = "force-dynamic";

// Example policies shipped in the repository, offered as starting points. QEDRA_REPO_ROOT defaults to the parent
// of the dashboard folder.
async function presets(): Promise<Preset[]> {
  const root = process.env.QEDRA_REPO_ROOT ?? path.resolve(process.cwd(), "..");
  const read = (p: string) => readFile(path.join(root, p), "utf8").catch(() => "");
  const defs = [
    { name: "Payouts (naive, has a loophole)", source: "examples/payout-agent/naive.plx", tools: "examples/payout-agent/tools.json", overlay: "examples/payout-agent/overlay.json" },
    { name: "Payouts (fixed)", source: "examples/payout-agent/fixed.plx", tools: "examples/payout-agent/tools.json", overlay: "examples/payout-agent/overlay.json" },
    { name: "Treasury (on-chain)", source: "examples/treasury-agent/treasury.plx", binding: "examples/treasury-agent/binding.json", facts: "examples/treasury-agent/facts.json" },
  ];
  const out: Preset[] = [];
  for (const d of defs) {
    const source = await read(d.source);
    if (!source) continue;
    out.push({
      name: d.name, file: path.basename(d.source), source,
      tools: d.tools ? await read(d.tools) : "", overlay: d.overlay ? await read(d.overlay) : "",
      binding: d.binding ? await read(d.binding) : "", facts: d.facts ? await read(d.facts) : "",
    });
  }
  return out;
}

export default async function PolicyPage() {
  const { ok } = await requirePage("policy_editor", "/policy");
  if (!ok) return <Page><H1>Policy editor</H1><Forbidden role="policy_editor" /></Page>;
  return (
    <Page>
      <H1>Policy editor</H1>
      <Editor presets={await presets()} />
    </Page>
  );
}
