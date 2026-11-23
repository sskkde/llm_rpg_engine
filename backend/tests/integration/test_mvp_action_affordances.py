"""Owner-only read projection for versioned structured player-action controls."""

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from passlib.context import CryptContext
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.main import app
from llm_rpg.storage.database import Base, get_db
from llm_rpg.storage.models import (
    EventLogModel,
    LocationModel,
    SessionInventoryItemModel,
    SessionModel,
    SessionNPCStateModel,
    SessionStateModel,
    TurnTransactionModel,
    UserModel,
)


@pytest.fixture
def committed_affordance_api():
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


def _make_player(db, label: str):
    username = f"{label}-{uuid4().hex[:10]}"
    user = UserModel(
        id=uuid4().hex,
        username=username,
        email=f"{username}@example.test",
        password_hash=CryptContext(schemes=["bcrypt"], deprecated="auto").hash("TestPass123!"),
        is_admin=False,
    )
    db.add(user)
    db.flush()
    from llm_rpg.api.auth import create_access_token

    token = create_access_token({"sub": user.id, "username": user.username})
    return user.id, {"Authorization": f"Bearer {token}"}


def test_rules3_affordances_are_owner_only_allowlisted_and_read_only(committed_affordance_api):
    """The shipped chapter now binds rules 3; the projection stays allowlisted."""
    client, db = committed_affordance_api
    from llm_rpg.core.content_publish_service import publish_content_pack_version
    from llm_rpg.core.playthrough_instance_service import create_content_v1_instance

    owner_id, owner_headers = _make_player(db, "affordance-owner")
    db.commit()
    pack_dir = Path(__file__).resolve().parents[3] / "content_packs" / "qingyun_trial_mvp"
    published = publish_content_pack_version(db, pack_dir=pack_dir)
    created = create_content_v1_instance(
        db,
        user_id=owner_id,
        version_id=published.version_id,
    )
    session_id = created["session_id"]
    world_id = created["world_id"]
    scriptorium = db.query(LocationModel).filter_by(world_id=world_id, code="scriptorium").one()
    session_state = db.query(SessionStateModel).filter_by(session_id=session_id).one()
    session_state.current_location_id = scriptorium.id
    db.commit()

    session_row = db.get(SessionModel, session_id)
    state_before = (
        session_state.current_location_id,
        session_state.active_mode,
        session_state.global_flags_json,
        session_row.last_played_at,
    )
    session_counts_before = {
        "events": db.query(EventLogModel).filter_by(session_id=session_id).count(),
        "transactions": db.query(TurnTransactionModel).filter_by(session_id=session_id).count(),
        "npc_states": db.query(SessionNPCStateModel).filter_by(session_id=session_id).count(),
        "items": db.query(SessionInventoryItemModel).filter_by(session_id=session_id).count(),
        "session_states": db.query(SessionStateModel).filter_by(session_id=session_id).count(),
    }
    response = client.get(
        f"/sessions/{session_id}/action-affordances",
        headers=owner_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert body["runtime_mode"] == "content_v1"
    assert body["engine_rules_version"] == 3
    assert body["location"] == {"location_id": scriptorium.id, "name": "藏书阁"}
    assert body["interactions"] == [
        {"id": "formation_archive", "name": "阵法档案", "action": "inspect"}
    ]
    assert body["known_lore"] == []
    assert body["visible_items"] == []
    assert "formation_flaw_evidence" not in response.text
    assert "第七节点相位偏移" not in response.text
    assert {entry["name"] for entry in body["move_destinations"]} == {"外门广场"}
    assert body["move_destinations"][0]["duration_minutes"] == 2
    assert body["outcome"] is None

    db.expire_all()
    session_state = db.query(SessionStateModel).filter_by(session_id=session_id).one()
    session_counts_after = {
        "events": db.query(EventLogModel).filter_by(session_id=session_id).count(),
        "transactions": db.query(TurnTransactionModel).filter_by(session_id=session_id).count(),
        "npc_states": db.query(SessionNPCStateModel).filter_by(session_id=session_id).count(),
        "items": db.query(SessionInventoryItemModel).filter_by(session_id=session_id).count(),
        "session_states": db.query(SessionStateModel).filter_by(session_id=session_id).count(),
    }
    assert session_counts_after == session_counts_before
    assert (
        session_state.current_location_id,
        session_state.active_mode,
        session_state.global_flags_json,
        db.get(SessionModel, session_id).last_played_at,
    ) == state_before

    other_id, other_headers = _make_player(db, "affordance-other")
    db.commit()
    assert other_id != owner_id
    forbidden = client.get(
        f"/sessions/{session_id}/action-affordances",
        headers=other_headers,
    )
    assert forbidden.status_code == 403
