"""OpenClawd realtime graph snapshot and visualization server.

The snapshot builder reads the local Clawd Memory brain, the provider-agnostic
system database, optional OpenMemory rows, and OpenClaw package metadata. It is
kept dependency-free so the CLI can run from a source checkout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from mnemosyne.clawd_brain import BrainConfig, ClawdBrain, DEFAULT_BANK, utc_now
from mnemosyne.clawd_memory_system import DOMAINS, ClawdMemorySystem, SystemConfig


REPO_ROOT = Path(__file__).resolve().parents[1]
MEME_BRAIN_ROOT = Path(__file__).resolve().parents[1]
OPENMEMORY_ROOT = MEME_BRAIN_ROOT / "mem0-main" / "openmemory"
OPENMEMORY_API_ROOT = OPENMEMORY_ROOT / "api"
OPENCLAW_ROOT = MEME_BRAIN_ROOT / "mem0-main" / "openclaw"
LOCAL_DATA_DIR = MEME_BRAIN_ROOT / "vault" / "90-indexes" / "mnemosyne-data"

GRAPH_SCHEMA = "openclawd-memory-graph/v1"


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _clip(value: Any, limit: int = 160) -> str:
    text = str(value or "").replace("\n", " ").strip()
    return text[: limit - 1] + "..." if len(text) > limit else text


def _json_loads(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _node_key(node_id: str) -> str:
    return str(node_id)


def _edge_key(source: str, target: str, kind: str) -> Tuple[str, str, str]:
    return (str(source), str(target), str(kind))


def _sqlite_rows(path: Path, sql: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
        (table,),
    ).fetchone()
    return bool(row)


def _sqlite_url_path(database_url: Optional[str], *, base_dir: Path) -> Optional[Path]:
    if not database_url or not database_url.startswith("sqlite:///"):
        return None
    raw = database_url[len("sqlite:///") :]
    if raw == ":memory:":
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = base_dir / path
    return path


@dataclass
class OpenClawdGraphOptions:
    limit: int = 250
    openmemory_database_url: Optional[str] = None
    openmemory_base_dir: Path = OPENMEMORY_API_ROOT
    openclaw_root: Path = OPENCLAW_ROOT


class GraphBuilder:
    def __init__(self, system: ClawdMemorySystem, options: Optional[OpenClawdGraphOptions] = None):
        self.system = system
        self.options = options or OpenClawdGraphOptions()
        self.nodes: Dict[str, Dict[str, Any]] = {}
        self.edges: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self.warnings: List[str] = []

    def build(self) -> Dict[str, Any]:
        brain = self.system.brain
        brain_id = f"brain:{brain.config.bank}"
        self.add_node(
            {
                "id": brain_id,
                "type": "brain",
                "label": "Clawd Memory",
                "group": "clawd",
                "weight": 8,
                "metadata": {
                    "bank": brain.config.bank,
                    "session_id": brain.config.session_id,
                    "vault": str(brain.config.vault_path),
                },
            }
        )
        system_id = "system:clawd-memory"
        self.add_node(
            {
                "id": system_id,
                "type": "system",
                "label": "Clawd Memory System",
                "group": "clawd",
                "weight": 7,
                "metadata": {"system_db": str(self.system.system_db_path)},
            }
        )
        self.add_edge(brain_id, system_id, "orchestrates")

        for domain in DOMAINS:
            domain_id = f"domain:{domain}"
            self.add_node(
                {
                    "id": domain_id,
                    "type": "domain",
                    "label": domain,
                    "group": domain,
                    "weight": 4,
                    "metadata": {},
                }
            )
            self.add_edge(system_id, domain_id, "classifies")

        self._add_notes(brain_id)
        self._add_system(system_id)
        self._add_mnemosyne_bank(brain_id)
        self._add_openmemory()
        self._add_openclaw(brain_id)

        snapshot = {
            "schema": GRAPH_SCHEMA,
            "generated_at": utc_now(),
            "bank": brain.config.bank,
            "vault": str(brain.config.vault_path),
            "nodes": list(self.nodes.values()),
            "edges": list(self.edges.values()),
            "stats": self._stats(),
            "warnings": self.warnings,
        }
        snapshot["fingerprint"] = _sha(
            {
                "nodes": sorted(node["id"] for node in snapshot["nodes"]),
                "edges": sorted((edge["source"], edge["target"], edge["type"]) for edge in snapshot["edges"]),
                "stats": snapshot["stats"],
            }
        )[:16]
        return snapshot

    def add_node(self, node: Dict[str, Any]) -> None:
        node_id = _node_key(node["id"])
        current = self.nodes.get(node_id)
        if current:
            current["weight"] = max(float(current.get("weight", 1)), float(node.get("weight", 1)))
            current.setdefault("metadata", {}).update(node.get("metadata") or {})
            return
        node.setdefault("label", node_id)
        node.setdefault("type", "node")
        node.setdefault("group", node["type"])
        node.setdefault("weight", 1)
        node.setdefault("metadata", {})
        self.nodes[node_id] = node

    def add_edge(self, source: str, target: str, kind: str, **metadata: Any) -> None:
        if source not in self.nodes or target not in self.nodes:
            return
        key = _edge_key(source, target, kind)
        if key in self.edges:
            self.edges[key].setdefault("metadata", {}).update(metadata)
            return
        self.edges[key] = {
            "source": source,
            "target": target,
            "type": kind,
            "metadata": metadata,
        }

    def _add_notes(self, brain_id: str) -> None:
        db_path = self.system.brain.index_db_path
        rows = _sqlite_rows(
            db_path,
            """
            SELECT id, title, path, kind, source, tags_json, memory_id, created_at, updated_at
            FROM notes
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (self.options.limit,),
        )
        title_to_node: Dict[str, str] = {}
        for row in rows:
            note_id = f"note:{row['id']}"
            tags = _json_loads(row.get("tags_json"), [])
            title_to_node[row["title"]] = note_id
            self.add_node(
                {
                    "id": note_id,
                    "type": "note",
                    "label": row["title"],
                    "group": row.get("kind") or "note",
                    "weight": 3,
                    "metadata": {
                        "kind": row.get("kind"),
                        "source": row.get("source"),
                        "tags": tags,
                        "path": row.get("path"),
                        "memory_id": row.get("memory_id"),
                        "created_at": row.get("created_at"),
                        "updated_at": row.get("updated_at"),
                    },
                }
            )
            self.add_edge(brain_id, note_id, "indexes")
            if row.get("memory_id"):
                memory_id = f"memory:{row['memory_id']}"
                self.add_node(
                    {
                        "id": memory_id,
                        "type": "memory",
                        "label": _clip(row["title"], 72),
                        "group": "mnemosyne",
                        "weight": 2,
                        "metadata": {"memory_id": row["memory_id"]},
                    }
                )
                self.add_edge(note_id, memory_id, "stores")
            for tag in tags:
                tag_id = f"tag:{tag}"
                self.add_node({"id": tag_id, "type": "tag", "label": tag, "group": "tag", "weight": 1})
                self.add_edge(note_id, tag_id, "tagged")

        link_rows = _sqlite_rows(
            db_path,
            """
            SELECT source_id, target_title, created_at
            FROM links
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (self.options.limit * 2,),
        )
        for row in link_rows:
            source_id = f"note:{row['source_id']}"
            target_id = title_to_node.get(row["target_title"])
            if not target_id:
                target_id = f"wiki:{row['target_title']}"
                self.add_node(
                    {
                        "id": target_id,
                        "type": "wiki",
                        "label": row["target_title"],
                        "group": "wiki",
                        "weight": 1,
                        "metadata": {"unresolved": True},
                    }
                )
            self.add_edge(source_id, target_id, "wiki")

    def _add_system(self, system_id: str) -> None:
        db_path = self.system.system_db_path
        event_rows = _sqlite_rows(
            db_path,
            """
            SELECT id, domain, event_type, title, provider, session_id, tags_json,
                   metadata_json, memory_id, note_id, created_at
            FROM system_events
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (self.options.limit,),
        )
        for row in event_rows:
            event_id = f"event:{row['id']}"
            tags = _json_loads(row.get("tags_json"), [])
            metadata = _json_loads(row.get("metadata_json"), {})
            self.add_node(
                {
                    "id": event_id,
                    "type": "event",
                    "label": row["title"],
                    "group": row.get("domain") or "event",
                    "weight": 3,
                    "metadata": {
                        "domain": row.get("domain"),
                        "event_type": row.get("event_type"),
                        "provider": row.get("provider"),
                        "session_id": row.get("session_id"),
                        "tags": tags,
                        "created_at": row.get("created_at"),
                        **metadata,
                    },
                }
            )
            self.add_edge(system_id, event_id, "records")
            self.add_edge(f"domain:{row['domain']}", event_id, "contains")
            if row.get("note_id"):
                self.add_edge(event_id, f"note:{row['note_id']}", "wrote")
            if row.get("memory_id"):
                self.add_edge(event_id, f"memory:{row['memory_id']}", "captured")

        handoff_rows = _sqlite_rows(
            db_path,
            """
            SELECT id, domain, status, summary, next_actions_json, source_session_id,
                   accepted_by, note_id, created_at, accepted_at
            FROM handoffs
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (min(self.options.limit, 50),),
        )
        for row in handoff_rows:
            handoff_id = f"handoff:{row['id']}"
            self.add_node(
                {
                    "id": handoff_id,
                    "type": "handoff",
                    "label": _clip(row["summary"], 80),
                    "group": row.get("status") or "handoff",
                    "weight": 3,
                    "metadata": {
                        "domain": row.get("domain"),
                        "status": row.get("status"),
                        "next_actions": _json_loads(row.get("next_actions_json"), []),
                        "source_session_id": row.get("source_session_id"),
                        "accepted_by": row.get("accepted_by"),
                        "created_at": row.get("created_at"),
                        "accepted_at": row.get("accepted_at"),
                    },
                }
            )
            self.add_edge(system_id, handoff_id, "handoff")
            self.add_edge(f"domain:{row['domain']}", handoff_id, "contains")
            if row.get("note_id"):
                self.add_edge(handoff_id, f"note:{row['note_id']}", "documented")

        proposal_rows = _sqlite_rows(
            db_path,
            """
            SELECT id, domain, title, proposal_type, confidence, status,
                   evidence_json, note_id, created_at, applied_at
            FROM evolution_proposals
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (min(self.options.limit, 50),),
        )
        for row in proposal_rows:
            proposal_id = f"proposal:{row['id']}"
            self.add_node(
                {
                    "id": proposal_id,
                    "type": "proposal",
                    "label": row["title"],
                    "group": row.get("status") or "proposal",
                    "weight": 2,
                    "metadata": {
                        "domain": row.get("domain"),
                        "proposal_type": row.get("proposal_type"),
                        "confidence": row.get("confidence"),
                        "status": row.get("status"),
                        "evidence": _json_loads(row.get("evidence_json"), []),
                        "created_at": row.get("created_at"),
                        "applied_at": row.get("applied_at"),
                    },
                }
            )
            self.add_edge(system_id, proposal_id, "evolves")
            self.add_edge(f"domain:{row['domain']}", proposal_id, "contains")
            if row.get("note_id"):
                self.add_edge(proposal_id, f"note:{row['note_id']}", "applied")

    def _add_mnemosyne_bank(self, brain_id: str) -> None:
        db_path = Path(self.system.brain.memory.db_path)
        if not db_path.exists():
            self.warnings.append(f"Mnemosyne bank database not found: {db_path}")
            return
        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                if not _table_exists(conn, "memories"):
                    return
                rows = [
                    dict(row)
                    for row in conn.execute(
                        """
                        SELECT id, content, source, timestamp, session_id,
                               importance, metadata_json, created_at
                        FROM memories
                        ORDER BY created_at DESC
                        LIMIT ?
                        """,
                        (self.options.limit,),
                    ).fetchall()
                ]
        except sqlite3.Error as exc:
            self.warnings.append(f"Could not read Mnemosyne bank: {exc}")
            return

        for row in rows:
            memory_id = f"memory:{row['id']}"
            metadata = _json_loads(row.get("metadata_json"), {})
            self.add_node(
                {
                    "id": memory_id,
                    "type": "memory",
                    "label": _clip(metadata.get("title") or row.get("content"), 72),
                    "group": "mnemosyne",
                    "weight": 2 + float(row.get("importance") or 0),
                    "metadata": {
                        "source": row.get("source"),
                        "session_id": row.get("session_id"),
                        "importance": row.get("importance"),
                        "created_at": row.get("created_at"),
                        "timestamp": row.get("timestamp"),
                        "content": _clip(row.get("content"), 280),
                        **metadata,
                    },
                }
            )
            self.add_edge(brain_id, memory_id, "remembers")

    def _add_openmemory(self) -> None:
        database_url = self.options.openmemory_database_url or os.environ.get("DATABASE_URL") or "sqlite:///./openmemory.db"
        db_path = _sqlite_url_path(database_url, base_dir=self.options.openmemory_base_dir)
        openmemory_id = "openmemory:api"
        self.add_node(
            {
                "id": openmemory_id,
                "type": "openmemory",
                "label": "OpenMemory API",
                "group": "openmemory",
                "weight": 5,
                "metadata": {
                    "root": str(OPENMEMORY_ROOT),
                    "database_url": database_url if database_url and "://" not in database_url else None,
                    "sqlite_path": str(db_path) if db_path else None,
                },
            }
        )
        self.add_edge("system:clawd-memory", openmemory_id, "bridges")
        if not db_path:
            self.warnings.append("OpenMemory database is not a local SQLite URL; graph includes metadata only.")
            return
        if not db_path.exists():
            self.warnings.append(f"OpenMemory database not found: {db_path}")
            return

        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                if _table_exists(conn, "apps"):
                    for row in conn.execute(
                        "SELECT id, name, description, is_active, created_at, updated_at FROM apps LIMIT ?",
                        (self.options.limit,),
                    ).fetchall():
                        app_id = f"openmemory:app:{row['id']}"
                        self.add_node(
                            {
                                "id": app_id,
                                "type": "app",
                                "label": row["name"],
                                "group": "openmemory",
                                "weight": 2,
                                "metadata": dict(row),
                            }
                        )
                        self.add_edge(openmemory_id, app_id, "owns")
                if _table_exists(conn, "memories"):
                    rows = conn.execute(
                        """
                        SELECT m.id, m.content, m.state, m.created_at, m.updated_at,
                               m.metadata, a.id AS app_id, a.name AS app_name, u.user_id AS external_user_id
                        FROM memories m
                        LEFT JOIN apps a ON m.app_id = a.id
                        LEFT JOIN users u ON m.user_id = u.id
                        WHERE COALESCE(m.state, '') != 'deleted'
                        ORDER BY m.created_at DESC
                        LIMIT ?
                        """,
                        (self.options.limit,),
                    ).fetchall()
                    for row in rows:
                        memory_id = f"openmemory:memory:{row['id']}"
                        self.add_node(
                            {
                                "id": memory_id,
                                "type": "openmemory_memory",
                                "label": _clip(row["content"], 72),
                                "group": "openmemory",
                                "weight": 2,
                                "metadata": {
                                    "state": row["state"],
                                    "content": _clip(row["content"], 280),
                                    "created_at": row["created_at"],
                                    "updated_at": row["updated_at"],
                                    "app_name": row["app_name"],
                                    "user_id": row["external_user_id"],
                                    "metadata": _json_loads(row["metadata"], {}),
                                },
                            }
                        )
                        self.add_edge(openmemory_id, memory_id, "stores")
                        if row["app_id"]:
                            self.add_edge(f"openmemory:app:{row['app_id']}", memory_id, "created")
        except sqlite3.Error as exc:
            self.warnings.append(f"Could not read OpenMemory database: {exc}")

    def _add_openclaw(self, brain_id: str) -> None:
        root = Path(self.options.openclaw_root)
        package = _read_json(root / "package.json")
        plugin = _read_json(root / "openclaw.plugin.json")
        plugin_id = f"openclaw:{plugin.get('id') or package.get('name') or 'plugin'}"
        self.add_node(
            {
                "id": plugin_id,
                "type": "openclaw",
                "label": "OpenClawd",
                "group": "openclaw",
                "weight": 5,
                "metadata": {
                    "root": str(root),
                    "package": package.get("name"),
                    "version": package.get("version"),
                    "plugin_id": plugin.get("id"),
                    "kind": plugin.get("kind"),
                },
            }
        )
        self.add_edge(brain_id, plugin_id, "powers")
        self.add_edge(plugin_id, "openmemory:api", "replaces")

        schema = plugin.get("configSchema", {}).get("properties", {})
        for key in sorted(schema):
            option_id = f"openclaw:option:{key}"
            self.add_node(
                {
                    "id": option_id,
                    "type": "config",
                    "label": key,
                    "group": "openclaw",
                    "weight": 1,
                    "metadata": schema[key],
                }
            )
            self.add_edge(plugin_id, option_id, "configures")

    def _stats(self) -> Dict[str, Any]:
        by_type: Dict[str, int] = {}
        by_group: Dict[str, int] = {}
        for node in self.nodes.values():
            by_type[node["type"]] = by_type.get(node["type"], 0) + 1
            by_group[node["group"]] = by_group.get(node["group"], 0) + 1
        return {
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "by_type": by_type,
            "by_group": by_group,
        }


def build_openclawd_graph(
    system: Optional[ClawdMemorySystem] = None,
    *,
    options: Optional[OpenClawdGraphOptions] = None,
) -> Dict[str, Any]:
    system = system or ClawdMemorySystem()
    return GraphBuilder(system, options).build()


def create_system(
    *,
    bank: str = DEFAULT_BANK,
    vault: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> ClawdMemorySystem:
    if data_dir:
        os.environ["MNEMOSYNE_DATA_DIR"] = str(data_dir)
    config = BrainConfig(bank=bank)
    if vault:
        config.vault_path = Path(vault)
    brain = ClawdBrain(config)
    return ClawdMemorySystem(SystemConfig.from_env(config), brain=brain)


VISUALIZATION_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>OpenClawd Memory Graph</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #080a0f;
      --panel: #10141d;
      --line: #293241;
      --text: #f6f8fb;
      --muted: #9aa6b2;
      --green: #2dd4bf;
      --blue: #60a5fa;
      --amber: #f59e0b;
      --rose: #fb7185;
      --violet: #a78bfa;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      background: var(--bg);
      color: var(--text);
      overflow: hidden;
    }
    .shell { display: grid; grid-template-rows: 56px 1fr; width: 100vw; height: 100vh; }
    header {
      display: flex; align-items: center; justify-content: space-between;
      padding: 0 18px; border-bottom: 1px solid var(--line); background: #0b0f16;
    }
    .brand { display: flex; align-items: center; gap: 12px; font-weight: 700; }
    .mark {
      width: 30px; height: 30px; border-radius: 8px;
      background: conic-gradient(from 180deg, var(--green), var(--blue), var(--violet), var(--amber), var(--green));
    }
    .toolbar { display: flex; align-items: center; gap: 8px; }
    button, input, select {
      height: 34px; border: 1px solid var(--line); border-radius: 7px;
      background: #111827; color: var(--text); padding: 0 10px; font: inherit;
    }
    button { cursor: pointer; }
    button:hover { border-color: #4b5563; background: #182234; }
    input { width: min(30vw, 360px); }
    main { display: grid; grid-template-columns: 1fr 320px; min-height: 0; }
    canvas { display: block; width: 100%; height: 100%; background: #090d14; }
    aside {
      border-left: 1px solid var(--line); background: var(--panel);
      padding: 16px; overflow: auto;
    }
    .status { display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: 13px; }
    .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--rose); }
    .dot.live { background: var(--green); }
    .statgrid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; margin: 14px 0; }
    .stat { border: 1px solid var(--line); border-radius: 8px; padding: 10px; background: #0b111b; }
    .stat b { display: block; font-size: 20px; }
    .stat span { color: var(--muted); font-size: 12px; }
    h1, h2 { margin: 0; font-size: 16px; }
    h2 { margin-top: 16px; margin-bottom: 8px; color: var(--muted); font-size: 12px; text-transform: uppercase; }
    pre { white-space: pre-wrap; word-break: break-word; color: #dbe4ee; font-size: 12px; }
    .legend { display: grid; gap: 7px; }
    .legend div { display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: 13px; }
    .swatch { width: 10px; height: 10px; border-radius: 50%; }
    @media (max-width: 900px) {
      main { grid-template-columns: 1fr; grid-template-rows: 1fr 240px; }
      aside { border-left: 0; border-top: 1px solid var(--line); }
      input { width: 34vw; }
    }
  </style>
</head>
<body>
  <div class="shell">
    <header>
      <div class="brand"><div class="mark"></div><span>OpenClawd Memory Graph</span></div>
      <div class="toolbar">
        <input id="query" placeholder="Search" />
        <select id="type"><option value="all">All</option></select>
        <button id="fit">Fit</button>
        <button id="live">Pause</button>
      </div>
    </header>
    <main>
      <canvas id="graph"></canvas>
      <aside>
        <div class="status"><span id="dot" class="dot"></span><span id="status">Connecting</span></div>
        <div class="statgrid">
          <div class="stat"><b id="nodeCount">0</b><span>nodes</span></div>
          <div class="stat"><b id="edgeCount">0</b><span>edges</span></div>
        </div>
        <h1 id="selectedTitle">Clawd Memory</h1>
        <pre id="selectedBody"></pre>
        <h2>Legend</h2>
        <div class="legend" id="legend"></div>
      </aside>
    </main>
  </div>
  <script>
    const canvas = document.getElementById('graph');
    const ctx = canvas.getContext('2d');
    const statusEl = document.getElementById('status');
    const dot = document.getElementById('dot');
    const nodeCount = document.getElementById('nodeCount');
    const edgeCount = document.getElementById('edgeCount');
    const selectedTitle = document.getElementById('selectedTitle');
    const selectedBody = document.getElementById('selectedBody');
    const queryInput = document.getElementById('query');
    const typeSelect = document.getElementById('type');
    const fitButton = document.getElementById('fit');
    const liveButton = document.getElementById('live');
    const legend = document.getElementById('legend');
    const palette = {
      brain: '#2dd4bf', system: '#60a5fa', domain: '#f59e0b', note: '#a78bfa',
      memory: '#34d399', event: '#fb7185', handoff: '#f97316', proposal: '#c084fc',
      openmemory: '#38bdf8', openmemory_memory: '#22c55e', openclaw: '#facc15',
      app: '#93c5fd', tag: '#94a3b8', config: '#eab308', wiki: '#f472b6'
    };
    let graph = {nodes: [], edges: [], stats: {}};
    let points = new Map();
    let live = true;
    let selected = null;
    let scale = 1;
    let offset = {x: 0, y: 0};

    function resize() {
      const rect = canvas.getBoundingClientRect();
      canvas.width = Math.floor(rect.width * devicePixelRatio);
      canvas.height = Math.floor(rect.height * devicePixelRatio);
      ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    }
    window.addEventListener('resize', resize);
    resize();

    function hash(s) {
      let h = 0;
      for (let i = 0; i < s.length; i++) h = ((h << 5) - h + s.charCodeAt(i)) | 0;
      return Math.abs(h);
    }
    function syncPoints() {
      const rect = canvas.getBoundingClientRect();
      for (const node of graph.nodes) {
        if (!points.has(node.id)) {
          const h = hash(node.id);
          points.set(node.id, {
            x: (h % Math.max(rect.width, 1)),
            y: ((h / 997) % Math.max(rect.height, 1)),
            vx: 0, vy: 0
          });
        }
      }
      for (const id of [...points.keys()]) {
        if (!graph.nodes.some((node) => node.id === id)) points.delete(id);
      }
    }
    function filteredNodes() {
      const q = queryInput.value.toLowerCase().trim();
      const t = typeSelect.value;
      return graph.nodes.filter((node) => {
        const matchesType = t === 'all' || node.type === t;
        const text = `${node.label} ${node.type} ${JSON.stringify(node.metadata || {})}`.toLowerCase();
        return matchesType && (!q || text.includes(q));
      });
    }
    function tick(nodes, nodeIds) {
      const rect = canvas.getBoundingClientRect();
      const cx = rect.width / 2, cy = rect.height / 2;
      for (const node of nodes) {
        const p = points.get(node.id);
        p.vx += (cx - p.x) * 0.0008;
        p.vy += (cy - p.y) * 0.0008;
      }
      for (const edge of graph.edges) {
        if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target)) continue;
        const a = points.get(edge.source), b = points.get(edge.target);
        const dx = b.x - a.x, dy = b.y - a.y;
        const dist = Math.max(1, Math.hypot(dx, dy));
        const target = 105;
        const force = (dist - target) * 0.0008;
        const fx = dx / dist * force, fy = dy / dist * force;
        a.vx += fx; a.vy += fy; b.vx -= fx; b.vy -= fy;
      }
      for (let i = 0; i < nodes.length; i++) {
        const a = points.get(nodes[i].id);
        for (let j = i + 1; j < nodes.length; j++) {
          const b = points.get(nodes[j].id);
          const dx = b.x - a.x, dy = b.y - a.y;
          const dist = Math.max(1, Math.hypot(dx, dy));
          if (dist > 160) continue;
          const force = 16 / (dist * dist);
          a.vx -= dx * force; a.vy -= dy * force; b.vx += dx * force; b.vy += dy * force;
        }
      }
      for (const node of nodes) {
        const p = points.get(node.id);
        p.vx *= 0.86; p.vy *= 0.86; p.x += p.vx; p.y += p.vy;
      }
    }
    function draw() {
      const rect = canvas.getBoundingClientRect();
      ctx.clearRect(0, 0, rect.width, rect.height);
      const nodes = filteredNodes();
      const nodeIds = new Set(nodes.map((node) => node.id));
      tick(nodes, nodeIds);
      ctx.save();
      ctx.translate(offset.x, offset.y);
      ctx.scale(scale, scale);
      ctx.lineWidth = 1 / scale;
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.28)';
      for (const edge of graph.edges) {
        if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target)) continue;
        const a = points.get(edge.source), b = points.get(edge.target);
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      }
      for (const node of nodes) {
        const p = points.get(node.id);
        const r = Math.max(5, Math.min(18, 5 + Number(node.weight || 1) * 1.5));
        ctx.beginPath();
        ctx.fillStyle = palette[node.type] || '#cbd5e1';
        ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
        ctx.fill();
        if (selected && selected.id === node.id) {
          ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 2 / scale; ctx.stroke();
        }
        if (r > 9 || node.type === 'brain' || node.type === 'openclaw') {
          ctx.fillStyle = '#e5edf5';
          ctx.font = `${12 / scale}px Inter, sans-serif`;
          ctx.fillText(String(node.label).slice(0, 28), p.x + r + 4, p.y + 4);
        }
      }
      ctx.restore();
      requestAnimationFrame(draw);
    }
    requestAnimationFrame(draw);

    function fit() { scale = 1; offset = {x: 0, y: 0}; }
    fitButton.onclick = fit;
    queryInput.oninput = () => {};
    typeSelect.onchange = () => {};
    liveButton.onclick = () => {
      live = !live;
      liveButton.textContent = live ? 'Pause' : 'Live';
    };
    canvas.addEventListener('click', (event) => {
      const rect = canvas.getBoundingClientRect();
      const x = (event.clientX - rect.left - offset.x) / scale;
      const y = (event.clientY - rect.top - offset.y) / scale;
      let best = null, bestDist = 20;
      for (const node of filteredNodes()) {
        const p = points.get(node.id);
        const d = Math.hypot(p.x - x, p.y - y);
        if (d < bestDist) { best = node; bestDist = d; }
      }
      selected = best;
      selectedTitle.textContent = best ? best.label : 'Clawd Memory';
      selectedBody.textContent = best ? JSON.stringify(best, null, 2) : '';
    });
    function update(snapshot) {
      if (!live) return;
      graph = snapshot;
      syncPoints();
      nodeCount.textContent = snapshot.nodes.length;
      edgeCount.textContent = snapshot.edges.length;
      dot.classList.add('live');
      statusEl.textContent = `Live ${snapshot.generated_at}`;
      const types = [...new Set(snapshot.nodes.map((node) => node.type))].sort();
      const previous = typeSelect.value;
      typeSelect.innerHTML = '<option value="all">All</option>' + types.map((type) => `<option value="${type}">${type}</option>`).join('');
      typeSelect.value = types.includes(previous) ? previous : 'all';
      legend.innerHTML = types.map((type) => `<div><span class="swatch" style="background:${palette[type] || '#cbd5e1'}"></span>${type}</div>`).join('');
    }
    fetch('/api/graph').then((r) => r.json()).then(update).catch(() => {});
    const source = new EventSource('/events');
    source.addEventListener('graph', (event) => update(JSON.parse(event.data)));
    source.onerror = () => { dot.classList.remove('live'); statusEl.textContent = 'Reconnecting'; };
  </script>
</body>
</html>
"""


class OpenClawdGraphHandler(BaseHTTPRequestHandler):
    server_version = "OpenClawdGraph/1.0"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            self._send_text(VISUALIZATION_HTML, "text/html; charset=utf-8")
            return
        if parsed.path == "/api/graph":
            self._send_json(self.server.snapshot())  # type: ignore[attr-defined]
            return
        if parsed.path == "/events":
            self._send_events()
            return
        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[openclawd] " + fmt % args + "\n")

    def _send_text(self, body: str, content_type: str) -> None:
        payload = body.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, value: Dict[str, Any]) -> None:
        self._send_text(json.dumps(value, default=str), "application/json; charset=utf-8")

    def _send_events(self) -> None:
        params = parse_qs(urlparse(self.path).query)
        interval = float(params.get("interval", ["1.5"])[0])
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        last = None
        while True:
            try:
                snapshot = self.server.snapshot()  # type: ignore[attr-defined]
                fingerprint = snapshot.get("fingerprint")
                if fingerprint != last:
                    payload = json.dumps(snapshot, default=str)
                    self.wfile.write(f"event: graph\ndata: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    last = fingerprint
                time.sleep(interval)
            except (BrokenPipeError, ConnectionResetError):
                return


class OpenClawdGraphServer(ThreadingHTTPServer):
    def __init__(
        self,
        address: Tuple[str, int],
        system: ClawdMemorySystem,
        options: OpenClawdGraphOptions,
    ):
        super().__init__(address, OpenClawdGraphHandler)
        self.system = system
        self.options = options

    def snapshot(self) -> Dict[str, Any]:
        return build_openclawd_graph(self.system, options=self.options)


def run_visualization_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    bank: str = DEFAULT_BANK,
    vault: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    limit: int = 250,
    openmemory_database_url: Optional[str] = None,
) -> None:
    system = create_system(bank=bank, vault=vault, data_dir=data_dir)
    options = OpenClawdGraphOptions(limit=limit, openmemory_database_url=openmemory_database_url)
    server = OpenClawdGraphServer((host, port), system, options)
    print(f"OpenClawd graph server: http://{host}:{port}", flush=True)
    server.serve_forever()


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Serve the OpenClawd realtime memory graph")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--bank", default=DEFAULT_BANK)
    parser.add_argument("--vault", default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--limit", type=int, default=250)
    parser.add_argument("--openmemory-database-url", default=None)
    args = parser.parse_args(argv)
    run_visualization_server(
        host=args.host,
        port=args.port,
        bank=args.bank,
        vault=Path(args.vault) if args.vault else None,
        data_dir=Path(args.data_dir) if args.data_dir else None,
        limit=args.limit,
        openmemory_database_url=args.openmemory_database_url,
    )


if __name__ == "__main__":
    main()
