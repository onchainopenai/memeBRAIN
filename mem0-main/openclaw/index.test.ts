import assert from "node:assert/strict";
import test from "node:test";
import { openMemoryMcpUrl, resolveOpenClawdConfig } from "./index.ts";

test("resolves OpenClawd defaults", () => {
  assert.equal(resolveOpenClawdConfig().userId, "clawd");
  assert.equal(resolveOpenClawdConfig().vault, "MemeBRain/vault");
});

test("builds OpenMemory MCP URL", () => {
  assert.equal(
    openMemoryMcpUrl({ apiUrl: "http://localhost:8765/", userId: "agent" }, "claude"),
    "http://localhost:8765/mcp/claude/sse/agent"
  );
});

