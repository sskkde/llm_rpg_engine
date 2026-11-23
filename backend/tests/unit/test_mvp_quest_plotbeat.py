"""Rules 3 (source schema 4) Quest/PlotBeat execution through the pure kernel.

Pins the frozen contract in ``docs/design/content-v1-rules3-contract.md``:
declared-order quest steps complete only on a real arrival, plot beats fire at
most once and only write declared flags, rules 2 keeps both objects inert, and
the schema 3 run-state codec is strict.
"""

from __future__ import annotations

import copy
import os
from types import MappingProxyType

import pytest

from llm_rpg.content.compiler import compile_pack
from llm_rpg.content.loader_v2 import load_pack_from_files
from llm_rpg.content.runtime_models import build_compiled_rules
from llm_rpg.core.content_rules import CompiledContentRules
from llm_rpg.core.content_runtime import (
    CONTENT_RUN_STATE_SCHEMA_VERSION_V3,
    ContentRunState,
    ContentRuntimeError,
    decode_content_run_state,
    encode_content_run_state,
)
from llm_rpg.core.time_simulation import PlayerActionSpec
from llm_rpg.core.world_advancer import WorldAdvancer
from llm_rpg.models.content_v2 import ContentV2Error

_PACK_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "content_packs", "qingyun_trial_mvp")
)


def _pack_files() -> dict[str, bytes]:
    files = {}
    for filename in sorted(os.listdir(_PACK_ROOT)):
        if filename.endswith(".yaml"):
            with open(os.path.join(_PACK_ROOT, filename), "rb") as handle:
                files[filename] = handle.read()
    return files


def _compiled_bundle():
    pack = load_pack_from_files(_pack_files())
    compiled = compile_pack(pack)
    assert (compiled.bundle_schema_version, compiled.engine_rules_version) == (3, 3)
    return compiled


def _chapter_rules(engine_rules_version: int = 3) -> CompiledContentRules:
    compiled = _compiled_bundle()
    return CompiledContentRules(
        build_compiled_rules(
            compiled.runtime_bundle,
            binding_hash=compiled.runtime_hash,
            engine_rules_version=engine_rules_version,
        )
    )


def _rules_from_bundle(bundle: dict) -> CompiledContentRules:
    return CompiledContentRules(
        build_compiled_rules(bundle, binding_hash="0" * 64, engine_rules_version=3)
    )


def _move(rules, state, pending, *, target, minutes, start):
    action = PlayerActionSpec(
        kind="move",
        action_type="move",
        start_tick=start,
        duration_minutes=minutes,
        target_location_code=target,
    )
    return WorldAdvancer(rules).advance(state=state, player_action=action, pending_steps=pending)


def _act(rules, state, pending, *, action_type, minutes, start, target_ref=None, target_actor_code=None):
    action = PlayerActionSpec(
        kind="move" if action_type == "move" else "idle",
        action_type=action_type,
        start_tick=start,
        duration_minutes=minutes,
        target_actor_code=target_actor_code,
        target_ref=target_ref,
    )
    return WorldAdvancer(rules).advance(state=state, player_action=action, pending_steps=pending)


def _event_types(result):
    return [event.event_type for event in result.events]


def _fresh(rules):
    return rules.initial_state(), tuple(rules.initial_steps())


# ---------------------------------------------------------------------------
# Compilation
# ---------------------------------------------------------------------------


def test_schema4_compiles_declared_quests_and_plot_beats_in_declared_order():
    rules = _chapter_rules()
    data = rules.data
    assert data.engine_rules_version == 3
    assert [str(quest["id"]) for quest in data.quests] == ["submit_token_quest"]
    steps = [str(step["id"]) for step in data.quests[0]["steps"]]
    assert steps == ["reach_plaza", "reach_peak"]
    assert [step["location_id"] for step in data.quests[0]["steps"]] == ["outer_plaza", "trial_peak"]
    assert [beat.id for beat in data.plot_beats] == ["anomaly_beat"]
    beat = data.plot_beats[0]
    assert beat.trigger.kind == "on_time_crossed"
    assert beat.trigger.due_tick == 12
    assert beat.trigger.phase == 1
    assert beat.visibility == "conditional"
    assert beat.effects[0][0] == "flag_set"


def test_rules2_bundle_keeps_quest_and_plot_beat_objects_inert():
    """The schema-3 pair must not gain any new execution from the same bundle."""
    rules = _chapter_rules(engine_rules_version=2)
    assert rules.data.quests == ()
    assert rules.data.plot_beats == ()
    assert not any(step.kind == "content_plot_beat_fire" for step in rules.initial_steps())

    state, pending = _fresh(rules)
    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    result = _act(
        rules, result.final_state, result.pending_steps, action_type="wait", minutes=10, start=2
    )
    assert result.actual_end_tick == 12
    assert "plot_beat_fired" not in _event_types(result)
    assert "quest_step_completed" not in _event_types(result)
    assert result.final_state.quest_progress == {}
    assert result.final_state.plot_beats_fired == {}


# ---------------------------------------------------------------------------
# Quest steps
# ---------------------------------------------------------------------------


def test_quest_steps_complete_in_declared_order_on_real_arrivals_only():
    rules = _chapter_rules()
    state, pending = _fresh(rules)

    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    assert result.final_state.quest_progress["submit_token_quest"] == ["reach_plaza"]
    step_events = [event for event in result.events if event.event_type == "quest_step_completed"]
    assert len(step_events) == 1
    assert step_events[0].public_payload["quest"] == "submit_token_quest"
    assert step_events[0].public_payload["step"] == "reach_plaza"
    assert step_events[0].public_payload["step_index"] == 0
    assert "quest_completed" not in _event_types(result)

    # Re-entering the first step's location does not complete it twice.
    result = _move(rules, result.final_state, result.pending_steps, target="mountain_gate", minutes=2, start=2)
    assert result.final_state.quest_progress["submit_token_quest"] == ["reach_plaza"]
    result = _move(rules, result.final_state, result.pending_steps, target="outer_plaza", minutes=2, start=4)
    assert result.final_state.quest_progress["submit_token_quest"] == ["reach_plaza"]

    result = _move(rules, result.final_state, result.pending_steps, target="trial_peak", minutes=4, start=6)
    assert result.final_state.quest_progress["submit_token_quest"] == ["reach_plaza", "reach_peak"]
    assert "quest_completed" in _event_types(result)
    completed = [event for event in result.events if event.event_type == "quest_completed"]
    assert completed[0].public_payload == {"quest": "submit_token_quest", "tick": 10}


def test_interrupted_arrival_does_not_complete_the_peak_step():
    """The tick-12 anomaly leaves the player at the plaza: no arrival, no step."""
    rules = _chapter_rules()
    state, pending = _fresh(rules)
    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    assert result.final_state.quest_progress["submit_token_quest"] == ["reach_plaza"]

    # Depart the plaza at tick 10 for a 4-minute trip: the tick-12 interrupt
    # stops the player at the plaza, so the peak step must stay incomplete.
    result = _act(rules, result.final_state, result.pending_steps, action_type="wait", minutes=8, start=2)
    assert result.actual_end_tick == 10
    result = _move(rules, result.final_state, result.pending_steps, target="trial_peak", minutes=4, start=10)
    assert result.interrupted is True
    assert result.actual_end_tick == 12
    assert result.final_state.player_location_code == "outer_plaza"
    assert result.final_state.quest_progress["submit_token_quest"] == ["reach_plaza"]
    assert "quest_step_completed" not in _event_types(result)

    result = _move(rules, result.final_state, result.pending_steps, target="trial_peak", minutes=4, start=12)
    assert result.final_state.player_location_code == "trial_peak"
    assert result.final_state.quest_progress["submit_token_quest"] == ["reach_plaza", "reach_peak"]


# ---------------------------------------------------------------------------
# Plot beats
# ---------------------------------------------------------------------------


def test_time_triggered_plot_beat_fires_once_with_its_declared_flag():
    rules = _chapter_rules()
    state, pending = _fresh(rules)
    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    result = _act(rules, result.final_state, result.pending_steps, action_type="wait", minutes=10, start=2)

    assert result.actual_end_tick == 12
    fired = [event for event in result.events if event.event_type == "plot_beat_fired"]
    assert len(fired) == 1
    assert fired[0].public_payload is None  # conditional + time trigger stays private
    assert fired[0].private_payload["beat"] == "anomaly_beat"
    assert result.final_state.flags["formation_anomaly"] is True
    assert result.final_state.plot_beats_fired == {"anomaly_beat": 12}

    # A later advance must not fire it a second time.
    result = _act(rules, result.final_state, result.pending_steps, action_type="wait", minutes=5, start=12)
    assert "plot_beat_fired" not in [event.event_type for event in result.events]
    assert result.final_state.plot_beats_fired == {"anomaly_beat": 12}


def test_action_triggered_plot_beat_derives_from_the_take_completion():
    compiled = _compiled_bundle()
    bundle = copy.deepcopy(compiled.runtime_bundle)
    bundle["plot_beats"] = [
        {
            "id": "token_taken_beat",
            "name": "令牌入手",
            "description": "",
            "trigger": {
                "type": "on_action_completed",
                "action": "take",
                "actor": "player",
                "location": "outer_plaza",
            },
            "effects": [{"type": "flag_set", "key": "protection_granted", "value": True}],
            "visibility": "revealed",
        }
    ]
    rules = _rules_from_bundle(bundle)
    assert [beat.id for beat in rules.data.plot_beats] == ["token_taken_beat"]

    state, pending = _fresh(rules)
    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    result = _act(
        rules,
        result.final_state,
        result.pending_steps,
        action_type="take",
        minutes=1,
        start=2,
        target_ref="trial_token",
    )
    fired = [event for event in result.events if event.event_type == "plot_beat_fired"]
    assert len(fired) == 1
    assert fired[0].public_payload["beat"] == "token_taken_beat"
    assert result.final_state.flags["protection_granted"] is True
    assert result.final_state.plot_beats_fired == {"token_taken_beat": 3}

    # A second take (already holding the token) must not re-fire the beat.
    result = _act(
        rules,
        result.final_state,
        result.pending_steps,
        action_type="take",
        minutes=1,
        start=3,
        target_ref="trial_token",
    )
    assert result.final_state.plot_beats_fired == {"token_taken_beat": 3}
    assert "plot_beat_fired" not in [event.event_type for event in result.events]


@pytest.mark.parametrize(
    "beat_effects",
    [
        [{"type": "flag_set", "key": "undeclared_flag", "value": True}],
        [{"type": "route_set_open", "from": "outer_plaza", "to": "trial_peak", "open": True}],
    ],
)
def test_plot_beat_rejects_undeclared_flags_and_non_flag_effects(beat_effects):
    compiled = _compiled_bundle()
    bundle = copy.deepcopy(compiled.runtime_bundle)
    bundle["plot_beats"] = [
        {
            "id": "bad_beat",
            "name": "非法",
            "description": "",
            "trigger": {"type": "on_time_crossed", "due_tick": 3, "phase": "environment"},
            "effects": beat_effects,
            "visibility": "hidden",
        }
    ]
    with pytest.raises(ContentV2Error) as excinfo:
        _rules_from_bundle(bundle)
    assert excinfo.value.code == "CONTENT_UNSUPPORTED_FEATURE"


def test_quest_rejects_unknown_location_at_compile_time():
    compiled = _compiled_bundle()
    bundle = copy.deepcopy(compiled.runtime_bundle)
    bundle["quests"] = [
        {"id": "bad_quest", "name": "非法", "description": "", "steps": [{"id": "s1", "location_id": "nowhere"}]}
    ]
    with pytest.raises(ContentV2Error) as excinfo:
        _rules_from_bundle(bundle)
    assert excinfo.value.code == "CONTENT_UNSUPPORTED_FEATURE"


def test_npc_conditional_marker_visibility_uses_the_occurrence_location():
    """Blocker regression: the marker follows where the action happened.

    A rule effect that merely transfers an item is not an ``on_action_completed``
    occurrence (the schema-3 kernel already behaved that way), so the visibility
    contract is pinned directly on the fire step's occurrence location.
    """
    from llm_rpg.core.time_simulation import ScheduledStep

    compiled = _compiled_bundle()
    bundle = copy.deepcopy(compiled.runtime_bundle)
    bundle["plot_beats"] = [
        {
            "id": "rival_take_beat",
            "name": "竞争者取牌",
            "description": "",
            "trigger": {
                "type": "on_action_completed",
                "action": "take",
                "actor": "rival",
                "location": "outer_plaza",
            },
            "effects": [{"type": "flag_set", "key": "protection_granted", "value": True}],
            "visibility": "conditional",
        }
    ]
    rules = _rules_from_bundle(bundle)
    action = PlayerActionSpec(kind="idle", action_type="wait", start_tick=8, duration_minutes=1)
    step = ScheduledStep(
        step_key="plotbeat:rival_take_beat@9",
        tick=9,
        phase=3,
        actor_code="world",
        kind="content_plot_beat_fire",
        payload={
            "plot_beat": "rival_take_beat",
            "occurrence": "rival:take@9:outer_plaza",
            "action_location": "outer_plaza",
        },
    )

    at_plaza, _ = _fresh(rules)
    at_plaza.player_location_code = "outer_plaza"
    effect = rules.apply_step(state=at_plaza, step=step, player_action=action)
    marker = [event for event in effect.events if event.event_type == "plot_beat_fired"][0]
    assert marker.public_payload == {"beat": "rival_take_beat", "tick": 9, "visibility": "conditional"}
    assert at_plaza.plot_beats_fired == {"rival_take_beat": 9}

    at_gate, _ = _fresh(rules)
    at_gate.player_location_code = "mountain_gate"
    effect = rules.apply_step(state=at_gate, step=step, player_action=action)
    marker = [event for event in effect.events if event.event_type == "plot_beat_fired"][0]
    assert marker.public_payload is None
    assert marker.private_payload["beat"] == "rival_take_beat"


@pytest.mark.parametrize("version", [True, False, 1.0, 2.0, 4, "3", None])
def test_rules_builder_rejects_non_integer_or_unknown_engine_versions(version):
    """bool/float compare equal to ints; the builder must not reinterpret them."""
    compiled = _compiled_bundle()
    with pytest.raises(ContentV2Error) as excinfo:
        build_compiled_rules(compiled.runtime_bundle, binding_hash="0" * 64, engine_rules_version=version)
    assert excinfo.value.code == "CONTENT_UNSUPPORTED_FEATURE"


# ---------------------------------------------------------------------------
# Run-state schema 3 codec
# ---------------------------------------------------------------------------


def _run_state(**overrides) -> ContentRunState:
    body = dict(
        schema_version=CONTENT_RUN_STATE_SCHEMA_VERSION_V3,
        profile_id="content_v1",
        binding_hash="a" * 64,
        engine_rules_version=3,
        logical_tick=12,
        next_event_seq=4,
        rules_fired={},
        flags={"formation_anomaly": True},
        route_overrides={},
        pending_steps=(),
        subject_knowledge=MappingProxyType({"player": ["formation_flaw_evidence"]}),
        outcome=None,
        quest_progress=MappingProxyType({"submit_token_quest": ["reach_plaza"]}),
        plot_beats_fired=MappingProxyType({"anomaly_beat": 12}),
    )
    body.update(overrides)
    return ContentRunState(**body)


def test_schema3_run_state_roundtrips_and_stays_strict():
    encoded = encode_content_run_state(_run_state())
    assert encoded["schema_version"] == 3
    assert encoded["quest_progress"] == {"submit_token_quest": ["reach_plaza"]}
    assert encoded["plot_beats_fired"] == {"anomaly_beat": 12}

    decoded = decode_content_run_state(encoded, expected_binding_hash="a" * 64)
    assert decoded.quest_progress == {"submit_token_quest": ["reach_plaza"]}
    assert decoded.plot_beats_fired == {"anomaly_beat": 12}

    tampered = dict(encoded)
    tampered["unknown_key"] = 1
    with pytest.raises(ContentRuntimeError):
        decode_content_run_state(tampered, expected_binding_hash="a" * 64)

    bad_tick = dict(encoded)
    bad_tick["plot_beats_fired"] = {"anomaly_beat": -1}
    with pytest.raises(ContentRuntimeError):
        decode_content_run_state(bad_tick, expected_binding_hash="a" * 64)

    mismatched = dict(encoded)
    mismatched["schema_version"] = 2
    with pytest.raises(ContentRuntimeError):
        decode_content_run_state(mismatched, expected_binding_hash="a" * 64)

    with pytest.raises(ContentRuntimeError):
        decode_content_run_state(encoded, expected_binding_hash="b" * 64)

    # An unknown engine rules version must never be reinterpreted as schema 3.
    future = dict(encoded)
    future["engine_rules_version"] = 4
    with pytest.raises(ContentRuntimeError) as excinfo:
        decode_content_run_state(future, expected_binding_hash="a" * 64)
    assert excinfo.value.code == "CONTENT_RUN_STATE_CORRUPT"


def test_restore_rejects_unknown_quests_and_out_of_order_progress():
    from types import SimpleNamespace

    from llm_rpg.core.content_runtime import _restore_quest_progress

    rules = SimpleNamespace(
        data=SimpleNamespace(
            quests=(
                {"id": "q1", "steps": ({"id": "s1"}, {"id": "s2"})},
                {"id": "q2", "steps": ({"id": "t1"},)},
            )
        )
    )
    assert _restore_quest_progress(rules, _run_state(quest_progress={"q1": ["s1"]})) == {"q1": ["s1"]}
    with pytest.raises(ContentRuntimeError):
        _restore_quest_progress(rules, _run_state(quest_progress={"unknown_quest": []}))
    with pytest.raises(ContentRuntimeError):
        _restore_quest_progress(rules, _run_state(quest_progress={"q1": ["s2"]}))
    with pytest.raises(ContentRuntimeError):
        _restore_quest_progress(rules, _run_state(quest_progress={"q1": ["s1", "s1"]}))
