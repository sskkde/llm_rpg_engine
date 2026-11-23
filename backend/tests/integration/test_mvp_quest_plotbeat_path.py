"""Rules 3 Quest/PlotBeat consumption through the authoritative turn service.

Proves the MVP plan's R1/A11 gate on the real entrypoint: the shipped schema 4
pack's quest steps and plot beats reach the database through
``execute_turn_service``, survive reload, stay owner-only and inert for the
frozen schema-3 pair, and roll back whole when the turn fails.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.core import turn_service
from llm_rpg.core import content_runtime
from llm_rpg.core.content_publish_service import publish_content_pack_version
from llm_rpg.core.content_runtime import load_content_runtime_context
from llm_rpg.core.playthrough_instance_service import create_content_v1_instance
from llm_rpg.main import app
from llm_rpg.models.content_v2 import CONTENT_NAMESPACE
from llm_rpg.storage.database import Base, get_db
from llm_rpg.storage.models import (
    GameEventModel,
    LocationModel,
    SessionStateModel,
    TurnTransactionModel,
    UserModel,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_QINGYUN_TRIAL = _REPO_ROOT / "content_packs" / "qingyun_trial_mvp"


def _engine_and_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def content_db():
    engine, factory = _engine_and_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _make_user(db, label: str = "quest") -> UserModel:
    username = f"{label}-{uuid.uuid4().hex[:12]}"
    user = UserModel(id=uuid.uuid4().hex, username=username, is_admin=False)
    db.add(user)
    db.flush()
    return user


def _setup_playthrough(db, pack_dir: Path = _QINGYUN_TRIAL):
    user = _make_user(db)
    published = publish_content_pack_version(db, pack_dir=pack_dir)
    created = create_content_v1_instance(db, user_id=user.id, version_id=published.version_id)
    return user, created["session_id"], created["world_id"], published


def _locations(db, world_id: str) -> dict[str, str]:
    return {
        row.code: row.id
        for row in db.query(LocationModel).filter_by(world_id=world_id).all()
    }


def _turn(db, session_id: str, key: str, action: dict):
    return turn_service.execute_turn_service(
        db,
        session_id,
        f"step-{key}",
        idempotency_key=key,
        use_mock=True,
        structured_action=action,
    )


def _quest_events(db, session_id: str, event_type: str = "quest_step_completed"):
    return (
        db.query(GameEventModel)
        .filter_by(session_id=session_id, event_type=event_type)
        .order_by(GameEventModel.turn_no)
        .all()
    )


def _run_state(db, session_id: str):
    db.expire_all()
    return load_content_runtime_context(db, session_id=session_id)


def test_quest_steps_and_plot_beat_marker_persist_through_the_turn_service(content_db):
    db = content_db
    _, session_id, world_id, published = _setup_playthrough(db)
    assert _run_state(db, session_id).binding.engine_rules_version == 3
    locations = _locations(db, world_id)

    _turn(db, session_id, "quest-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})
    runtime = _run_state(db, session_id)
    assert runtime.binding.engine_rules_version == 3
    assert runtime.run_state.quest_progress == {"submit_token_quest": ["reach_plaza"]}
    assert runtime.run_state.plot_beats_fired == {}
    steps = _quest_events(db, session_id)
    assert len(steps) == 1
    assert steps[0].visibility_scope == "player_visible"
    assert steps[0].public_payload_json["quest"] == "submit_token_quest"
    assert steps[0].public_payload_json["step"] == "reach_plaza"

    _turn(db, session_id, "quest-wait-anomaly", {"action_type": "wait", "params": {"duration_minutes": 10}})
    runtime = _run_state(db, session_id)
    assert runtime.run_state.plot_beats_fired == {"anomaly_beat": 12}
    assert runtime.run_state.flags["formation_anomaly"] is True
    fired = _quest_events(db, session_id, "plot_beat_fired")
    assert len(fired) == 1
    assert fired[0].public_payload_json is None  # conditional + time trigger is private
    assert fired[0].private_payload_json["beat"] == "anomaly_beat"

    _turn(db, session_id, "quest-move-peak", {"action_type": "move", "params": {"target_location_id": locations["trial_peak"]}})
    runtime = _run_state(db, session_id)
    assert runtime.run_state.quest_progress == {
        "submit_token_quest": ["reach_plaza", "reach_peak"]
    }
    assert len(_quest_events(db, session_id)) == 2
    completed = _quest_events(db, session_id, "quest_completed")
    assert len(completed) == 1
    assert completed[0].public_payload_json["quest"] == "submit_token_quest"
    # The beat fired exactly once and never re-fired on a later turn.
    assert len(_quest_events(db, session_id, "plot_beat_fired")) == 1


def test_interrupted_arrival_does_not_advance_the_peak_step(content_db):
    db = content_db
    _, session_id, world_id, _ = _setup_playthrough(db)
    locations = _locations(db, world_id)

    _turn(db, session_id, "interrupt-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})
    _turn(db, session_id, "interrupt-wait", {"action_type": "wait", "params": {"duration_minutes": 8}})
    interrupted = _turn(
        db,
        session_id,
        "interrupt-move-peak-1",
        {"action_type": "move", "params": {"target_location_id": locations["trial_peak"]}},
    )
    assert interrupted.time_advance_result["actual_elapsed_minutes"] == 2
    runtime = _run_state(db, session_id)
    assert runtime.run_state.quest_progress == {"submit_token_quest": ["reach_plaza"]}
    assert [event.public_payload_json["step"] for event in _quest_events(db, session_id)] == [
        "reach_plaza"
    ]

    _turn(db, session_id, "interrupt-move-peak-2", {"action_type": "move", "params": {"target_location_id": locations["trial_peak"]}})
    runtime = _run_state(db, session_id)
    assert runtime.run_state.quest_progress == {
        "submit_token_quest": ["reach_plaza", "reach_peak"]
    }


def test_terminal_session_keeps_quest_progress_read_only(content_db):
    """After the first terminal outcome the quest state is complete and frozen."""
    db = content_db
    _, session_id, world_id, _ = _setup_playthrough(db)
    locations = _locations(db, world_id)
    _turn(db, session_id, "terminal-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})
    _turn(db, session_id, "terminal-take", {"action_type": "take", "params": {"target_item_id": "trial_token"}})
    _turn(db, session_id, "terminal-move-peak", {"action_type": "move", "params": {"target_location_id": locations["trial_peak"]}})
    final = _turn(db, session_id, "terminal-use", {"action_type": "use", "params": {"target_item_id": "trial_token"}})
    assert final.content_outcome["status"] == "succeeded"
    progress = _run_state(db, session_id).run_state.quest_progress
    assert progress == {"submit_token_quest": ["reach_plaza", "reach_peak"]}

    with pytest.raises(turn_service.StoryEndedError):
        _turn(db, session_id, "terminal-extra", {"action_type": "wait", "params": {"duration_minutes": 1}})
    db.expire_all()
    assert _run_state(db, session_id).run_state.quest_progress == progress
    assert len(_quest_events(db, session_id)) == 2


def test_duplicate_idempotency_key_does_not_duplicate_quest_progress(content_db):
    db = content_db
    _, session_id, world_id, _ = _setup_playthrough(db)
    locations = _locations(db, world_id)
    action = {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}}

    first = _turn(db, session_id, "quest-dup", action)
    before = (
        db.query(TurnTransactionModel).filter_by(session_id=session_id).count(),
        db.query(GameEventModel).filter_by(session_id=session_id).count(),
    )
    replay = _turn(db, session_id, "quest-dup", action)
    assert replay.is_new_turn is False
    assert replay.transaction_id == first.transaction_id
    assert before == (
        db.query(TurnTransactionModel).filter_by(session_id=session_id).count(),
        db.query(GameEventModel).filter_by(session_id=session_id).count(),
    )
    assert len(_quest_events(db, session_id)) == 1


def test_schema3_published_pair_keeps_quests_and_plot_beats_inert(content_db, tmp_path):
    db = content_db
    pack_dir = tmp_path / "qingyun_trial_schema3"
    pack_dir.mkdir()
    for path in _QINGYUN_TRIAL.glob("*.yaml"):
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        if path.name == "pack.yaml":
            payload["schema_version"] = 3
            payload["version"] = "1.0.1"
        (pack_dir / path.name).write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )

    _, session_id, world_id, published = _setup_playthrough(db, pack_dir=pack_dir)
    assert _run_state(db, session_id).binding.engine_rules_version == 2
    locations = _locations(db, world_id)

    _turn(db, session_id, "schema3-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})
    _turn(db, session_id, "schema3-wait-anomaly", {"action_type": "wait", "params": {"duration_minutes": 10}})

    runtime = _run_state(db, session_id)
    assert runtime.run_state.quest_progress == {}
    assert runtime.run_state.plot_beats_fired == {}
    assert _quest_events(db, session_id) == []
    assert _quest_events(db, session_id, "quest_completed") == []
    assert _quest_events(db, session_id, "plot_beat_fired") == []
    state = db.query(SessionStateModel).filter_by(session_id=session_id).one()
    assert "quest_progress" not in state.global_flags_json[CONTENT_NAMESPACE]
    assert "plot_beats_fired" not in state.global_flags_json[CONTENT_NAMESPACE]


def test_injected_failure_rolls_back_quest_state_events_and_claim(content_db, monkeypatch):
    db = content_db
    _, session_id, world_id, _ = _setup_playthrough(db)
    locations = _locations(db, world_id)

    _turn(db, session_id, "rollback-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})
    committed_claims_before = (
        db.query(TurnTransactionModel)
        .filter_by(session_id=session_id, status="committed")
        .count()
    )
    before = (
        db.query(GameEventModel).filter_by(session_id=session_id).count(),
        _run_state(db, session_id).run_state.quest_progress,
    )

    real_apply = content_runtime.apply_content_advance

    def fail_after_apply(*args, **kwargs):
        real_apply(*args, **kwargs)
        raise RuntimeError("injected failure after content apply")

    monkeypatch.setattr(turn_service, "apply_content_advance", fail_after_apply)
    with pytest.raises(Exception):
        _turn(db, session_id, "rollback-move-peak", {"action_type": "move", "params": {"target_location_id": locations["trial_peak"]}})
    monkeypatch.undo()
    db.rollback()

    after = (
        db.query(GameEventModel).filter_by(session_id=session_id).count(),
        _run_state(db, session_id).run_state.quest_progress,
    )
    assert after == before
    # The claim row is durable audit, but the failed attempt never commits.
    assert (
        db.query(TurnTransactionModel)
        .filter_by(session_id=session_id, status="committed")
        .count()
    ) == committed_claims_before
    assert _quest_events(db, session_id, "quest_completed") == []
    assert _run_state(db, session_id).state.player_location_code == "outer_plaza"


def test_rest_turn_entry_consumes_quest_step_and_plot_beat(content_db, api_client_for):
    """REST POST /game/.../turn must persist the versioned quest facts."""
    db = content_db
    user, session_id, world_id, _ = _setup_playthrough(db)
    locations = _locations(db, world_id)
    headers = _auth_headers(db, user)

    move = api_client_for.post(
        f"/game/sessions/{session_id}/turn",
        headers=headers,
        json={
            "action": "前往外门广场",
            "idempotency_key": "rest-quest-move",
            "structured_action": {
                "action_type": "move",
                "params": {"target_location_id": locations["outer_plaza"]},
            },
        },
    )
    assert move.status_code == 200, move.text
    db.expire_all()
    assert [event.public_payload_json["step"] for event in _quest_events(db, session_id)] == [
        "reach_plaza"
    ]

    wait = api_client_for.post(
        f"/game/sessions/{session_id}/turn",
        headers=headers,
        json={
            "action": "原地等待",
            "idempotency_key": "rest-quest-wait",
            "structured_action": {"action_type": "wait", "params": {"duration_minutes": 10}},
        },
    )
    assert wait.status_code == 200, wait.text
    db.expire_all()
    assert len(_quest_events(db, session_id, "plot_beat_fired")) == 1
    assert _run_state(db, session_id).run_state.plot_beats_fired == {"anomaly_beat": 12}


def test_sse_turn_entry_consumes_quest_step(content_db, api_client_for):
    """SSE POST /streaming/.../turn must persist the same quest facts."""
    db = content_db
    user, session_id, world_id, _ = _setup_playthrough(db)
    locations = _locations(db, world_id)

    response = api_client_for.post(
        f"/streaming/sessions/{session_id}/turn",
        headers=_auth_headers(db, user),
        json={
            "action": "前往外门广场",
            "idempotency_key": "sse-quest-move",
            "structured_action": {
                "action_type": "move",
                "params": {"target_location_id": locations["outer_plaza"]},
            },
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "turn_completed" in response.text
    db.expire_all()
    assert [event.public_payload_json["step"] for event in _quest_events(db, session_id)] == [
        "reach_plaza"
    ]
    assert _run_state(db, session_id).run_state.quest_progress == {
        "submit_token_quest": ["reach_plaza"]
    }


def test_schema3_affordances_report_no_versioned_quests(content_db, api_client_for, tmp_path):
    """A schema-3 binding keeps the affordance payload free of quests."""
    db = content_db
    pack_dir = tmp_path / "qingyun_trial_schema3_affordance"
    pack_dir.mkdir()
    for path in _QINGYUN_TRIAL.glob("*.yaml"):
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        if path.name == "pack.yaml":
            payload["schema_version"] = 3
            payload["version"] = "1.0.2"
        (pack_dir / path.name).write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    user, session_id, _, _ = _setup_playthrough(db, pack_dir=pack_dir)
    response = api_client_for.get(
        f"/sessions/{session_id}/action-affordances", headers=_auth_headers(db, user)
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["engine_rules_version"] == 2
    assert payload["quests"] == []


def _auth_headers(db, user: UserModel) -> dict[str, str]:
    from llm_rpg.api.auth import create_access_token

    token = create_access_token({"sub": user.id, "username": user.username})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def api_client_for(content_db, monkeypatch):
    """HTTP client whose requests share the test engine, not a new in-memory DB."""
    from llm_rpg.api import streaming

    factory = sessionmaker(bind=content_db.get_bind(), expire_on_commit=False)
    # The SSE worker opens its own sessions; point it at the same test engine.
    monkeypatch.setattr(streaming, "SessionLocal", factory)

    def override_get_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as api_client:
            yield api_client
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_override


def test_action_affordances_projects_owner_only_quest_progress(content_db, api_client_for):
    db = content_db
    user, session_id, world_id, _ = _setup_playthrough(db)
    locations = _locations(db, world_id)

    _turn(db, session_id, "affordance-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})

    response = api_client_for.get(f"/sessions/{session_id}/action-affordances", headers=_auth_headers(db, user))
    assert response.status_code == 200
    payload = response.json()
    assert payload["engine_rules_version"] == 3
    assert payload["quests"] == [
        {
            "id": "submit_token_quest",
            "name": "送达试炼令牌",
            "steps": [
                {"id": "reach_plaza", "name": None, "completed": True},
                {"id": "reach_peak", "name": None, "completed": False},
            ],
            "completed": False,
        }
    ]
    assert "plot_beats_fired" not in payload
    assert "flags" not in payload

    stranger = _make_user(db, "quest-stranger")
    db.commit()
    denied = api_client_for.get(
        f"/sessions/{session_id}/action-affordances", headers=_auth_headers(db, stranger)
    )
    assert denied.status_code == 403


def test_offered_names_resolve_for_take_inspect_and_talk(content_db):
    """Rules 3 canonicalises the names the model was offered back to their ids.

    This is the R5 offline reproduction: the same turn path with the shipped
    pack, but the structured actions carry the human-readable names a model
    copied instead of the ids. The engine must still take the token, reveal the
    archive evidence and grant protection through the normal rules.
    """
    db = content_db
    _, session_id, world_id, _ = _setup_playthrough(db)
    locations = _locations(db, world_id)

    _turn(db, session_id, "names-move-plaza", {"action_type": "move", "params": {"target_location_id": locations["outer_plaza"]}})
    _turn(db, session_id, "names-take", {"action_type": "take", "params": {"target_item_id": "试炼令牌"}})
    runtime = _run_state(db, session_id)
    token = runtime.state.item_instances["trial_token"]
    assert (token.owner_type, token.owner_ref) == ("player", "player")

    _turn(db, session_id, "names-move-archive", {"action_type": "move", "params": {"target_location_id": locations["scriptorium"]}})
    _turn(db, session_id, "names-inspect", {"action_type": "inspect", "params": {"interaction_id": "阵法档案"}})
    runtime = _run_state(db, session_id)
    assert "formation_flaw_evidence" in runtime.state.subject_knowledge.get("player", set())

    _turn(
        db,
        session_id,
        "names-talk",
        {
            "action_type": "talk",
            "params": {
                "target_npc_id": "静璃师姐",
                "evidence_lore_id": "阵法隐患的证据",
            },
        },
    )
    runtime = _run_state(db, session_id)
    assert runtime.state.flags.get("protection_granted") is True
