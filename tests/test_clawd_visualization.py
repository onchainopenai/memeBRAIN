import sqlite3
from pathlib import Path

from mnemosyne.clawd_brain import BrainConfig
from mnemosyne.clawd_memory_system import ClawdMemorySystem, SystemConfig
from mnemosyne.clawd_visualization import OPENCLAW_ROOT, OpenClawdGraphOptions, build_openclawd_graph


def _system(tmp_path: Path) -> ClawdMemorySystem:
    brain_config = BrainConfig(
        bank="clawd",
        session_id="visual-test",
        vault_path=tmp_path / "vault",
        channel_id="test-channel",
    )
    return ClawdMemorySystem(SystemConfig(brain_config=brain_config))


def _create_openmemory_db(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, user_id TEXT)")
        conn.execute(
            """
            CREATE TABLE apps (
                id TEXT PRIMARY KEY,
                name TEXT,
                description TEXT,
                is_active INTEGER,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE memories (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                app_id TEXT,
                content TEXT,
                state TEXT,
                metadata TEXT,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        conn.execute("INSERT INTO users (id, user_id) VALUES ('user-a', 'alice')")
        conn.execute(
            """
            INSERT INTO apps (id, name, description, is_active, created_at, updated_at)
            VALUES ('app-a', 'openclawd', 'OpenClawd test app', 1, '2026-07-06T00:00:00Z', '2026-07-06T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO memories (id, user_id, app_id, content, state, metadata, created_at, updated_at)
            VALUES (
                'mem-a',
                'user-a',
                'app-a',
                'OpenClawd should visualize OpenMemory rows.',
                'active',
                '{"source": "test"}',
                '2026-07-06T00:00:00Z',
                '2026-07-06T00:00:00Z'
            )
            """
        )


def test_openclawd_graph_includes_clawd_system_openmemory_and_openclaw(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_DATA_DIR", str(tmp_path / "data"))
    system = _system(tmp_path)
    captured = system.capture(
        "OpenClawd Graph Decision",
        "Use the local Clawd brain to power a realtime memory visualization.",
        domain="development",
        event_type="decision",
        tags=["openclawd", "visualization"],
    )
    system.begin_handoff(
        "Continue the OpenClawd graph integration.",
        domain="development",
        next_actions=["Run tests"],
    )

    openmemory_db = tmp_path / "openmemory.db"
    _create_openmemory_db(openmemory_db)

    snapshot = build_openclawd_graph(
        system,
        options=OpenClawdGraphOptions(
            openmemory_database_url=f"sqlite:///{openmemory_db}",
            openmemory_base_dir=tmp_path,
            openclaw_root=OPENCLAW_ROOT,
        ),
    )

    node_ids = {node["id"] for node in snapshot["nodes"]}
    edge_types = {edge["type"] for edge in snapshot["edges"]}

    assert snapshot["schema"] == "openclawd-memory-graph/v1"
    assert "brain:clawd" in node_ids
    assert "system:clawd-memory" in node_ids
    assert f"event:{captured['id']}" in node_ids
    assert "openmemory:api" in node_ids
    assert "openmemory:app:app-a" in node_ids
    assert "openmemory:memory:mem-a" in node_ids
    assert "openclaw:openclaw-mem0" in node_ids
    assert {"orchestrates", "bridges", "powers", "replaces"} <= edge_types
    assert snapshot["stats"]["by_type"]["openmemory_memory"] == 1
