import { test } from "node:test";
import assert from "node:assert/strict";
import { allowed } from "./routes.ts";

test("allows the listed reads and writes", () => {
  assert.deepEqual(allowed("GET", ["api", "v1", "jobs"]), { backend: "api", path: "/v1/jobs", role: "viewer" });
  assert.deepEqual(allowed("GET", ["api", "v1", "jobs", "abc", "poc"]), { backend: "api", path: "/v1/jobs/abc/poc", role: "viewer" });
  assert.deepEqual(allowed("POST", ["guard", "v1", "held", "a-1", "approve"]), { backend: "guard", path: "/v1/held/a-1/approve", role: "approver" });
  assert.deepEqual(allowed("GET", ["guard", "v1", "audit", "verify"]), { backend: "guard", path: "/v1/audit/verify", role: "auditor" });
  assert.equal(allowed("POST", ["api", "v1", "scans"])?.role, "scanner");
  assert.equal(allowed("POST", ["api", "v1", "policy", "analyses"])?.role, "policy_editor");
  assert.equal(allowed("POST", ["guard", "v1", "held", "approve-bulk"])?.role, "approver");
});

test("refuses everything else", () => {
  assert.equal(allowed("POST", ["guard", "v1", "check"]), null); // agent-only route
  assert.equal(allowed("POST", ["guard", "v1", "tools", "transfer_funds"]), null);
  assert.equal(allowed("POST", ["guard", "v1", "held", "a", "release"]), null);
  assert.equal(allowed("GET", ["api", "v1", "jobs", "..", "x"]), null);
  assert.equal(allowed("DELETE", ["api", "v1", "jobs"]), null);
  assert.equal(allowed("GET", ["other", "v1", "jobs"]), null);
  assert.equal(allowed("GET", ["api", "v1", "jobs", "a%2Fb"]), null);
});
