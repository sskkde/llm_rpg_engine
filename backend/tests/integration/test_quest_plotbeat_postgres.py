"""PostgreSQL-only gates for the rules-3 Quest/PlotBeat consumption closure.

SQLite proves the logic; this module proves the shipped schema-4 pack's quest
steps and plot-beat markers really land in PostgreSQL through the one
authoritative turn unit of work, that a necessary-write failure rolls the quest
state, engine facts and claim back together, and that a schema-3 binding keeps
the same content inert. It fails (never silently degrades) when PostgreSQL is
required but unavailable.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from llm_rpg.core import content_runtime
from llm_rpg.core import turn_service
from llm_rpg.core.content_publish_service import publish_content_pack_version
from llm_rpg.core.content_runtime import load_content_runtime_context
from llm_rpg.core.playthrough_instance_service import create_content_v1_instance
from llm_rpg.storage.database import Base
from llm_rpg.storage.models import (
    GameEventModel,
    LocationModel,
    SessionStateModel,
    TurnTransactionModel,
    UserModel,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_QINGYUN_TRIAL = _REPO_ROOT / "content_packs" / "qingyun_trial_mvp"


def _require_pg_url() -> str:
    required = os.getenv("PHASE1_REQUIRE_POSTGRES") == "1"
    raw_url = os.getenv("PHASE1_TEST_DATABASE_URL")
    if required and not raw_url:
        pytest.fail("PHASE1_REQUIRE_POSTGRES=1 requires PHASE1_TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("rules-3 PostgreSQL gates require PHASE1_TEST_DATABASE_URL")
    base_url = make_url(raw_url)
    if base_url.get_backend_name() != "postgresql":
        pytest.fail("PHASE1_TEST_DATABASE_URL must use PostgreSQL")
    assert base_url.drivername == "postgresql+psycopg2", "acceptance URL must explicitly use psycopg2"
    return raw_url


@pytest.fixture
def pg_engine():
    """An isolated PostgreSQL schema: no shared tables, dropped afterwards."""
    base_url = make_url(_require_pg_url())
    schema = "quest_rules3_" + uuid.uuid4().hex
    admin_engine = create_engine(base_url)
    with admin_engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    isolated_url = base_url.update_query_dict({"options": f"-csearch_path={schema},public"})
    engine = create_engine(isolated_url, pool_size=4, max_overflow=2)
    try:
        assert engine.dialect.name == "postgresql"
        Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def _publish_and_instance(factory, *, pack_dir: Path = _QINGYUN_TRIAL):
    db = factory()
    try:
        suffix = uuid.uuid4().hex
        user = UserModel(
            id=f"quest-user-{suffix}",
            username=f"quest-user-{suffix}",
            email=f"{suffix}@test.invalid",
            password_hash="x",
            is_admin=False,
        )
        db.add(user)
        db.commit()
        published = publish_content_pack_version(db, pack_dir=pack_dir)
        created = create_content_v1_instance(db, user_id=user.id, version_id=published.version_id)
        locations = {
            row.code: row.id
            for row in db.query(LocationModel).filter_by(world_id=created["world_id"]).all()
        }
        return created["session_id"], created["world_id"], locations
    finally:
        db.close()


def _run(factory, session_id: str, key: str, action: dict):
    db = factory()
    try:
        return turn_service.execute_turn_service(
            db,
            session_id,
            f"step-{key}",
            idempotency_key=key,
            use_mock=True,
            structured_action=action,
        )
    finally:
        db.close()


def _state(factory, session_id: str):
    db = factory()
    try:
        db.expire_all()
        runtime = load_content_runtime_context(db, session_id=session_id)
        events = (
            db.query(GameEventModel)
            .filter_by(session_id=session_id)
            .order_by(GameEventModel.turn_no)
            .all()
        )
        return runtime, events
    finally:
        db.close()


def test_rules3_quest_and_plot_beat_commit_in_postgres_and_rollback_whole(pg_engine, monkeypatch):
    factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    session_id, _, locations = _publish_and_instance(factory)

    runtime, events = _state(factory, session_id)
    assert runtime.binding.engine_rules_version == 3
    assert runtime.run_state.quest_progress == {}

    _run(factory, session_id, "pg-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})
    runtime, events = _state(factory, session_id)
    assert runtime.run_state.quest_progress == {"submit_token_quest": ["reach_plaza"]}
    quest_rows = [event for event in events if event.event_type == "quest_step_completed"]
    assert len(quest_rows) == 1
    assert quest_rows[0].public_payload_json["step"] == "reach_plaza"

    _run(factory, session_id, "pg-wait-anomaly", {"action_type": "wait", "params": {"duration_minutes": 10}})
    runtime, events = _state(factory, session_id)
    assert runtime.run_state.plot_beats_fired == {"anomaly_beat": 12}
    fired_rows = [event for event in events if event.event_type == "plot_beat_fired"]
    assert len(fired_rows) == 1
    assert fired_rows[0].private_payload_json["beat"] == "anomaly_beat"
    assert fired_rows[0].public_payload_json is None

    before = (
        len(events),
        runtime.run_state.quest_progress,
        db_committed_claims(factory, session_id),
    )

    real_apply = content_runtime.apply_content_advance

    def fail_after_apply(*args, **kwargs):
        real_apply(*args, **kwargs)
        raise RuntimeError("injected failure after content apply")

    monkeypatch.setattr(turn_service, "apply_content_advance", fail_after_apply)
    with pytest.raises(Exception):
        _run(factory, session_id, "pg-move-peak", {"action_type": "move", "params": {"target_location_id": locations["trial_peak"]}})
    monkeypatch.undo()

    runtime, events = _state(factory, session_id)
    assert (
        len(events),
        runtime.run_state.quest_progress,
        db_committed_claims(factory, session_id),
    ) == before
    assert runtime.state.player_location_code == "outer_plaza"
    db = factory()
    try:
        state = db.query(SessionStateModel).filter_by(session_id=session_id).one()
        assert "quest_progress" in state.global_flags_json["__content_simulation"]
    finally:
        db.close()


def db_committed_claims(factory, session_id: str) -> int:
    db = factory()
    try:
        return (
            db.query(TurnTransactionModel)
            .filter_by(session_id=session_id, status="committed")
            .count()
        )
    finally:
        db.close()


def test_schema3_binding_stays_inert_in_postgres(pg_engine, tmp_path):
    pack_dir = tmp_path / "qingyun_trial_schema3_pg"
    pack_dir.mkdir()
    for path in _QINGYUN_TRIAL.glob("*.yaml"):
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        if path.name == "pack.yaml":
            payload["schema_version"] = 3
            payload["version"] = "1.0.3"
        (pack_dir / path.name).write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )

    factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    session_id, _, locations = _publish_and_instance(factory, pack_dir=pack_dir)
    _run(factory, session_id, "pg3-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})
    _run(factory, session_id, "pg3-wait", {"action_type": "wait", "params": {"duration_minutes": 10}})

    runtime, events = _state(factory, session_id)
    assert runtime.binding.engine_rules_version == 2
    assert runtime.run_state.quest_progress == {}
    assert runtime.run_state.plot_beats_fired == {}
    assert [event.event_type for event in events if event.event_type.startswith("quest_")] == []
    assert [event.event_type for event in events if event.event_type == "plot_beat_fired"] == []

    db = factory()
    try:
        state = db.query(SessionStateModel).filter_by(session_id=session_id).one()
        body = state.global_flags_json["__content_simulation"]
        assert "quest_progress" not in body
        assert "plot_beats_fired" not in body
    finally:
        db.close()
