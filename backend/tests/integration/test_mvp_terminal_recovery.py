"""Complete production trajectories, immutable receipts, and terminal fencing."""
from __future__ import annotations

from pathlib import Path
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.core import turn_service
from llm_rpg.core.content_publish_service import publish_content_pack_version
from llm_rpg.core.content_runtime import load_content_runtime_context
from llm_rpg.core.playthrough_instance_service import create_content_v1_instance
from llm_rpg.storage.database import Base
from llm_rpg.storage.models import (
    GameEventModel, LocationModel, NPCTemplateModel, SessionNPCStateModel,
    TurnTransactionModel, UserModel,
)


@pytest.fixture
def mvp_playthrough():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        with factory() as db:
            user = UserModel(id=uuid.uuid4().hex, username=f"terminal-{uuid.uuid4().hex}", is_admin=False)
            db.add(user)
            db.commit()
            version = publish_content_pack_version(
                db, pack_dir=Path(__file__).resolve().parents[3] / "content_packs/qingyun_trial_mvp",
            )
            created = create_content_v1_instance(db, user_id=user.id, version_id=version.version_id)
            yield db, created["session_id"], version.world_id
    finally:
        engine.dispose()


@pytest.mark.parametrize("trajectory", ["fast", "assisted", "deadline", "race"])
def test_production_trajectory_recovers_final_key_and_rejects_new_actions_read_only(
    mvp_playthrough, monkeypatch, trajectory,
):
    db, session_id, world_id = mvp_playthrough
    locations = {row.code: row.id for row in db.query(LocationModel).filter_by(world_id=world_id).all()}

    def move(code):
        return {"action_type": "move", "params": {"target_location_id": locations[code]}}

    def inspect(code):
        return {"action_type": "inspect", "params": {"interaction_id": code}}

    def wait(minutes):
        return {"action_type": "wait", "params": {"duration_minutes": minutes}}

    take = {"action_type": "take", "params": {"target_item_id": "trial_token"}}
    use = {"action_type": "use", "params": {"target_item_id": "trial_token"}}
    if trajectory == "deadline":
        # Split at observable departure/anomaly boundaries, never patch game state.
        actions = [wait(6), wait(3), wait(3), wait(28)]
        elapsed = [6, 3, 3, 28]
    elif trajectory == "race":
        actions = [move("outer_plaza"), wait(6), take, wait(31), wait(28)]
        elapsed = [2, 6, 1, 3, 28]
    elif trajectory == "assisted":
        senior = db.query(SessionNPCStateModel).join(
            NPCTemplateModel, SessionNPCStateModel.npc_template_id == NPCTemplateModel.id,
        ).filter(
            SessionNPCStateModel.session_id == session_id,
            NPCTemplateModel.world_id == world_id, NPCTemplateModel.code == "senior_sister",
        ).one()
        actions = [
            move("outer_plaza"), inspect("trial_announcement"), take,
            move("scriptorium"), inspect("formation_archive"),
            {"action_type": "talk", "params": {
                "target_npc_id": senior.id, "evidence_lore_id": "formation_flaw_evidence",
            }},
            move("outer_plaza"), move("trial_peak"), move("trial_peak"), use,
        ]
        elapsed = [2, 1, 1, 2, 2, 1, 2, 1, 4, 1]
    else:
        actions = [move("outer_plaza"), inspect("trial_announcement"), take, move("trial_peak"), use]
        elapsed = [2, 1, 1, 4, 1]

    results = []
    for number, (action, minutes) in enumerate(zip(actions, elapsed, strict=True)):
        result = turn_service.execute_turn_service(
            db, session_id, f"step-{number}", idempotency_key=f"terminal-step-{number}",
            use_mock=True, structured_action=action,
        )
        results.append(result)
        assert result.time_advance_result["actual_elapsed_minutes"] == minutes
        if trajectory == "race" and number == 2:
            db.expire_all()
            token = load_content_runtime_context(db, session_id=session_id).state.item_instances["trial_token"]
            assert token.owner_type == "character" and token.owner_ref == "rival"

    final = results[-1]
    expected = (
        {"status": "failed", "reason": "missed_deadline", "tick": 40}
        if trajectory in {"deadline", "race"}
        else {"status": "succeeded", "reason": "delivered_in_time", "tick": sum(elapsed)}
    )
    assert final.content_outcome == expected
    before = (
        db.query(TurnTransactionModel).filter_by(session_id=session_id).count(),
        db.query(GameEventModel).filter_by(session_id=session_id).count(),
    )

    def forbidden_model(**kwargs):
        raise AssertionError("terminal recovery must not invoke an intent or narration model")

    monkeypatch.setattr(turn_service, "_execute_input_intent_stage", forbidden_model)
    monkeypatch.setattr(turn_service, "_execute_narration_stage", forbidden_model)
    last = len(actions) - 1
    recovered = turn_service.execute_turn_service(
        db, session_id, f"step-{last}", idempotency_key=f"terminal-step-{last}",
        use_mock=True, structured_action=actions[-1],
    )
    assert recovered.is_new_turn is False
    assert recovered.transaction_id == final.transaction_id
    assert recovered.content_outcome == final.content_outcome
    assert recovered.action_resolution == final.action_resolution
    earlier = turn_service._get_existing_turn_result(db, session_id, results[0].turn_no)
    assert earlier.content_outcome is None
    with pytest.raises(turn_service.StoryEndedError):
        turn_service.execute_turn_service(
            db, session_id, "new action", idempotency_key="terminal-new-key", use_mock=True,
            structured_action=wait(1),
        )
    assert before == (
        db.query(TurnTransactionModel).filter_by(session_id=session_id).count(),
        db.query(GameEventModel).filter_by(session_id=session_id).count(),
    )
