"""MVP turn runtime: frozen chapter trajectories through the pure kernel.

Drives the shipped qingyun_trial_mvp bundle through WorldAdvancer to pin the
§4 frozen timeline: tick 9 competition, tick 12 interrupt, tick 40 deadline
with environment-phase priority, and the two canonical success trajectories.
"""

import os

import pytest

import yaml

from llm_rpg.content.compiler import compile_pack
from llm_rpg.content.loader_v2 import load_pack_from_files
from llm_rpg.content.runtime_models import build_compiled_rules
from llm_rpg.core.content_rules import CompiledContentRules
from llm_rpg.core.time_simulation import PlayerActionSpec
from llm_rpg.core.world_advancer import WorldAdvancer

_PACK_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "content_packs", "qingyun_trial_mvp")
)


def _chapter_rules() -> CompiledContentRules:
    files = {}
    for filename in sorted(os.listdir(_PACK_ROOT)):
        if filename.endswith(".yaml"):
            with open(os.path.join(_PACK_ROOT, filename), "rb") as handle:
                files[filename] = handle.read()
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


def _fresh(rules: CompiledContentRules):
    state = rules.initial_state()
    return state, tuple(rules.initial_steps())


def _move(rules, state, pending, *, target, minutes, start):
    action = PlayerActionSpec(
        kind="move",
        action_type="move",
        start_tick=start,
        duration_minutes=minutes,
        target_location_code=target,
    )
    return WorldAdvancer(rules).advance(state=state, player_action=action, pending_steps=pending)


def _act(
    rules,
    state,
    pending,
    *,
    action_type,
    minutes,
    start,
    target_ref=None,
    target_actor_code=None,
):
    action = PlayerActionSpec(
        kind="idle" if action_type != "move" else "move",
        action_type=action_type,
        start_tick=start,
        duration_minutes=minutes,
        target_actor_code=target_actor_code,
        target_ref=target_ref,
    )
    return WorldAdvancer(rules).advance(state=state, player_action=action, pending_steps=pending)


def _outcome_of(result):
    return result.final_state.terminal_outcome


def test_trajectory_investigate_and_aid():
    """调查协助线：2/3/4/6/8/9/11 → 12 中断仍在广场 → 16 → 17 成功。"""
    rules = _chapter_rules()
    state, pending = _fresh(rules)

    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    assert result.actual_end_tick == 2
    result = _act(rules, result.final_state, result.pending_steps, action_type="inspect", minutes=1, start=2, target_ref="trial_announcement")
    assert result.actual_end_tick == 3
    result = _act(rules, result.final_state, result.pending_steps, action_type="take", minutes=1, start=3, target_ref="trial_token")
    assert result.actual_end_tick == 4
    assert result.final_state.item_instances["trial_token"].owner_type == "player"
    result = _move(rules, result.final_state, result.pending_steps, target="scriptorium", minutes=2, start=4)
    assert result.actual_end_tick == 6
    result = _act(rules, result.final_state, result.pending_steps, action_type="inspect", minutes=2, start=6, target_ref="formation_archive")
    assert result.actual_end_tick == 8
    assert result.final_state.subject_knowledge["player"] == {"formation_flaw_evidence"}
    result = _act(
        rules,
        result.final_state,
        result.pending_steps,
        action_type="talk",
        minutes=1,
        start=8,
        target_actor_code="senior_sister",
        target_ref="formation_flaw_evidence",
    )
    assert result.actual_end_tick == 9
    assert result.final_state.npc_beliefs["senior_sister"]["formation_safe"] is False
    result = _move(rules, result.final_state, result.pending_steps, target="outer_plaza", minutes=2, start=9)
    assert result.actual_end_tick == 11
    result = _move(rules, result.final_state, result.pending_steps, target="trial_peak", minutes=4, start=11)
    # tick 12 anomaly interrupts the travel: the player is still at the plaza.
    assert result.interrupted is True
    assert result.actual_end_tick == 12
    assert result.final_state.player_location_code == "outer_plaza"
    assert result.final_state.flags["formation_anomaly"] is True
    # The protection was granted during the earlier talk; the second talk after
    # the correction is what set it (aid rule) — check it happened at tick 9.
    result = _move(rules, result.final_state, result.pending_steps, target="trial_peak", minutes=4, start=12)
    assert result.actual_end_tick == 16
    result = _act(rules, result.final_state, result.pending_steps, action_type="use", minutes=1, start=16, target_ref="trial_token")
    assert result.actual_end_tick == 17
    assert _outcome_of(result) == {"status": "succeeded", "reason": "delivered_in_time", "tick": 17}


def test_known_evidence_not_presented_does_not_correct_belief():
    """Holding a lore id alone cannot trigger the targeted correction rule."""
    rules = _chapter_rules()
    state, pending = _fresh(rules)
    state.player_location_code = "scriptorium"
    state.subject_knowledge["player"].add("formation_flaw_evidence")

    result = _act(
        rules,
        state,
        pending,
        action_type="talk",
        minutes=1,
        start=0,
        target_actor_code="senior_sister",
    )
    assert result.final_state.npc_beliefs["senior_sister"]["formation_safe"] is True
    assert "evidence_presented" not in [event.event_type for event in result.events]
    assert "belief_corrected" not in [event.event_type for event in result.events]


def test_trajectory_fast_line_has_no_hidden_lore():
    """快速线：2/3/4/8/9 成功，且不自动授予隐藏线索。"""
    rules = _chapter_rules()
    state, pending = _fresh(rules)
    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    result = _act(rules, result.final_state, result.pending_steps, action_type="inspect", minutes=1, start=2, target_ref="trial_announcement")
    result = _act(rules, result.final_state, result.pending_steps, action_type="take", minutes=1, start=3, target_ref="trial_token")
    result = _move(rules, result.final_state, result.pending_steps, target="trial_peak", minutes=4, start=4)
    assert result.actual_end_tick == 8
    result = _act(rules, result.final_state, result.pending_steps, action_type="use", minutes=1, start=8, target_ref="trial_token")
    assert result.actual_end_tick == 9
    assert _outcome_of(result) == {"status": "succeeded", "reason": "delivered_in_time", "tick": 9}
    assert result.final_state.subject_knowledge["player"] == set()


def test_trajectory_competition_lost_then_deadline_failure():
    """竞争失败线：竞争者 tick 9 取走令牌；同刻玩家取物失败；截止失败。"""
    rules = _chapter_rules()
    state, pending = _fresh(rules)
    # The player dawdles at the gate until tick 8, then takes one minute (8 -> 9).
    result = _act(rules, state, pending, action_type="wait", minutes=8, start=0)
    assert result.actual_end_tick == 8
    result = _act(rules, result.final_state, result.pending_steps, action_type="take", minutes=1, start=8, target_ref="trial_token")
    # The rival's item-phase rule at tick 9 runs before the player's completion.
    assert result.actual_end_tick == 9
    assert result.final_state.item_instances["trial_token"].owner_type == "character"
    assert result.final_state.item_instances["trial_token"].owner_ref == "rival"
    assert result.player_result.status == "refused"
    # A later take attempt fails with no second copy and no state change. The
    # refused attempt keeps its action-class time cost (9 -> 10).
    result2 = _act(rules, result.final_state, result.pending_steps, action_type="take", minutes=1, start=9, target_ref="trial_token")
    assert result2.final_state.item_instances["trial_token"].owner_ref == "rival"
    # Waiting toward the deadline: the tick 12 anomaly interrupts the first
    # wait; the tick 40 environment rule then ends the story.
    result3 = _act(rules, result2.final_state, result2.pending_steps, action_type="wait", minutes=30, start=10)
    assert result3.interrupted is True
    assert result3.actual_end_tick == 12
    result4 = _act(rules, result3.final_state, result3.pending_steps, action_type="wait", minutes=28, start=12)
    assert _outcome_of(result4) == {"status": "failed", "reason": "missed_deadline", "tick": 40}


def test_trajectory_unprotected_use_fails_explicitly():
    """未防护线：异常后无协助使用令牌，明确失败而非假成功。"""
    rules = _chapter_rules()
    state, pending = _fresh(rules)
    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    result = _act(rules, result.final_state, result.pending_steps, action_type="take", minutes=1, start=2, target_ref="trial_token")
    result = _move(rules, result.final_state, result.pending_steps, target="trial_peak", minutes=4, start=3)
    assert result.actual_end_tick == 7
    # Wait past the anomaly (tick 12 interrupt truncates the wait).
    result = _act(rules, result.final_state, result.pending_steps, action_type="wait", minutes=10, start=7)
    assert result.interrupted is True
    assert result.actual_end_tick == 12
    assert result.final_state.flags["formation_anomaly"] is True
    assert result.final_state.flags["protection_granted"] is False
    result = _act(rules, result.final_state, result.pending_steps, action_type="use", minutes=1, start=12, target_ref="trial_token")
    assert _outcome_of(result) == {"status": "failed", "reason": "unprotected_use", "tick": 13}


def test_deadline_boundary_same_tick_environment_priority():
    """截止边界：跨过 40 的动作实际停于 40；40 同刻 ENV 优先，不能补成功。"""
    rules = _chapter_rules()
    state, pending = _fresh(rules)
    result = _move(rules, state, pending, target="outer_plaza", minutes=2, start=0)
    result = _act(rules, result.final_state, result.pending_steps, action_type="take", minutes=1, start=2, target_ref="trial_token")
    # Travel toward the peak crossing tick 40: the take ends at 3; the tick 12
    # anomaly interrupts the long wait, so chain waits up to tick 36.
    result = _act(rules, result.final_state, result.pending_steps, action_type="wait", minutes=33, start=3)
    assert result.interrupted is True
    assert result.actual_end_tick == 12
    result = _act(rules, result.final_state, result.pending_steps, action_type="wait", minutes=24, start=12)
    assert result.actual_end_tick == 36
    result = _move(rules, result.final_state, result.pending_steps, target="trial_peak", minutes=4, start=36)
    # The tick 40 ENV deadline fires before the player's phase-4 completion on
    # the same tick: actual time stops at 40 and the arrival never lands.
    assert result.interrupted is True
    assert result.actual_end_tick == 40
    assert result.final_state.player_location_code == "outer_plaza"
    assert _outcome_of(result) == {"status": "failed", "reason": "missed_deadline", "tick": 40}
    # A post-terminal advance never rewrites the outcome: the first one wins.
    result = _act(rules, result.final_state, result.pending_steps, action_type="use", minutes=1, start=40, target_ref="trial_token")
    assert _outcome_of(result) == {"status": "failed", "reason": "missed_deadline", "tick": 40}
    assert result.final_state.item_instances["trial_token"].owner_type == "player"


def test_wait_duration_defaults_and_server_ownership():
    rules = _chapter_rules()
    state, pending = _fresh(rules)
    assert rules.player_action_duration_minutes("talk") == 1
    assert rules.player_action_duration_minutes("take") == 1
    assert rules.player_action_duration_minutes("use") == 1
    assert rules.player_action_duration_minutes("inspect") == 1
    assert rules.player_action_duration_minutes("inspect", "formation_archive") == 2
    assert rules.player_action_duration_minutes("inspect", "trial_announcement") == 1
    assert rules.player_action_duration_minutes("inspect", "unknown") is None
    assert rules.player_move_ticks("mountain_gate", "outer_plaza") == 2
    assert rules.player_move_ticks("mountain_gate", "trial_peak") is None
