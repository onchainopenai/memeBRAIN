# MemeBRain Vault

This vault is the markdown face of Clawd Memory. It is designed to work as an Obsidian-style knowledge base and as the visible source material for the OpenClawd realtime graph.

The durable memory engine stores records in SQLite. The vault stores readable notes, wiki links, tags, and operating context that agents and humans can inspect directly.

## Live Memory Loop

```text
agent event -> clawd-brain -> markdown note -> SQLite index -> recall -> OpenClawd graph
```

Use this vault for durable facts only: preferences, architecture decisions, protocol research, public wallet labels, risk findings, handoffs, and deployment details.

Do not store secrets, API keys, private keys, seed phrases, session cookies, or noisy transient logs.

## Folder Map

| Folder | Purpose | Typical note kind |
|---|---|---|
| `00-inbox` | Triage notes that are not classified yet | `note` |
| `10-research` | URLs, research prompts, protocol and market investigations | `research` |
| `20-signals` | Market, social, chain, infra, and risk signals | `signal` |
| `30-trades` | Trade plans, execution notes, post-trade reviews | `trade` |
| `40-agents` | Agent operating rules, implementation decisions, handoffs | `agent` |
| `50-protocols` | Solana protocol, integration, RPC, and venue notes | `protocol` |
| `60-wallets` | Public wallet labels, observed behavior, portfolio context | `wallet` |
| `70-perps` | Perpetual venue, oracle, funding, liquidation, and route risk | `perp` |
| `90-indexes` | SQLite indexes and local engine data | system-owned |

## Commands

From the repository root:

```bash
python3 -m mnemosyne.clawd_brain \
  --data-dir vault/90-indexes/mnemosyne-data \
  remember "Title" "Durable fact." --kind agent --tag clawd

python3 -m mnemosyne.clawd_brain \
  --data-dir vault/90-indexes/mnemosyne-data \
  recall "query"

python3 -m mnemosyne.clawd_brain \
  --data-dir vault/90-indexes/mnemosyne-data \
  visualize --port 8787
```

The live graph is available at `http://127.0.0.1:8787` when the visualization server is running.

## Note Shape

Clawd-generated notes use YAML frontmatter:

```yaml
---
bank: "clawd"
kind: "agent"
source: "clawd"
tags:
  - clawd
---
```

Use wiki links like `[[Jupiter]]`, `[[OpenClawd]]`, or `[[Solana RPC]]` when a concept should become visible as a graph relation.

## Stewardship

- Keep titles concrete and searchable.
- Prefer one durable idea per note.
- Link related protocol, wallet, signal, trade, and agent notes.
- Move inbox notes into a typed folder once their purpose is clear.
- Let `90-indexes` stay machine-owned unless you are debugging the memory layer.
