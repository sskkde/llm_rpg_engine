"""MVP cognition kernel: knowledge/belief conditions and effects, terminal outcome.

Pure rules-2 kernel tests (no DB): knowledge_has / belief_is evaluation, the
restricted knowledge_reveal / belief_correct / outcome_set effects, first-wins
terminality, and the run-state schema 2 codec.
"""

import pytest

from llm_rpg.content.runtime_models import build_compiled_rules
from llm_rpg.core.content_rules import CompiledContentRules
from llm_rpg.core.content_runtime import (
    ContentRunState,
    decode_content_run_state,
    encode_content_run_state,
)
from llm_rpg.core.time_simulation import PlayerActionSpec
from llm_rpg.core.world_advancer import WorldAdvancer


def _rules_v2_bundle() -> dict:
    return {
        "world": {"id": "w", "name": "W", "start_tick": 0},
        "locations": [
            {"id": "gate", "name": "门", "description": ""},
            {"id": "plaza", "name": "广场", "description": ""},
        ],
        "routes": [
            {"from": "gate", "to": "plaza", "open": True, "travel_ticks": 2, "bidirectional": True}
        ],
        "characters": [
            {"id": "sage", "name": "师者", "description": "", "initial_location_id": "plaza", "alive": True}
        ],
        "items": [
            {"id": "token", "name": "令牌", "item_type": "token", "quantity": 1,
             "player_can_take": True, "player_can_use": True},
            {"id": "seal", "name": "封印", "item_type": "seal", "quantity": 1,
             "player_can_take": False, "player_can_use": False},
        ],
        "initial_state": {
            "player": {"location_id": "gate", "alive": True},
            "characters": [{"id": "sage", "location_id": "plaza", "alive": True}],
            "items": [{"id": "token", "owner": "location:plaza"},
                      {"id": "seal", "owner": "location:plaza"}],
            "flags": {"anomaly": False, "aided": False},
        },
        "rules": [
            {
                "id": "reveal_rule",
                "trigger": {"type": "on_time_crossed", "due_tick": 1, "phase": "environment"},
                "condition": None,
                "effects": [{"type": "knowledge_reveal", "lore": "evidence", "subject": "player"}],
                "fire_policy": {"mode": "once_per_instance"},
                "priority": 10,
            },
            {
                "id": "correct_rule",
                "trigger": {"type": "on_action_completed", "action": "talk", "actor": "player"},
                "condition": {"all": [{"type": "knowledge_has", "subject": "player", "lore": "evidence"}]},
                "effects": [{"type": "belief_correct", "npc": "sage", "claim_ref": "formation_safe",
                             "value": False, "evidence": "evidence"}],
                "fire_policy": {"mode": "once_per_instance"},
                "priority": 10,
            },
            {
                "id": "aid_rule",
                "trigger": {"type": "on_action_completed", "action": "talk", "actor": "player"},
                "condition": {"all": [{"type": "belief_is", "npc": "sage", "claim_ref": "formation_safe", "value": False}]},
                "effects": [{"type": "flag_set", "key": "aided", "value": True}],
                "fire_policy": {"mode": "once_per_instance"},
                "priority": 5,
            },
            {
                "id": "win_rule",
                "trigger": {"type": "on_action_completed", "action": "use", "actor": "player"},
                "condition": None,
                "effects": [{"type": "outcome_set", "status": "succeeded", "reason": "delivered"}],
                "fire_policy": {"mode": "once_per_instance"},
                "priority": 10,
            },
        ],
        "lore": [{"id": "evidence", "name": "证据", "text": "档案记录", "tags": []}],
        "interactions": [
            {"id": "archive", "location_id": "plaza", "name": "档案", "description": "",
             "action": "inspect", "duration_minutes": 2, "reveals": ["evidence"]}
        ],
        "initial_beliefs": [
            {"npc_id": "sage", "claim_ref": "formation_safe", "value": True, "description": ""}
        ],
        "outcomes": [{"id": "win", "status": "succeeded", "reason_code": "delivered", "description": ""}],
    }


def _rules():
    return CompiledContentRules(build_compiled_rules(_rules_v2_bundle(), binding_hash="a" * 64, engine_rules_version=2))


def _action(
    action_type: str,
    *,
    minutes: int = 1,
    target_location=None,
    target_ref=None,
    target_actor_code=None,
    start: int = 0,
):
    return PlayerActionSpec(
        kind="idle" if action_type != "move" else "move",
        action_type=action_type,
        start_tick=start,
        duration_minutes=minutes,
        target_location_code=target_location,
        target_ref=target_ref,
        target_actor_code=target_actor_code,
    )


def test_initial_state_seeds_beliefs_and_empty_knowledge():
    rules = _rules()
    state = rules.initial_state()
    assert state.npc_beliefs == {"sage": {"formation_safe": True}}
    assert state.subject_knowledge == {"player": set()}
    assert state.terminal_outcome is None


def test_inspect_interaction_reveals_lore_at_completion_only():
    rules = _rules()
    state = rules.initial_state()
    state.player_location_code = "plaza"
    advancer = WorldAdvancer(rules)
    result = advancer.advance(state=state, player_action=_action("inspect", minutes=2, target_ref="archive"))
    assert result.player_result.status == "completed"
    assert result.actual_end_tick == 2
    known = result.final_state.subject_knowledge["player"]
    assert known == {"evidence"}
    event_types = [event.event_type for event in result.events]
    assert "player_observed" in event_types
    assert "knowledge_revealed" in event_types


def test_plain_inspect_reveals_nothing():
    rules = _rules()
    state = rules.initial_state()
    state.player_location_code = "plaza"
    result = WorldAdvancer(rules).advance(state=state, player_action=_action("inspect", minutes=1))
    assert result.final_state.subject_knowledge["player"] == set()


def test_belief_correction_requires_targeted_presentation_of_held_evidence():
    rules = _rules()
    state = rules.initial_state()
    state.player_location_code = "plaza"
    # A targeted conversation without evidence cannot correct the claim.
    result = WorldAdvancer(rules).advance(
        state=state,
        player_action=_action("talk", minutes=1, target_actor_code="sage"),
    )
    assert result.final_state.npc_beliefs["sage"]["formation_safe"] is True
    assert "evidence_presented" not in [event.event_type for event in result.events]

    # Knowing lore is not the same as presenting it to the NPC.
    state2 = rules.initial_state()
    state2.player_location_code = "plaza"
    state2.subject_knowledge["player"].add("evidence")
    not_presented = WorldAdvancer(rules).advance(
        state=state2,
        player_action=_action("talk", minutes=1, target_actor_code="sage"),
    )
    assert not_presented.final_state.npc_beliefs["sage"]["formation_safe"] is True
    assert "evidence_presented" not in [event.event_type for event in not_presented.events]

    # Only the exact held lore, addressed to the co-located NPC, changes belief.
    state3 = rules.initial_state()
    state3.player_location_code = "plaza"
    state3.subject_knowledge["player"].add("evidence")
    presented = WorldAdvancer(rules).advance(
        state=state3,
        player_action=_action(
            "talk", minutes=1, target_actor_code="sage", target_ref="evidence"
        ),
    )
    assert presented.final_state.npc_beliefs["sage"]["formation_safe"] is False
    evidence_event = next(event for event in presented.events if event.event_type == "evidence_presented")
    talk_event = next(event for event in presented.events if event.event_type == "player_talk_completed")
    correction_event = next(event for event in presented.events if event.event_type == "belief_corrected")
    assert evidence_event.actor_code == "player"
    assert talk_event.public_payload["location"] == "plaza"
    assert correction_event.public_payload["location"] == "plaza"
    assert evidence_event.public_payload == {
        "npc": "sage",
        "lore": "evidence",
        "tick": 1,
        "location": "plaza",
    }
    assert correction_event.public_payload["evidence"] == "evidence"

    # A valid lore id cannot be disclosed to a different / absent target.
    wrong_target_state = rules.initial_state()
    wrong_target_state.player_location_code = "plaza"
    wrong_target_state.subject_knowledge["player"].add("evidence")
    wrong_target = WorldAdvancer(rules).advance(
        state=wrong_target_state,
        player_action=_action(
            "talk", minutes=1, target_actor_code="other", target_ref="evidence"
        ),
    )
    assert wrong_target.final_state.npc_beliefs["sage"]["formation_safe"] is True
    assert "evidence_presented" not in [event.event_type for event in wrong_target.events]

    # A far-away talk never discloses evidence or corrects the belief.
    far_state = rules.initial_state()
    far_state.player_location_code = "gate"
    far_state.subject_knowledge["player"].add("evidence")
    far = WorldAdvancer(rules).advance(
        state=far_state,
        player_action=_action(
            "talk", minutes=1, target_actor_code="sage", target_ref="evidence"
        ),
    )
    assert far.final_state.npc_beliefs["sage"]["formation_safe"] is True
    assert "evidence_presented" not in [event.event_type for event in far.events]


def test_outcome_first_wins_and_second_attempt_is_noop():
    from dataclasses import replace as dc_replace

    rules = _rules()
    state = rules.initial_state()
    state.player_location_code = "plaza"
    state.item_instances["token"] = dc_replace(state.item_instances["token"], owner_type="player", owner_ref="player")
    first = WorldAdvancer(rules).advance(state=state, player_action=_action("use", minutes=1, target_ref="token"))
    assert first.final_state.terminal_outcome == {"status": "succeeded", "reason": "delivered", "tick": 1}
    outcome_events = [event for event in first.events if event.event_type == "outcome_set"]
    assert len(outcome_events) == 1

    # A second outcome attempt in a later advance never overrides the first.
    state2 = first.final_state
    second = WorldAdvancer(rules).advance(
        state=state2, player_action=_action("talk", minutes=1, start=1)
    )
    assert second.final_state.terminal_outcome == {"status": "succeeded", "reason": "delivered", "tick": 1}


def test_take_and_use_completion_semantics_and_forbidden_items():
    from dataclasses import replace as dc_replace

    rules = _rules()
    state = rules.initial_state()
    advancer = WorldAdvancer(rules)
    # Take at the wrong location refuses with no ownership change.
    refused = advancer.advance(state=state, player_action=_action("take", minutes=1, target_ref="token"))
    assert refused.player_result.status == "refused"
    assert refused.final_state.item_instances["token"].owner_type == "location"

    # Take at the item's location transfers at the completion tick, not before.
    state2 = rules.initial_state()
    state2.player_location_code = "plaza"
    taken = WorldAdvancer(rules).advance(state=state2, player_action=_action("take", minutes=1, target_ref="token"))
    assert taken.player_result.status == "completed"
    assert taken.final_state.item_instances["token"].owner_type == "player"
    assert "item_acquired" in [event.event_type for event in taken.events]

    # Direct ownership state stays a frozen value object.
    assert dc_replace(taken.final_state.item_instances["token"], owner_type="player").owner_type == "player"

    # A forbidden item never transfers.
    state3 = rules.initial_state()
    state3.player_location_code = "plaza"
    forbidden = WorldAdvancer(rules).advance(state=state3, player_action=_action("take", minutes=1, target_ref="seal"))
    assert forbidden.player_result.status == "refused"
    assert forbidden.final_state.item_instances["seal"].owner_type == "location"


def test_rules_v1_bundle_rejects_v2_effect():
    bundle = _rules_v2_bundle()
    bundle["rules"][0]["effects"] = [{"type": "knowledge_reveal", "lore": "evidence", "subject": "player"}]
    from llm_rpg.models.content_v2 import ContentV2Error

    with pytest.raises(ContentV2Error):
        build_compiled_rules(bundle, binding_hash="a" * 64, engine_rules_version=1)


def test_run_state_schema2_codec_roundtrip_and_rejection():
    base = dict(
        profile_id="content_v1",
        binding_hash="a" * 64,
        engine_rules_version=2,
        logical_tick=4,
        next_event_seq=2,
        rules_fired={"r|1": "1"},
        flags={"anomaly": False},
        route_overrides={},
        pending_steps=("rule:r@3",),
        subject_knowledge={"player": ["evidence"]},
        outcome={"status": "succeeded", "reason": "delivered", "tick": 4},
    )
    state = ContentRunState(schema_version=2, **base)
    encoded = encode_content_run_state(state)
    assert encoded["schema_version"] == 2
    assert encoded["subject_knowledge"] == {"player": ["evidence"]}
    decoded = decode_content_run_state(encoded, expected_binding_hash="a" * 64)
    assert decoded.outcome == {"status": "succeeded", "reason": "delivered", "tick": 4}
    assert decoded.subject_knowledge == {"player": ["evidence"]}

    # Rules 1 sessions keep the exact legacy schema 1 body (no new keys).
    legacy = {
        "schema_version": 1,
        "profile_id": "content_v1",
        "binding_hash": "a" * 64,
        "engine_rules_version": 1,
        "logical_tick": 0,
        "next_event_seq": 0,
        "rules_fired": {},
        "flags": {},
        "route_overrides": {},
        "pending_steps": [],
    }
    decoded_legacy = decode_content_run_state(legacy, expected_binding_hash="a" * 64)
    assert decoded_legacy.subject_knowledge == {}
    assert decoded_legacy.outcome is None
    polluted = dict(legacy)
    polluted["subject_knowledge"] = {"player": ["evidence"]}
    with pytest.raises(Exception):
        decode_content_run_state(polluted, expected_binding_hash="a" * 64)

    # A rules 2 body with a bad outcome shape is rejected.
    bad = dict(encoded)
    bad["outcome"] = {"status": "maybe"}
    with pytest.raises(Exception):
        decode_content_run_state(bad, expected_binding_hash="a" * 64)

    # A schema 1 body claiming rules 2 is rejected.
    mismatched = dict(encoded)
    mismatched["schema_version"] = 1
    with pytest.raises(Exception):
        decode_content_run_state(mismatched, expected_binding_hash="a" * 64)
