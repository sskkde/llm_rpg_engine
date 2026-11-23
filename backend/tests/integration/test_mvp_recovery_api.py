"""MVP player catalog and read-only receipt recovery API contracts."""

from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.main import app
from llm_rpg.storage.database import Base, get_db
from llm_rpg.storage.models import (
    EventLogModel,
    SessionModel,
    SessionStateModel,
    StoryPackageVersionModel,
    TurnTransactionModel,
    UserModel,
    WorldModel,
)


@pytest.fixture
def committed_api():
    """A request client backed by independently committed test rows.

    The shared ``db_session`` fixture wraps a connection in an outer rollback
    transaction. FastAPI requests use separate sessions, so mixing those two
    lifetimes on SQLite's StaticPool can close/rollback setup rows. This fixture
    keeps this API recovery test's committed setup isolated without changing the
    repository-wide client fixture.
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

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
            setup_session = factory()
            try:
                yield api_client, setup_session
            finally:
                setup_session.close()
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_override
        engine.dispose()


def _make_player(db_session, label: str = "player"):
    username = f"{label}-{uuid4().hex[:10]}"
    user = UserModel(
        id=uuid4().hex,
        username=username,
        email=f"{username}@example.test",
        password_hash=None,
        is_admin=False,
    )
    db_session.add(user)
    db_session.flush()
    from llm_rpg.api.auth import create_access_token

    token = create_access_token({"sub": user.id, "username": user.username})
    return user.id, {"Authorization": f"Bearer {token}"}


def _make_session(db_session, user_id: str, *, session_id: str | None = None):
    session_id = session_id or f"mvp-session-{uuid4().hex[:10]}"
    world = WorldModel(
        id=f"world-{session_id}",
        code=f"world-{session_id}",
        name="测试世界",
        status="active",
    )
    session = SessionModel(
        id=session_id,
        user_id=user_id,
        world_id=world.id,
        status="active",
    )
    db_session.add_all([world, session])
    db_session.flush()
    return session


def _make_claim(db_session, session_id: str, *, key: str, turn_no: int, status: str):
    claim = TurnTransactionModel(
        id=f"txn-{session_id}-{key}",
        session_id=session_id,
        turn_no=turn_no,
        idempotency_key=key,
        status=status,
        started_at=datetime(2026, 1, 1),
    )
    db_session.add(claim)
    db_session.flush()
    return claim


@pytest.fixture
def owner_session(db_session):
    owner_id, owner_headers = _make_player(db_session, "owner")
    session = _make_session(db_session, owner_id)
    return owner_id, owner_headers, session


def test_latest_turn_status_returns_pending_without_executing(committed_api, monkeypatch):
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "pending-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="pending-key", turn_no=1, status="pending")
    db_session.commit()

    from llm_rpg.api import game as game_api

    def unexpected_turn_execution(*args, **kwargs):
        raise AssertionError("read-only status GET must not execute a turn")

    monkeypatch.setattr(game_api, "execute_turn_service", unexpected_turn_execution)
    response = client.get(
        f"/game/sessions/{session.id}/latest-turn-status",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    assert response.json()["idempotency_key"] == "pending-key"
    assert response.json()["result"] is None
    assert db_session.query(TurnTransactionModel).filter_by(id=claim.id).one().status == "pending"


def test_latest_turn_status_is_owner_only(client, db_session, owner_session):
    _, _, session = owner_session
    _, other_headers = _make_player(db_session, "other")

    response = client.get(
        f"/game/sessions/{session.id}/latest-turn-status",
        headers=other_headers,
    )

    assert response.status_code == 403


def test_committed_missing_result_remains_committed_and_unacknowledged(committed_api):
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "missing-owner")
    session = _make_session(db_session, owner_id)
    _make_claim(db_session, session.id, key="missing-result", turn_no=1, status="committed")
    db_session.commit()

    by_key = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "missing-result"},
        headers=headers,
    )
    latest = client.get(
        f"/game/sessions/{session.id}/latest-turn-status",
        params={"acknowledged_key": "missing-result"},
        headers=headers,
    )

    assert by_key.status_code == latest.status_code == 200
    assert by_key.json()["status"] == "committed"
    assert by_key.json()["result"] is None
    assert latest.json()["status"] == "committed"
    assert latest.json()["idempotency_key"] == "missing-result"
    assert latest.json()["result"] is None


def test_unknown_key_is_not_reported_as_aborted(client, owner_session):
    _, headers, session = owner_session

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "never-seen"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "unknown"
    assert response.json()["result"] is None


def test_committed_receipt_preserves_public_resolution_time_and_outcome(committed_api):
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "receipt-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="complete-result", turn_no=1, status="committed")
    resolution = {"status": "accepted", "action_type": "wait"}
    time_result = {"elapsed_minutes": 3, "end_tick": 3}
    outcome = {"status": "succeeded", "reason": "goal_complete", "tick": 3}
    snapshot = {
        "turn_no": 1,
        "narration": "回执叙述",
        "recommended_actions": ["继续"],
        "world_time": {"day": 1, "minute": 3},
        "player_state": {"location_id": "gate"},
        "events_committed": 1,
        "actions_committed": 1,
        "validation_passed": True,
        "transaction_id": claim.id,
        "time_advance_result": time_result,
        "action_resolution": resolution,
        "content_outcome": outcome,
    }
    db_session.add(
        EventLogModel(
            session_id=session.id,
            turn_no=1,
            event_type="player_turn",
            narrative_text="回执叙述",
            result_json={"turn_result_v1": snapshot},
        )
    )
    db_session.commit()

    response = client.get(
        f"/game/sessions/{session.id}/latest-turn-status",
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "committed"
    assert body["transaction_id"] == claim.id
    assert body["result"]["action_resolution"] == resolution
    assert body["result"]["time_advance_result"] == time_result
    assert body["result"]["content_outcome"] == outcome

    acknowledged = client.get(
        f"/game/sessions/{session.id}/latest-turn-status",
        params={"acknowledged_key": "complete-result"},
        headers=headers,
    )
    assert acknowledged.status_code == 200
    assert acknowledged.json()["status"] == "none"
    assert acknowledged.json()["result"] is None


def test_latest_receipt_does_not_fill_outcome_from_current_session_state(
    client, db_session, owner_session,
):
    _, headers, session = owner_session
    _make_claim(db_session, session.id, key="frozen-outcome", turn_no=1, status="committed")
    db_session.add(
        EventLogModel(
            session_id=session.id,
            turn_no=1,
            event_type="player_turn",
            narrative_text="保存时没有终局字段",
            result_json={
                "turn_result_v1": {
                    "turn_no": 1,
                    "narration": "保存时没有终局字段",
                    "world_time": {},
                    "player_state": {},
                    "events_committed": 1,
                    "actions_committed": 1,
                    "validation_passed": True,
                }
            },
        )
    )
    db_session.add(
        SessionStateModel(
            session_id=session.id,
            global_flags_json={
                "__content_simulation": {
                    "schema_version": 2,
                    "outcome": {"status": "succeeded", "reason": "later_state", "tick": 9},
                }
            },
        )
    )
    db_session.flush()

    response = client.get(
        f"/game/sessions/{session.id}/latest-turn-status",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "committed"
    assert response.json()["result"]["content_outcome"] is None


def test_partial_committed_snapshot_is_not_exposed_as_complete(
    client, db_session, owner_session,
):
    _, headers, session = owner_session
    _make_claim(db_session, session.id, key="partial-result", turn_no=1, status="committed")
    db_session.add(
        EventLogModel(
            session_id=session.id,
            turn_no=1,
            event_type="player_turn",
            narrative_text="部分回执",
            result_json={
                "turn_result_v1": {
                    "turn_no": 1,
                    "narration": "部分回执",
                    "world_time": {},
                }
            },
        )
    )
    db_session.flush()

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "partial-result"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "committed"
    assert response.json()["result"] is None


def _published_content_version(db_session, *, package_id: str, version_id: str):
    world_id = f"world-{version_id}"
    ruleset = {
        "content_profile": {
            "id": "content_v1",
            "runtime_hash": f"hash-{version_id}",
            "schema_version": 2,
            "engine_rules_version": 2,
        }
    }
    version = StoryPackageVersionModel(
        id=version_id,
        story_package_id=package_id,
        version="1.0.0",
        status="published",
        world_id=None,
        manifest_json={"lore": [{"secret": "DO_NOT_EXPOSE"}]},
        runtime_bundle_json={"lore": [{"secret": "DO_NOT_EXPOSE"}]},
        runtime_hash=f"hash-{version_id}",
        runtime_schema_version=2,
        engine_rules_version=2,
        published_at=datetime(2026, 1, 1),
    )
    db_session.add(version)
    db_session.flush()

    world = WorldModel(
        id=world_id,
        code=world_id,
        name="隐藏世界名不进目录",
        status="active",
        story_package_version_id=version.id,
        ruleset_json=ruleset,
    )
    db_session.add(world)
    db_session.flush()
    version.world_id = world.id
    db_session.flush()
    return version, world


def test_player_catalog_is_public_metadata_allowlist(client, db_session, owner_session):
    _, headers, _ = owner_session
    package_id = f"qingyun-trial-{uuid4().hex[:10]}"
    version_id = f"public-version-{uuid4().hex[:10]}"
    _published_content_version(
        db_session,
        package_id=package_id,
        version_id=version_id,
    )
    db_session.flush()

    response = client.get("/sessions/content-catalog", headers=headers)

    assert response.status_code == 200
    body = response.json()
    package = next(item for item in body["packages"] if item["story_package_id"] == package_id)
    assert package["versions"] == [
        {
            "version_id": version_id,
            "version": "1.0.0",
            "published_at": "2026-01-01T00:00:00",
        }
    ]
    assert "DO_NOT_EXPOSE" not in response.text
    assert "manifest_json" not in response.text
    assert "runtime_bundle_json" not in response.text


def test_ordinary_player_can_instantiate_selected_content_v1_version(
    client, db_session, owner_session, monkeypatch,
):
    user_id, headers, _ = owner_session
    package_id = f"qingyun-trial-{uuid4().hex[:10]}"
    version, _ = _published_content_version(
        db_session,
        package_id=package_id,
        version_id=f"selected-version-{uuid4().hex[:10]}",
    )
    db_session.flush()
    monkeypatch.setenv("STORY_PACKAGE_INSTANCE_ENABLED", "true")

    from llm_rpg.core import playthrough_instance_service

    captured = {}

    def fake_create_content_instance(db, *, user_id, version_id, story_package_id, config_json=None):
        captured.update(
            user_id=user_id,
            version_id=version_id,
            story_package_id=story_package_id,
        )
        return {"instance_id": "instance-new", "session_id": "session-new"}

    monkeypatch.setattr(
        playthrough_instance_service,
        "create_content_v1_instance",
        fake_create_content_instance,
    )
    response = client.post(
        "/sessions/instantiate",
        json={
            "story_package_id": package_id,
            "version_id": version.id,
            "runtime_mode": "content_v1",
        },
        headers=headers,
    )

    assert response.status_code == 201
    assert response.json() == {
        "playthrough_instance_id": "instance-new",
        "session_id": "session-new",
        "version_id": version.id,
    }
    assert captured == {
        "user_id": user_id,
        "version_id": version.id,
        "story_package_id": package_id,
    }


def test_content_v1_instantiation_flag_remains_closed_by_default(
    client, db_session, owner_session, monkeypatch,
):
    _, headers, _ = owner_session
    package_id = f"qingyun-trial-{uuid4().hex[:10]}"
    version, _ = _published_content_version(
        db_session,
        package_id=package_id,
        version_id=f"flagged-version-{uuid4().hex[:10]}",
    )
    db_session.flush()
    monkeypatch.delenv("STORY_PACKAGE_INSTANCE_ENABLED", raising=False)

    response = client.post(
        "/sessions/instantiate",
        json={
            "story_package_id": package_id,
            "version_id": version.id,
            "runtime_mode": "content_v1",
        },
        headers=headers,
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Story package instantiation is not enabled"


def _committed_turn_event(
    db_session,
    session,
    *,
    claim,
    generation: int,
    dispatch_model,
    transaction_id=None,
    presentation_status="finalized",
):
    event = EventLogModel(
        id=f"event-{session.id}-{claim.id}",
        session_id=session.id,
        turn_no=claim.turn_no,
        event_type="player_turn",
        input_text="我观察四周",
        result_json={
            "turn_result_v1": {
                "version": 1,
                "turn_no": claim.turn_no,
                "narration": "古老的山门广场铺满了青石板。",
                "transaction_id": transaction_id or claim.id,
                "generation": generation,
                "presentation_status": presentation_status,
                "presentation_version": 1 if presentation_status == "finalized" else 0,
                "dispatch_model": dispatch_model,
            }
        },
    )
    db_session.add(event)
    db_session.flush()
    return event


def test_turn_status_reports_the_dispatch_model_of_the_committed_generation(committed_api):
    """The paid-acceptance entry certifies identity from this generation-bound field."""
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "model-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="model-key", turn_no=1, status="committed")
    claim.fencing_generation = 2
    _committed_turn_event(db_session, session, claim=claim, generation=2, dispatch_model="gpt-4o-2024-08-06")
    db_session.commit()

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "model-key"},
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "committed"
    assert body["model"] == "gpt-4o-2024-08-06"


def test_turn_status_ignores_a_previous_generations_dispatch_model(committed_api):
    """A reclaimed attempt must not inherit the superseded generation's evidence."""
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "stale-model-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="stale-key", turn_no=1, status="committed")
    claim.fencing_generation = 2
    _committed_turn_event(db_session, session, claim=claim, generation=1, dispatch_model="old-model")
    db_session.commit()

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "stale-key"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["model"] is None


def test_turn_status_ignores_a_snapshot_from_another_transaction(committed_api):
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "foreign-txn-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="foreign-key", turn_no=1, status="committed")
    claim.fencing_generation = 1
    _committed_turn_event(
        db_session, session, claim=claim, generation=1, dispatch_model="other-model",
        transaction_id="some-other-transaction",
    )
    db_session.commit()

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "foreign-key"},
        headers=headers,
    )

    assert response.json()["model"] is None


def test_turn_status_has_no_model_for_a_fallback_only_turn(committed_api):
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "fallback-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="fallback-key", turn_no=1, status="committed")
    claim.fencing_generation = 1
    _committed_turn_event(db_session, session, claim=claim, generation=1, dispatch_model=None)
    db_session.commit()

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "fallback-key"},
        headers=headers,
    )

    assert response.json()["model"] is None


def test_turn_status_has_no_model_before_a_dispatch_is_recorded(committed_api):
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "pending-model-owner")
    session = _make_session(db_session, owner_id)
    _make_claim(db_session, session.id, key="pending-model", turn_no=1, status="pending")
    db_session.commit()

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "pending-model"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["model"] is None


def test_presentation_finalization_records_the_dispatch_model(committed_api):
    """The model is written by the generation-checked CAS, not read back from logs."""
    from llm_rpg.core.turn_claim import ClaimToken
    from llm_rpg.core.turn_service import _finalize_turn_presentation

    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "finalize-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="finalize-key", turn_no=1, status="committed")
    claim.fencing_generation = 3
    event = _committed_turn_event(
        db_session, session, claim=claim, generation=3, dispatch_model=None,
        presentation_status="template",
    )
    db_session.commit()

    token = ClaimToken(
        transaction_id=claim.id,
        generation=3,
        session_id=session.id,
        idempotency_key="finalize-key",
        request_fingerprint="fp",
        turn_no=1,
    )
    assert _finalize_turn_presentation(
        db_session, event.id, token, "最终叙述", ["继续"], dispatch_model="gpt-4o-2024-08-06"
    ) is True
    db_session.expire_all()
    stored = db_session.query(EventLogModel).filter_by(id=event.id).one().result_json
    assert stored["turn_result_v1"]["dispatch_model"] == "gpt-4o-2024-08-06"

    # A superseded generation cannot write identity evidence.
    stale = ClaimToken(
        transaction_id=claim.id,
        generation=2,
        session_id=session.id,
        idempotency_key="finalize-key",
        request_fingerprint="fp",
        turn_no=1,
    )
    assert _finalize_turn_presentation(
        db_session, event.id, stale, "旧叙述", ["继续"], dispatch_model="old-model"
    ) is False


def test_turn_status_rejects_a_legacy_claim_without_a_generation(committed_api):
    """Both sides null must not count as matching provenance."""
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "legacy-null-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="legacy-null", turn_no=1, status="committed")
    claim.fencing_generation = None
    _committed_turn_event(db_session, session, claim=claim, generation=None, dispatch_model="legacy-model")
    db_session.commit()

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "legacy-null"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["model"] is None


def test_turn_status_requires_a_finalized_presentation(committed_api):
    client, db_session = committed_api
    owner_id, headers = _make_player(db_session, "unfinalized-owner")
    session = _make_session(db_session, owner_id)
    claim = _make_claim(db_session, session.id, key="unfinalized", turn_no=1, status="committed")
    claim.fencing_generation = 1
    _committed_turn_event(
        db_session, session, claim=claim, generation=1, dispatch_model="draft-model",
        presentation_status="template",
    )
    db_session.commit()

    response = client.get(
        f"/game/sessions/{session.id}/turn-status",
        params={"idempotency_key": "unfinalized"},
        headers=headers,
    )

    assert response.json()["model"] is None
