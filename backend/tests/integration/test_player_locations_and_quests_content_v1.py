"""Player-facing location accessibility and content_v1 quest projections."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.api.auth import create_access_token
from llm_rpg.core.content_publish_service import publish_content_pack_version
from llm_rpg.core.playthrough_instance_service import create_content_v1_instance
from llm_rpg.core.turn_service import execute_turn_service
from llm_rpg.main import app
from llm_rpg.storage.database import Base, get_db
from llm_rpg.storage.models import (
    LocationModel,
    QuestStepModel,
    QuestTemplateModel,
    SessionModel,
    SessionQuestStateModel,
    SessionStateModel,
    UserModel,
    WorldModel,
)


_REPO_ROOT = Path(__file__).resolve().parents[3]
_QINGYUN_TRIAL = _REPO_ROOT / "content_packs" / "qingyun_trial_mvp"
_MISTY_FORD = _REPO_ROOT / "content_packs" / "misty_ford"


@pytest.fixture
def api_context():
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
        with TestClient(app) as client:
            db = factory()
            try:
                yield client, db, factory
            finally:
                db.close()
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_override
        engine.dispose()


def _make_player(db, label: str):
    username = f"{label}-{uuid.uuid4().hex[:10]}"
    user = UserModel(id=uuid.uuid4().hex, username=username, is_admin=False)
    db.add(user)
    db.flush()
    token = create_access_token({"sub": user.id, "username": user.username})
    return user, {"Authorization": f"Bearer {token}"}


def _create_content_playthrough(db, user_id: str, pack_dir: Path) -> dict:
    db.commit()
    published = publish_content_pack_version(db, pack_dir=pack_dir)
    created = create_content_v1_instance(
        db, user_id=user_id, version_id=published.version_id
    )
    db.commit()
    return created


def _location_ids_by_code(db, world_id: str) -> dict[str, str]:
    return {
        row.code: row.id
        for row in db.query(LocationModel).filter_by(world_id=world_id).all()
    }


def _turn(db, session_id: str, key: str, action: dict):
    return execute_turn_service(
        db,
        session_id,
        f"step-{key}",
        idempotency_key=key,
        use_mock=True,
        structured_action=action,
    )


def _inspect_turn(db, session_id: str):
    return execute_turn_service(
        db=db,
        session_id=session_id,
        player_input="inspect",
        use_mock=True,
    )


def test_legacy_locations_report_accessible_boolean(api_context):
    client, db, _ = api_context
    user, headers = _make_player(db, "legacy-locations")

    world = WorldModel(
        id=uuid.uuid4().hex,
        code=f"legacy-world-{uuid.uuid4().hex[:8]}",
        name="Legacy World",
        status="active",
    )
    db.add(world)
    db.flush()

    square = LocationModel(
        id=uuid.uuid4().hex,
        world_id=world.id,
        code="square",
        name="广场",
        description="当前地点",
        tags=[],
        access_rules={"always_accessible": True},
    )
    hall = LocationModel(
        id=uuid.uuid4().hex,
        world_id=world.id,
        code="hall",
        name="大殿",
        description="开放地点",
        tags=[],
        access_rules={"always_accessible": True},
    )
    sealed = LocationModel(
        id=uuid.uuid4().hex,
        world_id=world.id,
        code="sealed",
        name="封印之地",
        description="需要钥匙",
        tags=[],
        access_rules={"item_required": "key"},
    )
    hidden = LocationModel(
        id=uuid.uuid4().hex,
        world_id=world.id,
        code="secret",
        name="密室",
        description="隐藏地点",
        tags=["hidden"],
        access_rules={},
    )
    session = SessionModel(
        id=uuid.uuid4().hex,
        user_id=user.id,
        world_id=world.id,
        status="active",
    )
    db.add_all([square, hall, sealed, hidden, session])
    db.flush()
    db.add(SessionStateModel(
        id=uuid.uuid4().hex,
        session_id=session.id,
        current_location_id=square.id,
        active_mode="exploration",
    ))
    db.commit()

    response = client.get(
        f"/player/sessions/{session.id}/locations", headers=headers
    )
    assert response.status_code == 200
    by_id = {item["location_id"]: item for item in response.json()}
    assert by_id[square.id]["is_current"] is True
    assert by_id[square.id]["accessible"] is True
    assert by_id[hall.id]["accessible"] is True
    assert by_id[sealed.id]["accessible"] is False
    assert hidden.id not in by_id

    filtered = client.get(
        f"/player/sessions/{session.id}/locations?accessible=true",
        headers=headers,
    )
    assert filtered.status_code == 200
    filtered_ids = {item["location_id"] for item in filtered.json()}
    assert filtered_ids == {square.id, hall.id}


def test_content_v1_locations_follow_current_position_and_open_routes(api_context):
    client, db, _ = api_context
    user, headers = _make_player(db, "content-locations")
    created = _create_content_playthrough(db, user.id, _MISTY_FORD)
    session_id = created["session_id"]
    world_id = created["world_id"]
    locations = _location_ids_by_code(db, world_id)

    initial = client.get(
        f"/player/sessions/{session_id}/locations", headers=headers
    )
    assert initial.status_code == 200
    initial_by_id = {item["location_id"]: item for item in initial.json()}
    assert initial_by_id[locations["east_bank"]]["is_current"] is True
    assert all(item["accessible"] for item in initial.json())

    _inspect_turn(db, session_id)
    _inspect_turn(db, session_id)
    db.expire_all()

    response = client.get(
        f"/player/sessions/{session_id}/locations", headers=headers
    )
    assert response.status_code == 200
    by_id = {item["location_id"]: item for item in response.json()}
    assert by_id[locations["east_bank"]]["is_current"] is True
    assert by_id[locations["east_bank"]]["accessible"] is True
    assert by_id[locations["watch_house"]]["accessible"] is True
    assert by_id[locations["bridge"]]["accessible"] is True
    assert by_id[locations["west_bank"]]["accessible"] is False

    filtered = client.get(
        f"/player/sessions/{session_id}/locations?accessible=true",
        headers=headers,
    )
    assert filtered.status_code == 200
    assert {item["location_id"] for item in filtered.json()} == {
        locations["east_bank"],
        locations["watch_house"],
        locations["bridge"],
    }


def test_content_v1_quest_journal_projects_steps_and_filters(api_context):
    client, db, _ = api_context
    user, headers = _make_player(db, "content-quests")
    created = _create_content_playthrough(db, user.id, _QINGYUN_TRIAL)
    session_id = created["session_id"]
    world_id = created["world_id"]
    locations = _location_ids_by_code(db, world_id)

    response = client.get(
        f"/player/sessions/{session_id}/quests", headers=headers
    )
    assert response.status_code == 200
    quests = response.json()
    assert len(quests) == 1
    quest = quests[0]
    assert quest["quest_id"] == "submit_token_quest"
    assert quest["title"] == "送达试炼令牌"
    assert quest["description"] == "在 08:40 前把唯一的试炼令牌送抵试炼峰。"
    assert quest["status"] == "active"
    assert quest["stage"] == 1
    assert quest["objectives"] == [
        {"step_no": 1, "objective": "reach_plaza", "completed": False},
        {"step_no": 2, "objective": "reach_peak", "completed": False},
    ]
    assert "plot_beats_fired" not in response.text

    for status_filter, expected_count in (
        ("active", 1),
        ("completed", 0),
        ("failed", 0),
        ("all", 1),
    ):
        filtered = client.get(
            f"/player/sessions/{session_id}/quests?status={status_filter}",
            headers=headers,
        )
        assert filtered.status_code == 200
        assert len(filtered.json()) == expected_count

    _turn(
        db,
        session_id,
        "quest-journal-plaza",
        {
            "action_type": "move",
            "params": {"target_location_id": locations["outer_plaza"]},
        },
    )
    db.expire_all()

    halfway = client.get(
        f"/player/sessions/{session_id}/quests?status=all", headers=headers
    )
    assert halfway.status_code == 200
    halfway_quest = halfway.json()[0]
    assert halfway_quest["status"] == "active"
    assert halfway_quest["stage"] == 2
    assert [objective["completed"] for objective in halfway_quest["objectives"]] == [
        True,
        False,
    ]
    assert "plot_beats_fired" not in halfway.text

    _turn(
        db,
        session_id,
        "quest-journal-anomaly",
        {"action_type": "wait", "params": {"duration_minutes": 10}},
    )
    db.expire_all()

    after_beat = client.get(
        f"/player/sessions/{session_id}/quests", headers=headers
    )
    assert after_beat.status_code == 200
    assert "plot_beats_fired" not in after_beat.text
    assert "anomaly_beat" not in after_beat.text
    assert [objective["completed"] for objective in after_beat.json()[0]["objectives"]] == [
        True,
        False,
    ]

    _turn(
        db,
        session_id,
        "quest-journal-peak",
        {
            "action_type": "move",
            "params": {"target_location_id": locations["trial_peak"]},
        },
    )
    db.expire_all()

    completed = client.get(
        f"/player/sessions/{session_id}/quests?status=completed", headers=headers
    )
    assert completed.status_code == 200
    completed_quests = completed.json()
    assert len(completed_quests) == 1
    completed_quest = completed_quests[0]
    assert completed_quest["status"] == "completed"
    assert [objective["completed"] for objective in completed_quest["objectives"]] == [
        True,
        True,
    ]
    assert "plot_beats_fired" not in completed.text

    active = client.get(
        f"/player/sessions/{session_id}/quests?status=active", headers=headers
    )
    assert active.status_code == 200
    assert active.json() == []

    all_quests = client.get(
        f"/player/sessions/{session_id}/quests?status=all", headers=headers
    )
    assert all_quests.status_code == 200
    assert len(all_quests.json()) == 1

    detail = client.get(
        f"/player/sessions/{session_id}/quests/submit_token_quest",
        headers=headers,
    )
    assert detail.status_code == 200
    assert detail.json()["status"] == "completed"
    assert [objective["completed"] for objective in detail.json()["objectives"]] == [
        True,
        True,
    ]
    assert "plot_beats_fired" not in detail.text


def test_legacy_quest_journal_keeps_existing_projection(api_context):
    client, db, _ = api_context
    user, headers = _make_player(db, "legacy-quests")

    world = WorldModel(
        id=uuid.uuid4().hex,
        code=f"legacy-quest-world-{uuid.uuid4().hex[:8]}",
        name="Legacy Quest World",
        status="active",
    )
    db.add(world)
    db.flush()

    quest = QuestTemplateModel(
        id=uuid.uuid4().hex,
        world_id=world.id,
        code="legacy_quest",
        name="旧任务",
        quest_type="main",
        summary="旧任务描述",
        visibility="visible",
    )
    db.add(quest)
    db.flush()
    db.add(QuestStepModel(
        id=uuid.uuid4().hex,
        quest_template_id=quest.id,
        step_no=1,
        objective="完成旧步骤",
    ))
    session = SessionModel(
        id=uuid.uuid4().hex,
        user_id=user.id,
        world_id=world.id,
        status="active",
    )
    db.add(session)
    db.flush()
    db.add(SessionQuestStateModel(
        id=uuid.uuid4().hex,
        session_id=session.id,
        quest_template_id=quest.id,
        current_step_no=1,
        progress_json={},
        status="active",
        player_visibility="discovered",
    ))
    db.commit()

    response = client.get(
        f"/player/sessions/{session.id}/quests", headers=headers
    )
    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["quest_id"] == quest.id
    assert payload[0]["title"] == "旧任务"
    assert payload[0]["description"] == "旧任务描述"
    assert payload[0]["objectives"] == [
        {"step_no": 1, "objective": "完成旧步骤", "completed": False}
    ]
    assert payload[0]["visibility"] == "discovered"
