<p align="center">
  <img src="assets/clawd-brain-memory.svg" alt="Animated Clawd Brain memory system" width="100%" />
</p>

<h1 align="center">Clawd Memory</h1>

<p align="center">
  <strong>Clawd MemeBRain: local agent memory, a living markdown vault, realtime graph visualization, Solana research, OODA ingestion, and fast recall.</strong>
</p>

<p align="center">
  <a href="https://clawd.x402.wtf/site/"><img alt="Clawd Site" src="https://img.shields.io/badge/site-clawd.x402.wtf-9945FF?style=for-the-badge"></a>
  <img alt="Memory Bank" src="https://img.shields.io/badge/default_bank-clawd-14F195?style=for-the-badge">
  <img alt="Local First" src="https://img.shields.io/badge/storage-local_first-090612?style=for-the-badge">
  <img alt="Agent Ready" src="https://img.shields.io/badge/agents-ready-9945FF?style=for-the-badge">
</p>

```text
                 CLAWD BRAIN MEMORY LOOP

  user intent       OODA ticks        Solana research       agent decisions
      |                 |                   |                    |
      v                 v                   v                    v
  +-----------------------------------------------------------------------+
  |                         clawd-brain                                   |
  |  remember  ->  vault note  ->  SQLite bank  ->  recall  ->  action    |
  +-----------------------------------------------------------------------+
      |                 |                   |                    |
      v                 v                   v                    v
  preferences       risk notes        protocol docs        reusable context
```

Local-first memory for Clawd agents.

Clawd Memory is the persistent brain layer for Solana Clawd. It gives agents a durable memory bank, a living markdown vault, fast local recall, and a simple CLI for saving decisions, user preferences, wallet notes, protocol research, trading context, and agent operating state.

The storage engine is the existing `mnemosyne` Python package. The Clawd interface is `clawd-brain`, backed by the default `clawd` bank and the `MemeBRain/vault` markdown vault. Keep the engine names stable unless you are ready to migrate imports, plugin paths, and stored data.

## Clawd MemeBRain Animation

The banner at the top of this README is `assets/clawd-brain-memory.svg`. It is the visual shorthand for the MemeBRain loop:

```text
agent intent -> durable note -> SQLite memory bank -> recall -> realtime graph -> next action
```

The static animation and the live OpenClawd graph represent the same system at different resolutions. The SVG introduces the memory loop; `clawd-brain visualize` renders the current vault, indexes, OpenMemory rows, and OpenClaw metadata as a realtime graph.

## What It Does

- Stores agent memory locally in SQLite, with no required cloud database.
- Keeps a Clawd markdown vault with folders for research, signals, trades, agents, protocols, wallets, and perps.
- Gives every vault folder a README entry point so humans and agents know what belongs there.
- Recalls context with hybrid memory search and matching vault notes.
- Archives URLs and research prompts into durable notes.
- Imports OODA journal ticks into memory.
- Serves an OpenClawd realtime graph of the Clawd brain, system events, OpenMemory rows, and OpenClaw plugin metadata.
- Supports Hermes/MCP integrations through the existing Mnemosyne-compatible tools.
- Adds a provider-agnostic persistent memory system for trading, development, and enterprise workflows.
- Supports explicit Honcho import and Convex event sync adapters without making either provider the source of truth.

## Persistent Memory System

`clawd-brain system` is the higher-level operating memory layer. It keeps the local Clawd vault and SQLite bank authoritative, then records typed events, cross-session handoffs, and auto-evolution proposals in `vault/90-indexes/clawd-system.db`.

Domains:

| Domain | Use |
|---|---|
| `trading` | Signals, risk notes, trade decisions, wallet and perp context |
| `development` | Architecture, code decisions, tool state, build/test/deploy memory |
| `enterprise` | Customer, policy, compliance, SLA, team, and governance memory |

Provider adapters:

| Provider | Direction | Env |
|---|---|---|
| Local Clawd Memory | read/write | Always enabled |
| Honcho | pull/import | `HONCHO_API_KEY`, optional `CLAWD_HONCHO_WORKSPACE_ID` |
| Convex | push/pull event snapshots | `CLAWD_MEMORY_CONVEX_URL` or `CONVEX_URL`, optional `CLAWD_MEMORY_CONVEX_TOKEN` |

Examples:

```bash
clawd-brain system capture "SOL Perp Risk" "Watch oracle drift and liquidity before sizing perp trades." --domain trading --event-type risk --tag jupiter
clawd-brain system handoff "Continue Convex sync implementation." --domain development --next-action "Run targeted tests"
clawd-brain system accept-handoff --domain development --accepted-by codex
clawd-brain system evolve --domain development --apply
clawd-brain system sync --provider convex --direction push --dry-run
clawd-brain system sync --provider honcho --direction pull --dry-run
clawd-brain system status
```

Auto-evolution is deterministic by default: it looks for repeated event patterns and can either stage proposals or apply them as durable Clawd notes. LLM/provider-backed refinement can be layered on top later, but the local path works without network access.

## Living Vault

The vault is not a dump folder. It is the human-readable memory surface for the agent.

Start here:

- [Vault README](vault/README.md)
- [Agents](vault/40-agents/README.md)
- [Research](vault/10-research/README.md)
- [Signals](vault/20-signals/README.md)
- [Indexes](vault/90-indexes/README.md)

Use wiki links such as `[[OpenClawd]]`, `[[Jupiter]]`, and `[[Solana RPC]]` to create graph edges. Use tags to make retrieval and filtering predictable. Keep `90-indexes` machine-owned.

## OpenClawd Realtime Graph

The OpenClawd graph uses this build's Clawd Memory brain as the live source. It reads:

- Clawd vault notes and wiki links from `vault/90-indexes/clawd-brain.db`
- Provider-agnostic events, handoffs, and evolution proposals from `vault/90-indexes/clawd-system.db`
- Mnemosyne engine rows from the active `clawd` bank
- Optional OpenMemory rows from `mem0-main/openmemory/api/openmemory.db`
- OpenClaw plugin metadata from `mem0-main/openclaw`

Run it directly from this repo:

```bash
python3 -m mnemosyne.clawd_brain \
  --data-dir vault/90-indexes/mnemosyne-data \
  visualize --port 8787
```

Then open `http://127.0.0.1:8787`.

When the OpenMemory stack is running, the same graph is available in the UI at `/openclawd`, backed by:

```text
GET /api/v1/openclawd/graph
GET /api/v1/openclawd/events
```

## Quick Start

From this directory:

```bash
cd /Users/8bit/MemeBRain
python3 -m mnemosyne.clawd_brain --data-dir vault/90-indexes/mnemosyne-data init
python3 -m mnemosyne.clawd_brain --data-dir vault/90-indexes/mnemosyne-data remember "Jupiter Perps Risk" "Track [[Jupiter]] liquidity, funding, route quality, and oracle failure modes." --kind perp --tag solana --tag risk
python3 -m mnemosyne.clawd_brain --data-dir vault/90-indexes/mnemosyne-data recall "Jupiter perp risk"
python3 -m mnemosyne.clawd_brain --data-dir vault/90-indexes/mnemosyne-data status
```

If installed as a package, use the console script:

```bash
clawd-brain --data-dir vault/90-indexes/mnemosyne-data init
clawd-brain --data-dir vault/90-indexes/mnemosyne-data remember "User Preference" "The user wants concise, direct engineering updates." --kind agent --tag preference
clawd-brain --data-dir vault/90-indexes/mnemosyne-data research "https://docs.jup.ag/"
clawd-brain --data-dir vault/90-indexes/mnemosyne-data recall "user communication preferences"
```

From the repo root, the helper scripts may also be available:

```bash
npm run brain:init
npm run brain:status
npm run brain:ingest-ooda
```

## Agent Memory Contract

Agents should use Clawd Memory deliberately:

- Recall before planning when the task involves a returning user, existing protocol research, wallet history, trading notes, or previous architecture decisions.
- Remember durable facts, preferences, decisions, risk findings, protocol notes, wallet labels, deployment details, and postmortems.
- Do not remember transient command output, secrets, raw API keys, private keys, or noisy stack traces unless the user explicitly asks for an incident record.
- Prefer short, factual memories with clear titles, tags, source, and kind.
- Use `research` for URLs and investigation topics that should become vault notes.
- Use `ingest-ooda` to convert OODA ticks into durable agent context.

Useful kinds:

| Kind | Use |
|---|---|
| `agent` | Operating rules, user preferences, workflow decisions |
| `research` | URLs, protocol notes, market structure, docs |
| `signal` | Market, social, token, or infrastructure signal |
| `trade` | Trade plans, entry/exit rationale, post-trade review |
| `protocol` | Solana protocol knowledge and integration notes |
| `wallet` | Public wallet labels, behavior notes, portfolio context |
| `perp` | Perpetual venue, oracle, liquidation, funding, or route risk |
| `note` | General memory |

## Storage Layout

Clawd Memory writes to two local stores:

```text
MemeBRain/vault/
├── README.md
├── 00-inbox/
├── 10-research/
├── 20-signals/
├── 30-trades/
├── 40-agents/
├── 50-protocols/
├── 60-wallets/
├── 70-perps/
└── 90-indexes/
    ├── README.md
    ├── clawd-brain.db
    ├── clawd-system.db
    └── mnemosyne-data/
```

The SQLite memory engine uses `CLAWD_BRAIN_DATA_DIR` or `MNEMOSYNE_DATA_DIR`, defaulting to the Hermes data directory when unset. For this repo checkout, `vault/90-indexes/mnemosyne-data` keeps the active build self-contained. Named banks live under that data directory. The Clawd default bank is `clawd`.

Important environment variables:

| Variable | Purpose |
|---|---|
| `CLAWD_BRAIN_VAULT` | Override the markdown vault path |
| `CLAWD_BRAIN_DATA_DIR` | Clawd-facing alias for the SQLite memory data directory |
| `MNEMOSYNE_DATA_DIR` | Override the SQLite memory data directory |
| `MNEMOSYNE_VEC_TYPE` | Vector storage type: `int8`, `float32`, or `bit` |
| `MNEMOSYNE_HOST_LLM_ENABLED` | Let a host agent framework provide the LLM for consolidation |
| `MNEMOSYNE_LLM_BASE_URL` | OpenAI-compatible remote LLM base URL for consolidation |
| `MNEMOSYNE_LLM_API_KEY` | API key for the remote LLM endpoint |
| `MNEMOSYNE_LLM_MODEL` | Model identifier for consolidation |

## CLI Reference

```bash
clawd-brain --help
clawd-brain --data-dir vault/90-indexes/mnemosyne-data init
clawd-brain --data-dir vault/90-indexes/mnemosyne-data status
clawd-brain --data-dir vault/90-indexes/mnemosyne-data remember TITLE CONTENT --kind research --source clawd --tag solana --importance 0.8
clawd-brain --data-dir vault/90-indexes/mnemosyne-data recall QUERY --top-k 8
clawd-brain --data-dir vault/90-indexes/mnemosyne-data research URL_OR_TOPIC --tag solana
clawd-brain --data-dir vault/90-indexes/mnemosyne-data ingest-ooda --journal ../ooda/journal/ticks.jsonl --limit 100
clawd-brain --data-dir vault/90-indexes/mnemosyne-data visualize --port 8787
```

Every command accepts:

```bash
--bank clawd
--vault /path/to/vault
--data-dir /path/to/sqlite-data
```

## Python Usage

Use the Clawd layer for agent-facing memory:

```python
from mnemosyne.clawd_brain import ClawdBrain

brain = ClawdBrain()
brain.remember(
    "Clawd Gateway",
    "The public worker endpoint is https://clawd.x402.wtf.",
    kind="agent",
    tags=["deployment", "worker"],
)

result = brain.recall("worker endpoint")
print(result)
```

Use the lower-level engine only when you need raw BEAM operations:

```python
from mnemosyne import Mnemosyne

mem = Mnemosyne(bank="clawd", session_id="clawd-brain")
mem.remember("Raw engine memory", importance=0.5)
print(mem.recall("engine memory"))
```

## Hermes And MCP

The Hermes plugin and MCP server still expose `mnemosyne_*` tool names for compatibility:

| Tool | Clawd usage |
|---|---|
| `mnemosyne_remember` | Store durable Clawd agent memory |
| `mnemosyne_recall` | Retrieve relevant context before a response or action |
| `mnemosyne_sleep` | Consolidate working memory into episodic memory |
| `mnemosyne_stats` | Inspect memory state |
| `mnemosyne_scratchpad_*` | Use temporary reasoning workspace |
| `mnemosyne_triple_*` | Store/query temporal knowledge graph facts |

For new Clawd-native code, prefer `ClawdBrain` or `clawd-brain`. For existing Hermes/MCP clients, keep the compatibility tool names.

## Architecture

Clawd Memory has four layers:

| Layer | Responsibility |
|---|---|
| Agent contract | When to recall, remember, research, and consolidate |
| Clawd brain layer | `ClawdBrain`, vault notes, tags, Solana/OODA metadata |
| Memory engine | BEAM working memory, episodic memory, scratchpad, hybrid recall |
| Persistence | SQLite databases and markdown vault files |

See [docs/architecture.md](docs/architecture.md) for details.

## Docs

- [Getting Started](docs/getting-started.md)
- [Architecture](docs/architecture.md)
- [Configuration](docs/configuration.md)
- [API Reference](docs/api-reference.md)
- [Hermes Integration](docs/hermes-integration.md)
- [LLM Agent Installation Guide](docs/llm-installation-guide.md)
- [Comparison Notes](docs/comparison.md)
- [BEAM Benchmark](docs/beam-benchmark.md)

## Compatibility Notes

- Package name: `mnemosyne-memory`
- Python module: `mnemosyne`
- Clawd CLI: `clawd-brain`
- Clawd Python class: `mnemosyne.clawd_brain.ClawdBrain`
- Default Clawd bank: `clawd`
- Default Clawd vault: `MemeBRain/vault`

This split is intentional. It lets Clawd own the agent memory workflow without breaking the existing storage engine, package metadata, import paths, Hermes adapter, or MCP clients.
