"""V3 intent, target authorization, and evidence provenance through execute_turn_service."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.core import turn_service
from llm_rpg.core.content_publish_service import publish_content_pack_version
from llm_rpg.core.playthrough_instance_service import create_content_v1_instance
from llm_rpg.core.turn_service import execute_turn_service
from llm_rpg.llm.proposal_pipeline import ProductionContractOutcome, ProposalPipeline
from llm_rpg.models.action_contract import PlayerIntentV3
from llm_rpg.storage.database import Base
from llm_rpg.storage.models import (
    GameEventModel,
    LocationModel,
    NPCBeliefModel,
    NPCTemplateModel,
    SessionNPCStateModel,
    SessionStateModel,
    UserModel,
)


_REPO_ROOT = Path(__file__).resolve().parents[3]
_QINGYUN_TRIAL = _REPO_ROOT / "content_packs" / "qingyun_trial_mvp"


@pytest.fixture
def content_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _v3_intent(params: dict) -> PlayerIntentV3:
    return PlayerIntentV3.model_validate({"contract_version": 3, "intent": params})


def _npc_state_by_code(db, session_id: str, world_id: str, code: str) -> SessionNPCStateModel:
    for row in db.query(SessionNPCStateModel).filter_by(session_id=session_id).all():
        template = db.get(NPCTemplateModel, row.npc_template_id)
        if template is not None and template.world_id == world_id and template.code == code:
            return row
    raise AssertionError(f"missing session NPC {code!r}")


def _belief(db, session_id: str, world_id: str) -> NPCBeliefModel:
    template = db.query(NPCTemplateModel).filter_by(
        world_id=world_id, code="senior_sister"
    ).one()
    return db.query(NPCBeliefModel).filter_by(
        session_id=session_id,
        npc_id=template.id,
        content_claim_ref="formation_safe",
    ).one()


def test_server_selected_v3_inspect_then_only_presented_evidence_corrects_belief(
    content_db, monkeypatch
):
    db = content_db
    user = UserModel(
        id=f"user-{uuid.uuid4().hex[:12]}",
        username=f"mvp-turn-{uuid.uuid4().hex[:12]}",
        is_admin=False,
    )
    db.add(user)
    db.flush()
    published = publish_content_pack_version(db, pack_dir=_QINGYUN_TRIAL)
    created = create_content_v1_instance(
        db, user_id=user.id, version_id=published.version_id
    )
    session_id = created["session_id"]
    world_id = created["world_id"]

    # Start this regression at the authored interaction so the test exercises
    # inspect -> persisted knowledge -> target authorization without unrelated travel.
    scriptorium = db.query(LocationModel).filter_by(
        world_id=world_id, code="scriptorium"
    ).one()
    session_state = db.query(SessionStateModel).filter_by(session_id=session_id).one()
    session_state.current_location_id = scriptorium.id
    senior = _npc_state_by_code(db, session_id, world_id, "senior_sister")
    db.flush()

    intents = [
        _v3_intent({"action_type": "inspect", "interaction_id": "formation_archive"}),
        _v3_intent({
            "action_type": "talk",
            "target_npc_id": senior.id,
            "evidence_lore_id": "not_yet_learned",
        }),
        _v3_intent({
            "action_type": "talk",
            "target_npc_id": senior.id,
            "evidence_lore_id": "formation_flaw_evidence",
        }),
    ]
    calls = []

    async def fake_generate_player_intent(
        self,
        raw_input,
        context,
        prompt_template_id=None,
        session_id=None,
        turn_no=0,
        contract_version=2,
    ):
        calls.append({
            "raw_input": raw_input,
            "context": context,
            "prompt_template_id": prompt_template_id,
            "contract_version": contract_version,
        })
        return ProductionContractOutcome(contract=intents.pop(0))

    monkeypatch.setattr(turn_service, "_is_input_intent_stage_enabled", lambda _db: True)
    monkeypatch.setattr(ProposalPipeline, "generate_player_intent_production", fake_generate_player_intent)

    execute_turn_service(
        db=db,
        session_id=session_id,
        player_input="检查阵法档案",
        idempotency_key="mvp-inspect-interaction",
        use_mock=True,
    )
    assert calls[0]["contract_version"] == 3
    assert calls[0]["prompt_template_id"] == "input_intent_v3"
    assert any(
        item.get("id") == "formation_archive"
        for item in calls[0]["context"].get("available_interactions", [])
    )
    assert not calls[0]["context"].get("known_lore")

    execute_turn_service(
        db=db,
        session_id=session_id,
        player_input="把证据告诉师姐",
        idempotency_key="mvp-talk-unowned-evidence",
        use_mock=True,
    )
    assert _belief(db, session_id, world_id).content_value_json is True
    assert db.query(GameEventModel).filter_by(
        session_id=session_id, event_type="evidence_presented"
    ).count() == 0
    assert "formation_flaw_evidence" in {
        item.get("id") for item in calls[1]["context"].get("known_lore", [])
    }

    execute_turn_service(
        db=db,
        session_id=session_id,
        player_input="出示阵法档案证据",
        idempotency_key="mvp-talk-valid-evidence",
        use_mock=True,
    )
    assert len(intents) == 0
    assert all(call["contract_version"] == 3 for call in calls)
    assert "formation_flaw_evidence" in {
        item.get("id") for item in calls[2]["context"].get("known_lore", [])
    }

    evidence_event = db.query(GameEventModel).filter_by(
        session_id=session_id, event_type="evidence_presented"
    ).one()
    knowledge_event = db.query(GameEventModel).filter_by(
        session_id=session_id, event_type="knowledge_revealed"
    ).one()
    correction_event = db.query(GameEventModel).filter_by(
        session_id=session_id, event_type="belief_corrected"
    ).one()
    evidence_payload = evidence_event.public_payload_json or evidence_event.private_payload_json
    correction_payload = correction_event.public_payload_json or correction_event.private_payload_json
    assert evidence_event.actor_id == "player"
    assert evidence_payload["npc"] == "senior_sister"
    assert evidence_payload["lore"] == "formation_flaw_evidence"
    assert correction_payload["evidence"] == "formation_flaw_evidence"
    assert correction_payload["source_knowledge_event_id"] == knowledge_event.id
    assert correction_payload["evidence_presented_event_id"] == evidence_event.id
    assert evidence_event.result_json["engine_meta"]["sequence"] < correction_event.result_json["engine_meta"]["sequence"]

    belief = _belief(db, session_id, world_id)
    assert belief.content_value_json is False
    assert belief.truth_status == "corrected"
    assert belief.source_game_event_id == knowledge_event.id


def test_explicit_evidence_presentation_overrides_a_concrete_move(
    content_db, monkeypatch
):
    db = content_db
    user = UserModel(
        id=f"user-{uuid.uuid4().hex[:12]}",
        username=f"mvp-turn-{uuid.uuid4().hex[:12]}",
        is_admin=False,
    )
    db.add(user)
    db.flush()
    published = publish_content_pack_version(db, pack_dir=_QINGYUN_TRIAL)
    created = create_content_v1_instance(
        db, user_id=user.id, version_id=published.version_id
    )
    session_id = created["session_id"]
    world_id = created["world_id"]

    scriptorium = db.query(LocationModel).filter_by(
        world_id=world_id, code="scriptorium"
    ).one()
    plaza = db.query(LocationModel).filter_by(
        world_id=world_id, code="outer_plaza"
    ).one()
    session_state = db.query(SessionStateModel).filter_by(session_id=session_id).one()
    session_state.current_location_id = scriptorium.id
    _npc_state_by_code(db, session_id, world_id, "senior_sister")
    db.flush()

    intents = [
        _v3_intent({"action_type": "inspect", "interaction_id": "formation_archive"}),
        # Real sampling classified the explicit presentation below as this move.
        _v3_intent({"action_type": "move", "target_location_id": plaza.id}),
    ]

    async def fake_generate_player_intent(
        self,
        raw_input,
        context,
        prompt_template_id=None,
        session_id=None,
        turn_no=0,
        contract_version=2,
    ):
        return ProductionContractOutcome(contract=intents.pop(0))

    monkeypatch.setattr(turn_service, "_is_input_intent_stage_enabled", lambda _db: True)
    monkeypatch.setattr(ProposalPipeline, "generate_player_intent_production", fake_generate_player_intent)

    execute_turn_service(
        db=db,
        session_id=session_id,
        player_input="检查阵法档案",
        idempotency_key="mvp-concrete-move-inspect",
        use_mock=True,
    )
    result = execute_turn_service(
        db=db,
        session_id=session_id,
        player_input="把刚发现的阵法隐患证据当面出示给师姐，请她协助。",
        idempotency_key="mvp-concrete-move-talk",
        use_mock=True,
    )
    assert result.action_resolution is not None
    assert result.action_resolution["action_type"] == "talk"
    assert result.action_resolution["status"] == "accepted"
    assert len(intents) == 0
    belief = _belief(db, session_id, world_id)
    assert belief.content_value_json is False
    assert belief.truth_status == "corrected"


def test_explicit_evidence_presentation_recovers_when_the_model_returns_no_contract(
    content_db, monkeypatch
):
    db = content_db
    user = UserModel(
        id=f"user-{uuid.uuid4().hex[:12]}",
        username=f"mvp-turn-{uuid.uuid4().hex[:12]}",
        is_admin=False,
    )
    db.add(user)
    db.flush()
    published = publish_content_pack_version(db, pack_dir=_QINGYUN_TRIAL)
    created = create_content_v1_instance(
        db, user_id=user.id, version_id=published.version_id
    )
    session_id = created["session_id"]
    world_id = created["world_id"]

    scriptorium = db.query(LocationModel).filter_by(
        world_id=world_id, code="scriptorium"
    ).one()
    session_state = db.query(SessionStateModel).filter_by(session_id=session_id).one()
    session_state.current_location_id = scriptorium.id
    _npc_state_by_code(db, session_id, world_id, "senior_sister")
    db.flush()

    outcomes = [
        ProductionContractOutcome(
            contract=_v3_intent(
                {"action_type": "inspect", "interaction_id": "formation_archive"}
            )
        ),
        # Real sampling returned a clarification instead of a contract here.
        ProductionContractOutcome(contract=None, reason_code="contract_unavailable"),
    ]

    async def fake_generate_player_intent(
        self,
        raw_input,
        context,
        prompt_template_id=None,
        session_id=None,
        turn_no=0,
        contract_version=2,
    ):
        return outcomes.pop(0)

    monkeypatch.setattr(turn_service, "_is_input_intent_stage_enabled", lambda _db: True)
    monkeypatch.setattr(ProposalPipeline, "generate_player_intent_production", fake_generate_player_intent)

    execute_turn_service(
        db=db,
        session_id=session_id,
        player_input="检查阵法档案",
        idempotency_key="mvp-no-contract-inspect",
        use_mock=True,
    )
    result = execute_turn_service(
        db=db,
        session_id=session_id,
        player_input="把刚发现的阵法隐患证据当面出示给师姐，请她协助。",
        idempotency_key="mvp-no-contract-talk",
        use_mock=True,
    )
    assert result.action_resolution is not None
    assert result.action_resolution["action_type"] == "talk"
    assert result.action_resolution["status"] == "accepted"
    assert len(outcomes) == 0
    belief = _belief(db, session_id, world_id)
    assert belief.content_value_json is False
    assert belief.truth_status == "corrected"
