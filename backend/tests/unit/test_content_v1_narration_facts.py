"""Player-visible content_v1 adjudication facts for post-commit narration."""

from __future__ import annotations

import copy
import json
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.content.compiler import compile_pack
from llm_rpg.content.loader_v2 import load_pack_from_files
from llm_rpg.content.runtime_models import build_compiled_rules
from llm_rpg.core import turn_service
from llm_rpg.core.content_publish_service import publish_content_pack_version
from llm_rpg.core.content_rules import CompiledContentRules
from llm_rpg.core.playthrough_instance_service import create_content_v1_instance
from llm_rpg.core.time_simulation import PlayerActionSpec, SimulationEvent
from llm_rpg.core.turn_service import _content_v1_narration_facts
from llm_rpg.core.world_advancer import WorldAdvancer
from llm_rpg.llm.proposal_pipeline import build_narration_prompt_v2
from llm_rpg.storage.database import Base
from llm_rpg.storage.models import (
    LocationModel,
    NPCTemplateModel,
    SessionNPCStateModel,
    SessionStateModel,
    UserModel,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_QINGYUN_TRIAL = _REPO_ROOT / "content_packs" / "qingyun_trial_mvp"


def _load_rules() -> CompiledContentRules:
    files = {
        path.name: path.read_bytes()
        for path in sorted(_QINGYUN_TRIAL.glob("*.yaml"))
    }
    pack = load_pack_from_files(files)
    compiled = compile_pack(pack)
    rules = CompiledContentRules(
        build_compiled_rules(
            compiled.runtime_bundle,
            binding_hash=compiled.runtime_hash,
            engine_rules_version=compiled.engine_rules_version,
        )
    )
    assert rules.data.engine_rules_version == 3
    return rules


def _fresh_at(rules: CompiledContentRules, location_code: str):
    state = rules.initial_state()
    state.player_location_code = location_code
    return state, tuple(rules.initial_steps())


def _advance(
    rules: CompiledContentRules,
    state,
    pending,
    *,
    action_type: str,
    minutes: int,
    start: int,
    target_ref: str | None = None,
    target_actor_code: str | None = None,
):
    action = PlayerActionSpec(
        kind="move" if action_type == "move" else "idle",
        action_type=action_type,
        start_tick=start,
        duration_minutes=minutes,
        target_actor_code=target_actor_code,
        target_ref=target_ref,
    )
    return WorldAdvancer(rules).advance(
        state=state,
        player_action=action,
        pending_steps=pending,
    )


def _facts(rules: CompiledContentRules, state, result):
    return _content_v1_narration_facts(
        SimpleNamespace(rules=rules, state=state),
        result,
    )


def test_executed_interaction_discloses_text_and_only_new_player_lore():
    rules = _load_rules()
    data = rules.data

    state, pending = _fresh_at(rules, "scriptorium")
    result = _advance(
        rules,
        state,
        pending,
        action_type="inspect",
        minutes=2,
        start=0,
        target_ref="formation_archive",
    )
    facts = _facts(rules, state, result)
    archive = data.interactions["formation_archive"]
    evidence = data.lore["formation_flaw_evidence"]
    assert facts["action_type"] == "inspect"
    assert facts["action_status"] == "completed"
    assert facts["interactions"] == [{
        "id": "formation_archive",
        "name": archive["name"],
        "action": archive["action"],
        "disclosure": archive["description"],
    }]
    assert facts["lore_revealed"] == [{
        "id": "formation_flaw_evidence",
        "name": evidence["name"],
        "text": evidence["text"],
    }]

    announcement_state, announcement_pending = _fresh_at(rules, "outer_plaza")
    announcement_result = _advance(
        rules,
        announcement_state,
        announcement_pending,
        action_type="inspect",
        minutes=1,
        start=0,
        target_ref="trial_announcement",
    )
    announcement_facts = _facts(
        rules, announcement_state, announcement_result
    )
    announcement = data.interactions["trial_announcement"]
    assert announcement_facts["interactions"] == [{
        "id": "trial_announcement",
        "name": announcement["name"],
        "action": announcement["action"],
        "disclosure": announcement["description"],
    }]
    assert announcement_facts["lore_revealed"] == []

    plain_state, plain_pending = _fresh_at(rules, "scriptorium")
    plain_result = _advance(
        rules,
        plain_state,
        plain_pending,
        action_type="inspect",
        minutes=1,
        start=0,
    )
    plain_facts = _facts(rules, plain_state, plain_result)
    assert plain_facts["interactions"] == []
    assert plain_facts["lore_revealed"] == []
    serialized = json.dumps(plain_facts, ensure_ascii=False)
    assert evidence["name"] not in serialized
    assert evidence["text"] not in serialized


def test_take_and_use_results_report_success_and_failure_reasons():
    rules = _load_rules()
    data = rules.data
    item_name = data.items["trial_token"]["name"]

    state, pending = _fresh_at(rules, "outer_plaza")
    taken = _advance(
        rules,
        state,
        pending,
        action_type="take",
        minutes=1,
        start=0,
        target_ref="trial_token",
    )
    take_facts = _facts(rules, state, taken)
    assert take_facts["item_results"] == [{
        "action": "take",
        "item_id": "trial_token",
        "item_name": item_name,
        "success": True,
    }]

    retake_state = taken.final_state
    retaken = _advance(
        rules,
        retake_state,
        taken.pending_steps,
        action_type="take",
        minutes=1,
        start=1,
        target_ref="trial_token",
    )
    retake_facts = _facts(rules, retake_state, retaken)
    assert retake_facts["item_results"] == [{
        "action": "take",
        "item_id": "trial_token",
        "item_name": item_name,
        "success": False,
        "reason": "already_taken",
    }]

    use_state = taken.final_state
    use_state.player_location_code = "trial_peak"
    used = _advance(
        rules,
        use_state,
        taken.pending_steps,
        action_type="use",
        minutes=1,
        start=1,
        target_ref="trial_token",
    )
    use_facts = _facts(rules, use_state, used)
    assert use_facts["item_results"] == [{
        "action": "use",
        "item_id": "trial_token",
        "item_name": item_name,
        "success": True,
        "effect": data.items["trial_token"]["item_type"],
    }]

    reuse_state = used.final_state
    reused = _advance(
        rules,
        reuse_state,
        used.pending_steps,
        action_type="use",
        minutes=1,
        start=2,
        target_ref="trial_token",
    )
    reuse_facts = _facts(rules, reuse_state, reused)
    assert reuse_facts["item_results"] == [{
        "action": "use",
        "item_id": "trial_token",
        "item_name": item_name,
        "success": False,
        "reason": "already_used",
    }]


def test_evidence_belief_correction_injects_npc_update_and_assistance_state():
    rules = _load_rules()
    data = rules.data
    senior_name = data.characters["senior_sister"]["name"]

    state, pending = _fresh_at(rules, "scriptorium")
    state.subject_knowledge.setdefault("player", set()).add(
        "formation_flaw_evidence"
    )
    corrected = _advance(
        rules,
        state,
        pending,
        action_type="talk",
        minutes=1,
        start=0,
        target_actor_code="senior_sister",
        target_ref="formation_flaw_evidence",
    )
    facts = _facts(rules, state, corrected)
    assert facts["npc_updates"] == [{
        "npc_id": "senior_sister",
        "npc_name": senior_name,
        "change": "belief_corrected",
        "claim_ref": "formation_safe",
        "value": False,
    }]
    assert facts["visible_state_changes"] == [{
        "key": "protection_granted",
        "previous": False,
        "current": True,
    }]

    no_evidence_state, no_evidence_pending = _fresh_at(rules, "scriptorium")
    no_evidence = _advance(
        rules,
        no_evidence_state,
        no_evidence_pending,
        action_type="talk",
        minutes=1,
        start=0,
        target_actor_code="senior_sister",
    )
    no_evidence_facts = _facts(rules, no_evidence_state, no_evidence)
    assert no_evidence_facts["npc_updates"] == []
    assert no_evidence_facts["visible_state_changes"] == []


def test_interruption_elapsed_time_and_terminal_outcomes_are_injected():
    rules = _load_rules()
    data = rules.data

    state, pending = _fresh_at(rules, "mountain_gate")
    interrupted = _advance(
        rules,
        state,
        pending,
        action_type="wait",
        minutes=20,
        start=0,
    )
    assert interrupted.interrupted is True
    interrupt_facts = _facts(rules, state, interrupted)
    assert interrupt_facts["elapsed_minutes"] == 12
    assert interrupt_facts["interrupted"] is True
    assert interrupt_facts["interruption"] == {
        "kind": "formation_anomaly",
        "message": "山间阵法骤然震荡，一股乱流切断了你的行动。",
        "tick": 12,
    }
    assert interrupt_facts["content_outcome"] is None

    success_state, success_pending = _fresh_at(rules, "trial_peak")
    success_state.item_instances["trial_token"] = replace(
        success_state.item_instances["trial_token"],
        owner_type="player",
        owner_ref="player",
    )
    success = _advance(
        rules,
        success_state,
        success_pending,
        action_type="use",
        minutes=1,
        start=0,
        target_ref="trial_token",
    )
    success_facts = _facts(rules, success_state, success)
    assert success_facts["content_outcome"] == {
        "status": "succeeded",
        "reason": "delivered_in_time",
        "tick": 1,
    }
    assert success_facts["outcome_description"] == next(
        outcome["description"]
        for outcome in data.outcomes.values()
        if outcome["reason_code"] == "delivered_in_time"
    )

    failure_state, failure_pending = _fresh_at(rules, "trial_peak")
    failure_state.item_instances["trial_token"] = replace(
        failure_state.item_instances["trial_token"],
        owner_type="player",
        owner_ref="player",
    )
    failure_state.flags["formation_anomaly"] = True
    failure_state.flags["protection_granted"] = False
    failure = _advance(
        rules,
        failure_state,
        failure_pending,
        action_type="use",
        minutes=1,
        start=0,
        target_ref="trial_token",
    )
    failure_facts = _facts(rules, failure_state, failure)
    assert failure_facts["content_outcome"] == {
        "status": "failed",
        "reason": "unprotected_use",
        "tick": 1,
    }


def test_private_payload_hidden_events_and_plot_markers_never_enter_facts():
    rules = _load_rules()
    data = rules.data
    state, pending = _fresh_at(rules, "scriptorium")
    result = _advance(
        rules,
        state,
        pending,
        action_type="inspect",
        minutes=1,
        start=0,
    )
    result.events.append(SimulationEvent(
        seq=9001,
        tick=0,
        phase=1,
        actor_code="world",
        step_code="hidden",
        event_type="knowledge_revealed",
        visibility_scope="hidden",
        public_payload=None,
        private_payload={
            "subject": "player",
            "lore": "formation_flaw_evidence",
            "hidden_identity": "HIDDEN_MARKER",
        },
    ))
    result.events.append(SimulationEvent(
        seq=9002,
        tick=0,
        phase=1,
        actor_code="world",
        step_code="leaky",
        event_type="npc_arrived",
        visibility_scope="player_visible",
        public_payload={"npc_id": "rival", "from": "mountain_gate", "to": "outer_plaza"},
        private_payload={
            "hidden_identity": "HIDDEN_MARKER",
            "plot_beats_fired": {"BEAT_MARKER": 12},
            "private_payload": "PRIVATE_MARKER",
        },
    ))
    result.final_state.plot_beats_fired["BEAT_MARKER"] = 12

    facts = _facts(rules, state, result)
    serialized = json.dumps(facts, ensure_ascii=False)
    assert facts["lore_revealed"] == []
    for marker in (
        "HIDDEN_MARKER",
        "PRIVATE_MARKER",
        "BEAT_MARKER",
        data.lore["formation_flaw_evidence"]["name"],
        data.lore["formation_flaw_evidence"]["text"],
    ):
        assert marker not in serialized
    for field in ("hidden_identity", "plot_beats_fired", "private_payload"):
        assert field not in serialized


def test_narration_prompt_v2_requires_authoritative_facts_and_keeps_contract_v2():
    messages = build_narration_prompt_v2({
        "world_time": {"calendar": "修仙历"},
        "content_outcome": {"status": "failed", "reason": "missed_deadline"},
        "content_v1_facts": {"elapsed_minutes": 12},
    })
    system = messages[0].content
    user = messages[1].content
    for field in ("action_resolution", "content_v1_facts", "world_time", "content_outcome"):
        assert field in system
    assert "不得与权威时间或终局矛盾" in system
    assert '"contract_version": 2' in user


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


def _make_content_session(db) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:12]
    user = UserModel(
        id=f"user-{suffix}",
        username=f"narration-{suffix}",
        is_admin=False,
    )
    db.add(user)
    db.commit()
    published = publish_content_pack_version(db, pack_dir=_QINGYUN_TRIAL)
    created = create_content_v1_instance(
        db,
        user_id=user.id,
        version_id=published.version_id,
    )
    return created["session_id"], created["world_id"]


def _capturing_narration(captured):
    def _capture(*args, **kwargs):
        captured.append(copy.deepcopy(kwargs.get("frozen_context")))
        return turn_service.LLMStageResult(
            stage_name="narration",
            enabled=False,
            timeout=30.0,
            accepted=False,
            fallback_reason="test_stub_disabled",
        )

    return _capture


def test_turn_service_freezes_content_v1_facts_into_narration_context(
    content_db, monkeypatch
):
    db = content_db
    session_id, world_id = _make_content_session(db)
    scriptorium = db.query(LocationModel).filter_by(
        world_id=world_id, code="scriptorium"
    ).one()
    session_state = db.query(SessionStateModel).filter_by(
        session_id=session_id
    ).one()
    session_state.current_location_id = scriptorium.id
    db.commit()

    senior = None
    for row in db.query(SessionNPCStateModel).filter_by(
        session_id=session_id
    ).all():
        template = db.get(NPCTemplateModel, row.npc_template_id)
        if template is not None and template.code == "senior_sister":
            senior = row
            break
    assert senior is not None

    captured = []
    monkeypatch.setattr(
        turn_service,
        "_execute_narration_stage",
        _capturing_narration(captured),
    )
    turn_service.execute_turn_service(
        db,
        session_id,
        "查看阵法档案",
        idempotency_key="narration-facts-inspect",
        use_mock=True,
        structured_action={
            "action_type": "inspect",
            "params": {"interaction_id": "formation_archive"},
        },
    )
    assert len(captured) == 1
    inspect_context = captured[0]
    inspect_facts = inspect_context["content_v1_facts"]
    assert inspect_facts["interactions"][0]["id"] == "formation_archive"
    assert inspect_facts["lore_revealed"][0]["id"] == "formation_flaw_evidence"
    assert inspect_context["action_resolution"]["action_type"] == "inspect"
    assert inspect_context["action_resolution"]["status"] == "accepted"
    assert inspect_context["action_resolution"]["reason_code"] is None
    assert inspect_context["world_time"]["calendar"]
    assert "content_outcome" not in inspect_context

    turn_service.execute_turn_service(
        db,
        session_id,
        "出示阵法档案证据",
        idempotency_key="narration-facts-talk",
        use_mock=True,
        structured_action={
            "action_type": "talk",
            "params": {
                "target_npc_id": senior.id,
                "evidence_lore_id": "formation_flaw_evidence",
            },
        },
    )
    assert len(captured) == 2
    talk_context = captured[1]
    talk_facts = talk_context["content_v1_facts"]
    assert talk_facts["npc_updates"][0]["npc_id"] == "senior_sister"
    assert talk_facts["npc_updates"][0]["change"] == "belief_corrected"
    assert {
        "key": "protection_granted",
        "previous": False,
        "current": True,
    } in talk_facts["visible_state_changes"]
    assert talk_context["action_resolution"]["status"] == "accepted"
    serialized = json.dumps(talk_facts, ensure_ascii=False)
    for field in ("plot_beats_fired", "private_payload", "hidden_identity"):
        assert field not in serialized


def test_turn_service_injects_interruption_and_content_outcome(
    content_db, monkeypatch
):
    db = content_db
    session_id, _world_id = _make_content_session(db)
    captured = []
    monkeypatch.setattr(
        turn_service,
        "_execute_narration_stage",
        _capturing_narration(captured),
    )
    turn_service.execute_turn_service(
        db,
        session_id,
        "等待二十分钟",
        idempotency_key="narration-facts-interrupt",
        use_mock=True,
        structured_action={
            "action_type": "wait",
            "params": {"duration_minutes": 20},
        },
    )
    assert len(captured) == 1
    interrupt_facts = captured[0]["content_v1_facts"]
    assert interrupt_facts["interrupted"] is True
    assert interrupt_facts["interruption"]["kind"] == "formation_anomaly"
    assert interrupt_facts["elapsed_minutes"] == 12
    assert "content_outcome" not in captured[0]

    turn_service.execute_turn_service(
        db,
        session_id,
        "等待二十八分钟",
        idempotency_key="narration-facts-deadline",
        use_mock=True,
        structured_action={
            "action_type": "wait",
            "params": {"duration_minutes": 28},
        },
    )
    assert len(captured) == 2
    deadline_context = captured[1]
    deadline_facts = deadline_context["content_v1_facts"]
    assert deadline_facts["interrupted"] is True
    assert deadline_facts["interruption"]["kind"] == "trial_deadline"
    assert deadline_facts["elapsed_minutes"] == 28
    assert deadline_context["content_outcome"] == {
        "status": "failed",
        "reason": "missed_deadline",
        "tick": 40,
    }
