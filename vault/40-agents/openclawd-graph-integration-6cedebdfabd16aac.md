---
bank: "clawd"
chain: "solana"
created: "2026-07-06T20:41:42+00:00"
id: "6cedebdfabd16aac"
kind: "agent"
source: "codex"
tags:
  - "clawd"
  - "openclawd"
  - "visualization"
title: "OpenClawd Graph Integration"
updated: "2026-07-06T20:41:42+00:00"
---

# OpenClawd Graph Integration

This build now exposes an OpenClawd realtime memory graph powered by the local Clawd Memory brain. Standalone CLI: clawd-brain --data-dir vault/90-indexes/mnemosyne-data visualize --port 8787. OpenMemory API routes: /api/v1/openclawd/graph and /api/v1/openclawd/events. OpenMemory UI route: /openclawd. The graph includes vault notes, Clawd system events, Mnemosyne bank rows, OpenMemory SQLite rows when present, and OpenClaw plugin metadata.
