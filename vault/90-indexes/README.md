# Indexes

This folder is machine-owned.

It contains local SQLite indexes and, for repo-local runs, the Mnemosyne engine data directory:

- `clawd-brain.db`: vault note and wiki-link index.
- `clawd-system.db`: system events, handoffs, evolution proposals, and provider state.
- `mnemosyne-data/`: repo-local SQLite engine data when `--data-dir vault/90-indexes/mnemosyne-data` is used.

Do not edit these databases by hand unless you are debugging Clawd Memory internals.

Use commands instead:

```bash
python3 -m mnemosyne.clawd_brain --data-dir vault/90-indexes/mnemosyne-data status
python3 -m mnemosyne.clawd_brain --data-dir vault/90-indexes/mnemosyne-data recall "query"
```
