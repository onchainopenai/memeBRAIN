import json
from pathlib import Path

from mnemosyne.clawd_brain import BrainConfig
from mnemosyne.clawd_memory_system import ClawdMemorySystem, SystemConfig, classify_domain


def _system(tmp_path, *, session_id="session-a", **kwargs):
    brain_config = BrainConfig(
        bank="clawd",
        session_id=session_id,
        vault_path=tmp_path / "vault",
        channel_id="test-channel",
    )
    config = SystemConfig(brain_config=brain_config, **kwargs)
    return ClawdMemorySystem(config)


def test_classify_domain_routes_trading_development_and_enterprise():
    assert classify_domain("SOL perp liquidity and oracle risk") == "trading"
    assert classify_domain("pytest failed after API refactor") == "development"
    assert classify_domain("customer SLA policy for enterprise tenant") == "enterprise"


def test_system_capture_recall_persists_across_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_DATA_DIR", str(tmp_path / "data"))
    first = _system(tmp_path, session_id="session-a")

    captured = first.capture(
        "SOL Perp Risk",
        "Watch Solana oracle drift and liquidity before any perp trade.",
        domain="auto",
        event_type="risk",
        tags=["jupiter"],
    )

    assert captured["domain"] == "trading"
    assert Path(captured["path"]).exists()

    second = _system(tmp_path, session_id="session-b")
    recalled = second.recall("oracle liquidity", domain="trading", top_k=5)

    assert recalled["events"]
    assert recalled["events"][0]["id"] == captured["id"]
    assert recalled["local"]["memories"]
    assert second.status()["domains"]["trading"] == 1


def test_handoff_can_be_opened_and_accepted(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_DATA_DIR", str(tmp_path / "data"))
    system = _system(tmp_path)

    handoff = system.begin_handoff(
        "Continue Convex sync implementation from the provider adapter.",
        domain="development",
        next_actions=["Run targeted tests", "Document env vars"],
    )

    assert handoff["status"] == "open"
    assert handoff["next_actions"] == ["Run targeted tests", "Document env vars"]
    assert system.latest_handoff(domain="development")["id"] == handoff["id"]

    accepted = system.accept_handoff(domain="development", accepted_by="codex")
    assert accepted["status"] == "accepted"
    assert accepted["accepted_by"] == "codex"
    assert system.latest_handoff(domain="development") is None


def test_auto_evolve_apply_writes_durable_proposal_note(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_DATA_DIR", str(tmp_path / "data"))
    system = _system(tmp_path)

    system.capture(
        "Convex Sync Decision",
        "Use a Convex HTTP action endpoint for provider-agnostic memory sync.",
        domain="development",
        event_type="decision",
        tags=["convex"],
    )
    system.capture(
        "Convex Sync Observation",
        "The Convex bridge should exchange bounded event snapshots.",
        domain="development",
        event_type="observation",
        tags=["convex"],
    )

    result = system.auto_evolve(domain="development", apply=True, min_confidence=0.5)

    assert result["status"] == "applied"
    assert len(result["proposals"]) == 1
    proposal = result["proposals"][0]
    assert proposal["status"] == "applied"
    assert Path(proposal["path"]).exists()
    assert system.status()["evolution"]["applied"] == 1


def test_provider_status_and_dry_run_sync_do_not_expose_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_DATA_DIR", str(tmp_path / "data"))
    system = _system(
        tmp_path,
        convex_url="https://user:pass@example.convex.cloud",
        convex_token="convex-secret",
        honcho_api_key="honcho-secret",
        honcho_workspace_id="workspace-a",
    )
    system.capture(
        "Enterprise Memory Mirror",
        "Mirror customer SLA decisions to Convex for multi-session recall.",
        domain="enterprise",
        event_type="decision",
    )

    status = system.provider_status()
    encoded = json.dumps(status)
    assert status["convex"]["configured"] is True
    assert status["convex"]["token_configured"] is True
    assert status["honcho"]["api_key_configured"] is True
    assert "convex-secret" not in encoded
    assert "honcho-secret" not in encoded
    assert "user:pass" not in encoded

    convex = system.sync_provider("convex", direction="push", dry_run=True, limit=10)
    honcho = system.sync_provider("honcho", direction="pull", dry_run=True)

    assert convex["event_count"] == 1
    assert convex["payload"]["events"][0]["domain"] == "enterprise"
    assert honcho["configured"] is True
    assert honcho["workspace_id"] == "workspace-a"
