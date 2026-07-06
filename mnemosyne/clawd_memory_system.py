"""
Clawd persistent memory system.

This layer turns Clawd Memory into a provider-agnostic operating memory for
trading, development, and enterprise work. The local Clawd vault remains the
source of truth; Honcho and Convex are optional sync providers.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from mnemosyne.clawd_brain import BrainConfig, ClawdBrain, detect_tags, utc_now
from mnemosyne.core.importers.honcho import HonchoImporter


SYSTEM_DB_NAME = "clawd-system.db"

ENV_CONVEX_URL = "CLAWD_MEMORY_CONVEX_URL"
ENV_CONVEX_URL_FALLBACK = "CONVEX_URL"
ENV_CONVEX_TOKEN = "CLAWD_MEMORY_CONVEX_TOKEN"
ENV_CONVEX_TOKEN_FALLBACK = "CONVEX_DEPLOY_KEY"
ENV_CONVEX_PATH = "CLAWD_MEMORY_CONVEX_PATH"
ENV_HONCHO_WORKSPACE = "CLAWD_HONCHO_WORKSPACE_ID"
ENV_HONCHO_WORKSPACE_FALLBACK = "HONCHO_WORKSPACE_ID"

DOMAINS = ("trading", "development", "enterprise")

DOMAIN_KEYWORDS = {
    "trading": {
        "alpha",
        "ask",
        "bid",
        "dex",
        "entry",
        "exit",
        "fill",
        "funding",
        "jupiter",
        "liquidity",
        "market",
        "oracle",
        "order",
        "perp",
        "pnl",
        "position",
        "price",
        "raydium",
        "risk",
        "signal",
        "slippage",
        "solana",
        "token",
        "trade",
        "wallet",
    },
    "development": {
        "api",
        "architecture",
        "branch",
        "build",
        "ci",
        "code",
        "commit",
        "deploy",
        "docs",
        "function",
        "issue",
        "module",
        "package",
        "pr",
        "repo",
        "sdk",
        "test",
        "tool",
        "types",
    },
    "enterprise": {
        "account",
        "audit",
        "client",
        "compliance",
        "customer",
        "governance",
        "incident",
        "policy",
        "privacy",
        "procurement",
        "roadmap",
        "sla",
        "stakeholder",
        "team",
        "tenant",
        "vendor",
    },
}


@dataclass(frozen=True)
class MemoryProfile:
    """Domain-specific defaults for persistent Clawd memory."""

    name: str
    default_kind: str
    channel_id: str
    tags: Sequence[str]
    importance: float


PROFILES: Dict[str, MemoryProfile] = {
    "trading": MemoryProfile(
        name="trading",
        default_kind="signal",
        channel_id="clawd-trading",
        tags=("trading", "risk"),
        importance=0.74,
    ),
    "development": MemoryProfile(
        name="development",
        default_kind="agent",
        channel_id="clawd-development",
        tags=("development", "agent"),
        importance=0.68,
    ),
    "enterprise": MemoryProfile(
        name="enterprise",
        default_kind="agent",
        channel_id="clawd-enterprise",
        tags=("enterprise", "governance"),
        importance=0.72,
    ),
}

EVENT_KIND_OVERRIDES = {
    "decision": "agent",
    "handoff": "agent",
    "lesson": "agent",
    "policy": "agent",
    "research": "research",
    "risk": "signal",
    "signal": "signal",
    "sync": "agent",
    "trade": "trade",
}


def _hash_id(prefix: str, *parts: Any) -> str:
    payload = json.dumps(parts, sort_keys=True, default=str)
    return f"{prefix}_{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}"


def _safe_json_loads(value: str, default: Any) -> Any:
    try:
        return json.loads(value) if value else default
    except (TypeError, json.JSONDecodeError):
        return default


def _redact_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    return re.sub(r"//([^/@:]+):([^/@]+)@", r"//***:***@", url)


def _env_list(name: str, default: Sequence[str]) -> List[str]:
    raw = os.environ.get(name)
    if not raw:
        return list(default)
    values = [item.strip() for item in raw.split(",") if item.strip()]
    return values or list(default)


def classify_domain(*texts: str, default: str = "development") -> str:
    """Classify text into trading, development, or enterprise."""
    haystack = " ".join(texts).lower()
    scores = {domain: 0 for domain in DOMAINS}
    tokens = set(re.findall(r"[a-z0-9_+-]+", haystack))
    for domain, keywords in DOMAIN_KEYWORDS.items():
        scores[domain] = sum(1 for word in keywords if word in tokens or word in haystack)
    winner = max(scores, key=scores.get)
    return winner if scores[winner] > 0 else default


@dataclass
class SystemConfig:
    """Runtime config for the Clawd persistent memory system."""

    brain_config: BrainConfig = field(default_factory=BrainConfig)
    default_domain: str = "development"
    provider_order: List[str] = field(default_factory=lambda: ["local", "convex", "honcho"])
    convex_url: Optional[str] = None
    convex_token: Optional[str] = None
    convex_path: str = "/api/clawd-memory"
    honcho_api_key: Optional[str] = None
    honcho_workspace_id: str = "default"
    network_timeout: float = 15.0

    @classmethod
    def from_env(cls, brain_config: Optional[BrainConfig] = None) -> "SystemConfig":
        return cls(
            brain_config=brain_config or BrainConfig(),
            default_domain=os.environ.get("CLAWD_MEMORY_DOMAIN", "development"),
            provider_order=_env_list("CLAWD_MEMORY_PROVIDER_ORDER", ["local", "convex", "honcho"]),
            convex_url=os.environ.get(ENV_CONVEX_URL) or os.environ.get(ENV_CONVEX_URL_FALLBACK),
            convex_token=os.environ.get(ENV_CONVEX_TOKEN) or os.environ.get(ENV_CONVEX_TOKEN_FALLBACK),
            convex_path=os.environ.get(ENV_CONVEX_PATH, "/api/clawd-memory"),
            honcho_api_key=os.environ.get("HONCHO_API_KEY"),
            honcho_workspace_id=(
                os.environ.get(ENV_HONCHO_WORKSPACE)
                or os.environ.get(ENV_HONCHO_WORKSPACE_FALLBACK)
                or "default"
            ),
        )


class ClawdMemorySystem:
    """
    Provider-agnostic persistent memory orchestrator for Clawd agents.

    The local Clawd vault and Mnemosyne bank are authoritative. External
    providers are adapters that can import from, export to, or mirror the local
    event stream when explicitly invoked.
    """

    def __init__(
        self,
        config: Optional[SystemConfig] = None,
        brain: Optional[ClawdBrain] = None,
    ):
        self.config = config or SystemConfig.from_env()
        self.brain = brain or ClawdBrain(self.config.brain_config)
        self.system_db_path = self.brain.index_db_path.parent / SYSTEM_DB_NAME
        self._init_system_db()

    def _init_system_db(self) -> None:
        self.system_db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.system_db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS system_events (
                    id TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    memory_id TEXT,
                    note_id TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_system_events_domain ON system_events(domain)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_system_events_session ON system_events(session_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_system_events_created ON system_events(created_at)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS handoffs (
                    id TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    next_actions_json TEXT NOT NULL,
                    source_session_id TEXT NOT NULL,
                    accepted_by TEXT,
                    note_id TEXT,
                    created_at TEXT NOT NULL,
                    accepted_at TEXT
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_handoffs_domain_status ON handoffs(domain, status)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS evolution_proposals (
                    id TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    title TEXT NOT NULL,
                    proposal_type TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    status TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    note_id TEXT,
                    created_at TEXT NOT NULL,
                    applied_at TEXT
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_evolution_domain_status ON evolution_proposals(domain, status)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS provider_state (
                    provider TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    last_sync_at TEXT,
                    metadata_json TEXT NOT NULL,
                    error TEXT
                )
                """
            )

    def resolve_domain(self, domain: str, *texts: str) -> str:
        if domain and domain not in {"auto", "all", "*"}:
            if domain not in PROFILES:
                raise ValueError(f"Unknown memory domain '{domain}'. Expected: {', '.join(DOMAINS)}")
            return domain
        return classify_domain(*texts, default=self.config.default_domain)

    def _profile(self, domain: str) -> MemoryProfile:
        return PROFILES[self.resolve_domain(domain)]

    def _kind_for(self, domain: str, event_type: str) -> str:
        if event_type in EVENT_KIND_OVERRIDES:
            return EVENT_KIND_OVERRIDES[event_type]
        return self._profile(domain).default_kind

    def capture(
        self,
        title: str,
        content: str,
        *,
        domain: str = "auto",
        event_type: str = "observation",
        provider: str = "local",
        session_id: Optional[str] = None,
        tags: Iterable[str] = (),
        metadata: Optional[Dict[str, Any]] = None,
        importance: Optional[float] = None,
        remember: bool = True,
    ) -> Dict[str, Any]:
        """Capture a durable event and optionally write it to Clawd Memory."""
        resolved_domain = self.resolve_domain(domain, title, content)
        profile = self._profile(resolved_domain)
        now = utc_now()
        event_session = session_id or self.config.brain_config.session_id
        metadata = dict(metadata or {})
        metadata.update(
            {
                "domain": resolved_domain,
                "event_type": event_type,
                "provider": provider,
                "system": "clawd-memory-system",
                "session_id": event_session,
            }
        )
        all_tags = sorted(
            set(detect_tags(f"{title}\n{content}", [*profile.tags, *tags, resolved_domain, event_type]))
        )

        note_id = None
        memory_id = None
        note_path = None
        if remember:
            note = self.brain.remember(
                title,
                content,
                kind=self._kind_for(resolved_domain, event_type),
                source=f"system:{provider}:{event_type}",
                tags=all_tags,
                metadata=metadata,
                importance=importance if importance is not None else profile.importance,
            )
            note_id = note.get("id")
            memory_id = note.get("memory_id")
            note_path = note.get("path")

        event_id = _hash_id("evt", resolved_domain, event_type, title, content, provider, event_session, now)
        with sqlite3.connect(self.system_db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO system_events
                (id, domain, event_type, title, content, provider, session_id,
                 tags_json, metadata_json, memory_id, note_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    resolved_domain,
                    event_type,
                    title,
                    content,
                    provider,
                    event_session,
                    json.dumps(all_tags),
                    json.dumps(metadata, sort_keys=True, default=str),
                    memory_id,
                    note_id,
                    now,
                ),
            )

        return {
            "id": event_id,
            "domain": resolved_domain,
            "event_type": event_type,
            "provider": provider,
            "session_id": event_session,
            "tags": all_tags,
            "memory_id": memory_id,
            "note_id": note_id,
            "path": note_path,
            "created_at": now,
        }

    def recall(self, query: str, *, domain: str = "auto", top_k: int = 8) -> Dict[str, Any]:
        """Recall memories from local Clawd Memory plus system event history."""
        resolved_domain = None if domain in {"all", "*"} else self.resolve_domain(domain, query)
        domain_query = query if resolved_domain is None else f"{resolved_domain} {query}"
        local = self.brain.recall(domain_query, top_k=top_k)
        events = self._search_events(query, domain=resolved_domain, top_k=top_k)
        handoff = self.latest_handoff(domain=resolved_domain or "all")
        return {
            "query": query,
            "domain": resolved_domain or "all",
            "provider_order": self.config.provider_order,
            "local": local,
            "events": events,
            "open_handoff": handoff,
        }

    def _search_events(
        self,
        query: str,
        *,
        domain: Optional[str],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        terms = [t for t in re.split(r"\W+", query.lower()) if len(t) > 2]
        if not terms:
            return []
        params: List[Any] = []
        where = ""
        if domain:
            where = "WHERE domain = ?"
            params.append(domain)
        with sqlite3.connect(self.system_db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT * FROM system_events {where} ORDER BY created_at DESC LIMIT 500",
                params,
            ).fetchall()

        scored: List[Dict[str, Any]] = []
        for row in rows:
            tags = _safe_json_loads(row["tags_json"], [])
            text = f"{row['title']} {row['content']} {' '.join(tags)}".lower()
            score = sum(1 for term in terms if term in text)
            if score:
                item = dict(row)
                item["score"] = score
                item["tags"] = tags
                item["metadata"] = _safe_json_loads(item.pop("metadata_json"), {})
                item.pop("tags_json", None)
                scored.append(item)
        return sorted(scored, key=lambda item: (item["score"], item["created_at"]), reverse=True)[:top_k]

    def begin_handoff(
        self,
        summary: str,
        *,
        next_actions: Iterable[str] = (),
        domain: str = "auto",
        source_session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Open a durable handoff for the next agent/session."""
        actions = [action.strip() for action in next_actions if action and action.strip()]
        resolved_domain = self.resolve_domain(domain, summary, " ".join(actions))
        now = utc_now()
        title = f"{resolved_domain.title()} Handoff - {now}"
        body_lines = [summary.strip(), "", "Next actions:"]
        body_lines.extend(f"- {action}" for action in actions)
        body = "\n".join(body_lines).strip()
        note = self.brain.remember(
            title,
            body,
            kind="agent",
            source="system:handoff",
            tags=[resolved_domain, "handoff", "persistent"],
            metadata={"domain": resolved_domain, "handoff_status": "open"},
            importance=0.86,
        )
        handoff_id = _hash_id("handoff", resolved_domain, summary, actions, now)
        with sqlite3.connect(self.system_db_path) as conn:
            conn.execute(
                """
                INSERT INTO handoffs
                (id, domain, status, summary, next_actions_json, source_session_id,
                 accepted_by, note_id, created_at, accepted_at)
                VALUES (?, ?, 'open', ?, ?, ?, NULL, ?, ?, NULL)
                """,
                (
                    handoff_id,
                    resolved_domain,
                    summary,
                    json.dumps(actions),
                    source_session_id or self.config.brain_config.session_id,
                    note.get("id"),
                    now,
                ),
            )
        return {
            "id": handoff_id,
            "domain": resolved_domain,
            "status": "open",
            "summary": summary,
            "next_actions": actions,
            "note_id": note.get("id"),
            "path": note.get("path"),
            "created_at": now,
        }

    def latest_handoff(self, *, domain: str = "all") -> Optional[Dict[str, Any]]:
        """Return the newest open handoff without mutating it."""
        params: List[Any] = []
        where = "status = 'open'"
        if domain not in {"all", "*", None}:
            resolved = self.resolve_domain(domain)
            where += " AND domain = ?"
            params.append(resolved)
        with sqlite3.connect(self.system_db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                f"SELECT * FROM handoffs WHERE {where} ORDER BY created_at DESC LIMIT 1",
                params,
            ).fetchone()
        return self._handoff_row(row) if row else None

    def accept_handoff(self, *, domain: str = "all", accepted_by: str = "agent") -> Optional[Dict[str, Any]]:
        """Accept and close the latest open handoff."""
        handoff = self.latest_handoff(domain=domain)
        if not handoff:
            return None
        now = utc_now()
        with sqlite3.connect(self.system_db_path) as conn:
            conn.execute(
                """
                UPDATE handoffs
                SET status = 'accepted', accepted_by = ?, accepted_at = ?
                WHERE id = ?
                """,
                (accepted_by, now, handoff["id"]),
            )
        handoff["status"] = "accepted"
        handoff["accepted_by"] = accepted_by
        handoff["accepted_at"] = now
        return handoff

    def _handoff_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["next_actions"] = _safe_json_loads(item.pop("next_actions_json"), [])
        return item

    def auto_evolve(
        self,
        *,
        domain: str = "all",
        apply: bool = False,
        min_confidence: float = 0.65,
        limit: int = 100,
    ) -> Dict[str, Any]:
        """
        Propose or apply durable learned memories from recent event patterns.

        This path is deterministic and works without an LLM. Provider-backed
        refinement can be layered on top by exporting pending proposals.
        """
        domains = list(DOMAINS) if domain in {"all", "*"} else [self.resolve_domain(domain)]
        proposals: List[Dict[str, Any]] = []
        for resolved_domain in domains:
            rows = self._recent_events(resolved_domain, limit=limit)
            if len(rows) < 2:
                continue
            event_counts: Dict[str, int] = {}
            tag_counts: Dict[str, int] = {}
            for row in rows:
                event_counts[row["event_type"]] = event_counts.get(row["event_type"], 0) + 1
                for tag in row["tags"]:
                    tag_counts[tag] = tag_counts.get(tag, 0) + 1
            event_type = sorted(event_counts.items(), key=lambda item: item[1], reverse=True)[0][0]
            common_tags = [
                tag
                for tag, count in sorted(tag_counts.items(), key=lambda item: item[1], reverse=True)
                if count > 1 and tag not in {resolved_domain, event_type}
            ][:6]
            confidence = min(0.95, 0.45 + min(len(rows), 6) * 0.06 + len(common_tags) * 0.03)
            if confidence < min_confidence:
                continue
            evidence = [
                {
                    "id": row["id"],
                    "title": row["title"],
                    "event_type": row["event_type"],
                    "created_at": row["created_at"],
                }
                for row in rows[:8]
            ]
            title = f"{resolved_domain.title()} Memory Pattern - {event_type}"
            proposal_id = _hash_id("evo", resolved_domain, title, [item["id"] for item in evidence])
            proposal = self._upsert_proposal(
                proposal_id=proposal_id,
                domain=resolved_domain,
                title=title,
                proposal_type="pattern",
                confidence=confidence,
                evidence=evidence,
            )
            if apply and proposal["status"] != "applied":
                proposal = self._apply_proposal(proposal, common_tags=common_tags)
            proposals.append(proposal)
        return {"status": "applied" if apply else "proposed", "proposals": proposals}

    def _recent_events(self, domain: str, *, limit: int) -> List[Dict[str, Any]]:
        with sqlite3.connect(self.system_db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT * FROM system_events
                WHERE domain = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (domain, limit),
            ).fetchall()
        events = []
        for row in rows:
            item = dict(row)
            item["tags"] = _safe_json_loads(item.pop("tags_json"), [])
            item["metadata"] = _safe_json_loads(item.pop("metadata_json"), {})
            events.append(item)
        return events

    def _upsert_proposal(
        self,
        *,
        proposal_id: str,
        domain: str,
        title: str,
        proposal_type: str,
        confidence: float,
        evidence: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        now = utc_now()
        with sqlite3.connect(self.system_db_path) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute(
                """
                INSERT OR IGNORE INTO evolution_proposals
                (id, domain, title, proposal_type, confidence, status,
                 evidence_json, note_id, created_at, applied_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL, ?, NULL)
                """,
                (
                    proposal_id,
                    domain,
                    title,
                    proposal_type,
                    round(confidence, 4),
                    json.dumps(evidence, sort_keys=True, default=str),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM evolution_proposals WHERE id = ?", (proposal_id,)).fetchone()
        return self._proposal_row(row)

    def _apply_proposal(self, proposal: Dict[str, Any], *, common_tags: Sequence[str]) -> Dict[str, Any]:
        evidence = proposal["evidence"]
        body = [
            f"Auto-evolved {proposal['domain']} memory from {len(evidence)} recent events.",
            "",
            f"Proposal type: {proposal['proposal_type']}",
            f"Confidence: {proposal['confidence']:.2f}",
            "",
            "Evidence:",
        ]
        body.extend(f"- {item['title']} ({item['event_type']}, {item['created_at']})" for item in evidence)
        note = self.brain.remember(
            proposal["title"],
            "\n".join(body),
            kind=self._kind_for(proposal["domain"], "lesson"),
            source="system:auto-evolve",
            tags=[proposal["domain"], "auto-evolve", *common_tags],
            metadata={
                "domain": proposal["domain"],
                "proposal_id": proposal["id"],
                "proposal_type": proposal["proposal_type"],
                "confidence": proposal["confidence"],
            },
            importance=max(0.78, min(0.95, proposal["confidence"])),
        )
        now = utc_now()
        with sqlite3.connect(self.system_db_path) as conn:
            conn.execute(
                """
                UPDATE evolution_proposals
                SET status = 'applied', note_id = ?, applied_at = ?
                WHERE id = ?
                """,
                (note.get("id"), now, proposal["id"]),
            )
        proposal.update({"status": "applied", "note_id": note.get("id"), "applied_at": now, "path": note.get("path")})
        return proposal

    def _proposal_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["evidence"] = _safe_json_loads(item.pop("evidence_json"), [])
        return item

    def provider_status(self) -> Dict[str, Any]:
        """Return provider availability without exposing secrets."""
        return {
            "local": {
                "configured": True,
                "available": True,
                "bank": self.config.brain_config.bank,
                "vault": str(self.config.brain_config.vault_path),
            },
            "convex": {
                "configured": bool(self.config.convex_url),
                "available": bool(self.config.convex_url),
                "url": _redact_url(self.config.convex_url),
                "path": self.config.convex_path,
                "token_configured": bool(self.config.convex_token),
            },
            "honcho": {
                "configured": bool(self.config.honcho_api_key),
                "available": bool(self.config.honcho_api_key),
                "workspace_id": self.config.honcho_workspace_id,
                "api_key_configured": bool(self.config.honcho_api_key),
            },
            "provider_order": self.config.provider_order,
        }

    def sync_provider(
        self,
        provider: str,
        *,
        direction: str = "pull",
        domain: str = "all",
        dry_run: bool = False,
        limit: int = 100,
    ) -> Dict[str, Any]:
        """Run an explicit provider sync."""
        provider = provider.lower()
        if provider == "honcho":
            return self._sync_honcho(direction=direction, dry_run=dry_run)
        if provider == "convex":
            return self._sync_convex(direction=direction, domain=domain, dry_run=dry_run, limit=limit)
        raise ValueError("provider must be one of: local, convex, honcho")

    def _sync_honcho(self, *, direction: str, dry_run: bool) -> Dict[str, Any]:
        if direction not in {"pull", "import"}:
            raise ValueError("Honcho sync supports direction='pull' only")
        if dry_run:
            return {
                "provider": "honcho",
                "direction": "pull",
                "dry_run": True,
                "configured": bool(self.config.honcho_api_key),
                "workspace_id": self.config.honcho_workspace_id,
            }
        if not self.config.honcho_api_key:
            raise RuntimeError("HONCHO_API_KEY is not configured")
        importer = HonchoImporter(
            api_key=self.config.honcho_api_key,
            workspace_id=self.config.honcho_workspace_id,
        )
        result = importer.run(self.brain.memory, channel_id=self.config.brain_config.channel_id)
        payload = result.to_dict()
        self._record_provider_state("honcho", "synced", payload, error="; ".join(payload.get("errors", [])) or None)
        self.capture(
            "Honcho Memory Sync",
            f"Imported {payload.get('imported', 0)} memories from Honcho workspace {self.config.honcho_workspace_id}.",
            domain="enterprise",
            event_type="sync",
            provider="honcho",
            metadata={"result": payload},
            remember=False,
        )
        return payload

    def _sync_convex(
        self,
        *,
        direction: str,
        domain: str,
        dry_run: bool,
        limit: int,
    ) -> Dict[str, Any]:
        if direction not in {"push", "pull"}:
            raise ValueError("Convex sync direction must be 'push' or 'pull'")
        if direction == "push":
            payload = self.export_snapshot(domain=domain, limit=limit)
            if dry_run:
                return {
                    "provider": "convex",
                    "direction": "push",
                    "dry_run": True,
                    "configured": bool(self.config.convex_url),
                    "event_count": len(payload["events"]),
                    "payload": payload,
                }
            response = self._convex_request("push_events", payload)
            self._record_provider_state("convex", "synced", {"direction": "push", "response": response})
            return {"provider": "convex", "direction": "push", "response": response}

        if dry_run:
            return {
                "provider": "convex",
                "direction": "pull",
                "dry_run": True,
                "configured": bool(self.config.convex_url),
            }
        response = self._convex_request("pull_memories", {"domain": domain, "limit": limit})
        items = response.get("events") or response.get("memories") or []
        imported = 0
        for item in items:
            title = item.get("title") or item.get("id") or "Convex Memory"
            content = item.get("content") or item.get("memory") or item.get("text") or ""
            if not content:
                continue
            self.capture(
                title,
                content,
                domain=item.get("domain", domain if domain != "all" else "auto"),
                event_type=item.get("event_type", "sync"),
                provider="convex",
                tags=item.get("tags", []),
                metadata=item.get("metadata", {}),
            )
            imported += 1
        self._record_provider_state("convex", "synced", {"direction": "pull", "imported": imported})
        return {"provider": "convex", "direction": "pull", "imported": imported, "response": response}

    def export_snapshot(self, *, domain: str = "all", limit: int = 100) -> Dict[str, Any]:
        """Export a bounded system-event snapshot for provider sync."""
        resolved_domain = None if domain in {"all", "*"} else self.resolve_domain(domain)
        params: List[Any] = []
        where = ""
        if resolved_domain:
            where = "WHERE domain = ?"
            params.append(resolved_domain)
        with sqlite3.connect(self.system_db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT * FROM system_events {where} ORDER BY created_at DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        events = []
        for row in rows:
            item = dict(row)
            item["tags"] = _safe_json_loads(item.pop("tags_json"), [])
            item["metadata"] = _safe_json_loads(item.pop("metadata_json"), {})
            events.append(item)
        return {
            "schema": "clawd-memory-system/v1",
            "exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "bank": self.config.brain_config.bank,
            "vault": str(Path(self.config.brain_config.vault_path)),
            "domain": resolved_domain or "all",
            "events": events,
        }

    def _convex_request(self, operation: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.config.convex_url:
            raise RuntimeError(f"{ENV_CONVEX_URL} or {ENV_CONVEX_URL_FALLBACK} is not configured")
        url = self.config.convex_url.rstrip("/") + "/" + self.config.convex_path.lstrip("/")
        body = json.dumps({"operation": operation, "payload": payload}, default=str).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": "ClawdMemory/1.0"}
        if self.config.convex_token:
            headers["Authorization"] = f"Bearer {self.config.convex_token}"
        req = Request(url, data=body, headers=headers, method="POST")
        try:
            with urlopen(req, timeout=self.config.network_timeout) as response:
                text = response.read().decode("utf-8", errors="replace")
        except (HTTPError, URLError) as exc:
            raise RuntimeError(f"Convex sync failed: {exc}") from exc
        try:
            parsed = json.loads(text) if text else {}
        except json.JSONDecodeError:
            parsed = {"text": text}
        if not isinstance(parsed, dict):
            return {"data": parsed}
        return parsed

    def _record_provider_state(
        self,
        provider: str,
        status: str,
        metadata: Dict[str, Any],
        *,
        error: Optional[str] = None,
    ) -> None:
        with sqlite3.connect(self.system_db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO provider_state
                (provider, status, last_sync_at, metadata_json, error)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    provider,
                    status,
                    utc_now(),
                    json.dumps(metadata, sort_keys=True, default=str),
                    error,
                ),
            )

    def status(self) -> Dict[str, Any]:
        """Return system-level status and local provider health."""
        with sqlite3.connect(self.system_db_path) as conn:
            conn.row_factory = sqlite3.Row
            events = conn.execute("SELECT domain, COUNT(*) AS c FROM system_events GROUP BY domain").fetchall()
            handoffs = conn.execute("SELECT status, COUNT(*) AS c FROM handoffs GROUP BY status").fetchall()
            proposals = conn.execute("SELECT status, COUNT(*) AS c FROM evolution_proposals GROUP BY status").fetchall()
            provider_rows = conn.execute("SELECT * FROM provider_state ORDER BY provider").fetchall()
        provider_state = []
        for row in provider_rows:
            item = dict(row)
            item["metadata"] = _safe_json_loads(item.pop("metadata_json"), {})
            provider_state.append(item)
        return {
            "system_db": str(self.system_db_path),
            "domains": {row["domain"]: row["c"] for row in events},
            "handoffs": {row["status"]: row["c"] for row in handoffs},
            "evolution": {row["status"]: row["c"] for row in proposals},
            "providers": self.provider_status(),
            "provider_state": provider_state,
            "brain": self.brain.status(),
        }
