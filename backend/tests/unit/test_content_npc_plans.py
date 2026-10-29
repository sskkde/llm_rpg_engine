from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from llm_rpg.content.compiler import compile_pack_v2
from llm_rpg.content.loader_v2 import load_pack_v2
from llm_rpg.content.runtime_models import (
    CurrentPlanState,
    PlanStatus,
    build_compiled_rules,
)
from llm_rpg.core.content_cognition import build_cognition_plan
from llm_rpg.core.content_rules import CompiledContentRules
from llm_rpg.core.npc_plan_policy import evaluate_condition, select_plan
from llm_rpg.core.time_simulation import (
    PlayerActionKind,
    PlayerActionSpec,
    ScheduledStep,
    SimulationPhase,
    StepKind,
)


REPO_ROOT = Path(__file__).resolve().parents[2].parent


def _load_rules(name: str) -> CompiledContentRules:
    pack = load_pack_v2(REPO_ROOT / "content_packs" / name)
    bundle = compile_pack_v2(pack)
    return CompiledContentRules(build_compiled_rules(bundle.runtime_bundle, binding_hash=bundle.runtime_hash))


def _selection(rules: CompiledContentRules, state: Any, actor: str, tick: int):
    return select_plan(
        data=rules.data,
        state=state,
        actor=actor,
        tick=tick,
        completion_condition_is_true=lambda condition: evaluate_condition(
            condition, data=rules.data, state=state, actor=actor
        ),
    )


def test_goal_tie_break_priority_preconditions_and_completion_filters() -> None:
    bundle = {
        "world": {"id": "world_test", "start_tick": 0},
        "locations": [{"id": "loc"}, {"id": "other"}],
        "routes": [],
        "characters": [{"id": "npc", "initial_location_id": "loc", "alive": True}],
        "items": [],
        "initial_state": {
            "player": {"location_id": "loc", "alive": True},
            "characters": [{"id": "npc", "location_id": "loc", "alive": True}],
            "items": [], "routes": [], "flags": {"ready": False},
        },
        "rules": [], "schedules": [],
        "goals": [
            {"id": "zeta", "character_id": "npc", "priority": 30, "preconditions": None, "completion": None, "recipe": "rz"},
            {"id": "alpha", "character_id": "npc", "priority": 30, "preconditions": None, "completion": None, "recipe": "ra"},
            {"id": "high_false", "character_id": "npc", "priority": 90, "preconditions": {"type": "flag_equals", "key": "ready", "value": True}, "completion": None, "recipe": "rh"},
            {"id": "already_done", "character_id": "npc", "priority": 80, "preconditions": None, "completion": {"type": "actor_at_location", "actor": "npc", "location": "loc"}, "recipe": "rd"},
        ],
        "recipes": [
            {"id": recipe, "steps": [{"action": "wait", "target": None, "ticks": 1}]}
            for recipe in ("rz", "ra", "rh", "rd")
        ],
        "knowledge_rules": [],
    }
    rules = CompiledContentRules(build_compiled_rules(bundle, binding_hash="test"))
    state = rules.initial_state()

    # higher-priority candidates are precondition-false or already complete;
    # the equal-priority tie is resolved by lexical id.
    assert _selection(rules, state, "npc", 1).goal_id == "alpha"
    state.flags["ready"] = True
    assert _selection(rules, state, "npc", 1).goal_id == "high_false"
    state.npc_positions["npc"] = "other"
    assert _selection(rules, state, "npc", 1).goal_id == "high_false"


def test_misty_ford_fallback_at_tick_five_and_primary_goal_after_reopen() -> None:
    rules = _load_rules("misty_ford")
    state = rules.initial_state()
    state.route_overrides["east_bank->west_bank"] = False
    closed = _selection(rules, state, "ferryman", 5)
    assert closed is not None
    assert closed.goal_id == "guard_bridge"
    assert closed.action == "wait"
    assert closed.ticks == 4

    state.route_overrides["east_bank->west_bank"] = True
    reopened = _selection(rules, state, "ferryman", 9)
    assert reopened is not None
    assert reopened.goal_id == "cross_bridge"
    assert reopened.action == "move"
    assert reopened.target == "west_bank"
    assert reopened.ticks == 3


def test_working_state_nested_containers_do_not_share_mutable_objects() -> None:
    rules = _load_rules("misty_ford")
    template = rules.initial_state()
    template.flags["nested"] = {"list": [1]}
    template.npc_current_plans["ferryman"] = CurrentPlanState(
        "cross_bridge", "goal", 1, 0, "wait", None, 0, 1, PlanStatus.WAITING.value
    )
    left = template.copy()
    right = template.copy()
    assert left.flags is not right.flags
    assert left.flags["nested"] is not right.flags["nested"]
    assert left.flags["nested"]["list"] is not right.flags["nested"]["list"]
    assert left.item_instances is not right.item_instances
    assert left.npc_current_plans is not right.npc_current_plans
    assert left.npc_current_plans["ferryman"] is not right.npc_current_plans["ferryman"]
    left.flags["nested"]["list"].append(2)
    left.route_overrides["east_bank->west_bank"] = False
    assert right.flags["nested"]["list"] == [1]
    assert right.route_overrides == {}
    assert template.flags["nested"]["list"] == [1]


def test_compiled_bundle_is_deeply_immutable() -> None:
    rules = _load_rules("misty_ford")
    with pytest.raises(TypeError):
        rules.data.routes[("east_bank", "west_bank")]["open"] = False
    with pytest.raises(TypeError):
        rules.data.initial_state["flags"]["bridge_closed_once"] = True
    with pytest.raises(AttributeError):
        rules.data.binding_hash = "mutable"


def test_herbalist_plan_policy_does_not_consult_bridge_route_override() -> None:
    rules = _load_rules("misty_ford")
    state = rules.initial_state()
    selection = _selection(rules, state, "herbalist", 5)
    assert selection is not None and selection.goal_id == "gather_herbs"

    class NoRouteKnowledge(dict):
        def __contains__(self, key: object) -> bool:
            raise AssertionError("NPC policy attempted to inspect global route override")

        def get(self, key: object, default: Any = None) -> Any:
            raise AssertionError("NPC policy attempted to inspect global route override")

        def items(self):
            raise AssertionError("NPC policy attempted to inspect global route override")

    state.route_overrides = NoRouteKnowledge({"east_bank->west_bank": False})  # type: ignore[assignment]
    selection_without_route_knowledge = _selection(rules, state, "herbalist", 5)
    assert selection_without_route_knowledge == selection


def test_colocated_plan_and_travel_facts_keep_future_target_private() -> None:
    from types import SimpleNamespace

    bundle = {
        "world": {"id": "world_test", "start_tick": 0},
        "locations": [{"id": "origin"}, {"id": "secret_destination"}],
        "routes": [{"from": "origin", "to": "secret_destination", "open": True}],
        "characters": [
            {"id": "planner", "initial_location_id": "origin", "alive": True},
            {"id": "peer", "initial_location_id": "origin", "alive": True},
        ],
        "items": [],
        "initial_state": {
            "player": {"location_id": "origin", "alive": True},
            "characters": [
                {"id": "planner", "location_id": "origin", "alive": True},
                {"id": "peer", "location_id": "origin", "alive": True},
            ],
            "items": [], "routes": [], "flags": {},
        },
        "rules": [], "schedules": [],
        "goals": [{
            "id": "private_goal", "character_id": "planner", "priority": 91,
            "preconditions": None, "completion": None, "recipe": "private_recipe",
            "initial_status": "active",
        }],
        "recipes": [{
            "id": "private_recipe",
            "steps": [{"action": "move", "target": "secret_destination", "ticks": 3}],
        }],
        "knowledge_rules": [
            {
                "id": "plan_owner", "source_event_types": ["plan_selected"],
                "observers": "actor", "memory_kind": "action", "visibility": "npc_private",
                "template": "I plan for {target}",
            },
            {
                "id": "plan_peer", "source_event_types": ["plan_selected"],
                "observers": "at_location", "memory_kind": "observation", "visibility": "npc_shared",
                "template": "I hear the plan targets {target}",
            },
            {
                "id": "travel_owner", "source_event_types": ["npc_travel_started"],
                "observers": "actor", "memory_kind": "action", "visibility": "npc_private",
                "template": "I go to {target}",
            },
            {
                "id": "travel_peer", "source_event_types": ["npc_travel_started"],
                "observers": "at_location", "memory_kind": "observation", "visibility": "npc_shared",
                "template": "I see a departure toward {target}",
            },
        ],
    }
    rules = CompiledContentRules(build_compiled_rules(bundle, binding_hash="privacy-test"))
    state = rules.initial_state()
    selected_events, _, _ = rules._reevaluate_plan(
        state=state,
        actor="planner",
        tick=1,
        cause_step=ScheduledStep(
            step_key="plan-boundary", tick=1, phase=int(SimulationPhase.NPC_MOVE),
            actor_code="planner", kind=StepKind.NPC_TRAVEL_START,
        ),
        player_action=PlayerActionSpec(
            kind=PlayerActionKind.INSTANT, action_type="inspect", start_tick=0, duration_minutes=1,
        ),
    )
    plan_event = next(event for event in selected_events if event.event_type == "plan_selected")
    travel_event = next(event for event in selected_events if event.event_type == "npc_travel_started")
    sensitive_keys = {
        "goal_id", "priority", "source", "generation", "recipe_step", "action",
        "target", "expected_end_tick",
    }

    assert plan_event.visibility_scope == "hidden"
    assert plan_event.public_payload is None
    assert set(plan_event.private_payload or {}) == {"npc_id", "location", *sensitive_keys}
    assert {draft.subject_ref for draft in plan_event.cognition} == {"planner"}
    assert state.npc_current_plans["planner"].target == "secret_destination"
    assert state.npc_current_plans["planner"].expected_end_tick == 4

    assert travel_event.visibility_scope == "player_visible"
    assert travel_event.public_payload == {}
    assert set(travel_event.private_payload or {}) == {"npc_id", "from", "to", "expected_end_tick", "location"}
    assert all(
        draft.subject_ref != "peer" or "secret_destination" not in draft.content
        for draft in travel_event.cognition
    )
    assert any(
        draft.subject_ref == "planner" and "secret_destination" in draft.content
        for draft in travel_event.cognition
    )

    cognition_events = [
        SimpleNamespace(
            seq=seq, event_type=event.event_type, tick=1, step_code="planner@1",
            actor_code="planner", visibility_scope=event.visibility_scope,
            public_payload=event.public_payload, private_payload=event.private_payload,
        )
        for seq, event in enumerate((plan_event, travel_event))
    ]
    cognition_events.append(SimpleNamespace(
        seq=2, event_type="npc_travel_started", tick=1, step_code="planner@1",
        actor_code="planner", visibility_scope="hidden", public_payload=None,
        private_payload=travel_event.private_payload,
    ))
    npc_entries, player_entries = build_cognition_plan(
        advance_result=SimpleNamespace(events=cognition_events, cognition=(), final_state=state),
        knowledge_rules=bundle["knowledge_rules"],
        binding_hash="privacy-test",
        version_id="version-test",
        tick_positions={1: {
            "npc_positions": {"planner": "origin", "peer": "origin"},
            "npc_alive": {"planner": True, "peer": True},
        }},
        event_ids={0: "plan-event", 1: "travel-event", 2: "hidden-travel-event"},
    )
    assert any(entry.subject_ref == "planner" and "secret_destination" in entry.content for entry in npc_entries)
    assert not any(entry.subject_ref == "peer" and "secret_destination" in entry.content for entry in npc_entries)
    assert [entry.fact_value["event_type"] for entry in player_entries] == ["npc_travel_started"]
    assert player_entries[0].fact_value["payload"] == {}
    assert not (sensitive_keys & set(player_entries[0].fact_value["payload"]))


def test_item_event_locations_are_private_and_event_time_for_all_outcomes() -> None:
    from types import SimpleNamespace

    event_payloads = [
        ("item_acquired", {"item": "lantern", "from": "location:origin", "to": "player"}),
        ("item_take_failed", {"item": "lantern", "actor": "player", "reason": "not_allowed"}),
        ("item_used", {"item": "lantern", "actor": "player", "effect": "light"}),
        ("item_use_failed", {"item": "lantern", "actor": "player", "reason": "not_allowed"}),
    ]
    knowledge_rules = [{
        "id": "item_at_event_location",
        "source_event_types": [event_type for event_type, _ in event_payloads],
        "observers": "at_location",
        "memory_kind": "observation",
        "visibility": "npc_shared",
        "template": "Saw {item} at {location}",
    }]
    bundle = {
        "world": {"id": "world_test", "start_tick": 0},
        "locations": [{"id": "origin"}],
        "routes": [],
        "characters": [{"id": "observer", "initial_location_id": "origin", "alive": True}],
        "items": [],
        "initial_state": {
            "player": {"location_id": "origin", "alive": True},
            "characters": [{"id": "observer", "location_id": "origin", "alive": True}],
            "items": [], "routes": [], "flags": {},
        },
        "rules": [], "schedules": [], "goals": [], "recipes": [],
        "knowledge_rules": knowledge_rules,
    }
    rules = CompiledContentRules(build_compiled_rules(bundle, binding_hash="item-location-test"))
    state = rules.initial_state()
    drafts = [
        rules._event(state, event_type, payload, actor="player")
        for event_type, payload in event_payloads
    ]
    assert [draft.public_payload for draft in drafts] == [payload for _, payload in event_payloads]
    assert [draft.private_payload for draft in drafts] == [
        {**payload, "location": "origin"} for _, payload in event_payloads
    ]
    assert all(
        any(cognition.subject_ref == "observer" and "at origin" in cognition.content for cognition in draft.cognition)
        for draft in drafts
    )

    events = [
        SimpleNamespace(
            seq=seq, event_type=event_type, tick=1, step_code=f"player@1:{seq}",
            actor_code="player", visibility_scope=draft.visibility_scope,
            public_payload=draft.public_payload, private_payload=draft.private_payload,
        )
        for seq, ((event_type, _), draft) in enumerate(zip(event_payloads, drafts))
    ]
    # The final player location differs: cognition must use the persisted event-time
    # location, not reconstruct it from the end-of-advance state.
    state.player_location_code = "elsewhere"
    npc_entries, player_entries = build_cognition_plan(
        advance_result=SimpleNamespace(events=events, cognition=(), final_state=state),
        knowledge_rules=knowledge_rules,
        binding_hash="item-location-test",
        version_id="version-test",
        tick_positions={1: {
            "npc_positions": {"observer": "origin"},
            "npc_alive": {"observer": True},
        }},
        event_ids={seq: f"item-event-{seq}" for seq in range(len(events))},
    )
    assert [(entry.source_event_type, entry.location_ref) for entry in npc_entries] == [
        (event_type, "origin") for event_type, _ in event_payloads
    ]
    assert [entry.fact_value["payload"] for entry in player_entries] == [
        payload for _, payload in event_payloads
    ]
