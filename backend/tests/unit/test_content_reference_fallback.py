"""Rules-3 deterministic target fallback.

The model is offered ids *and* human-readable names. Real sampling showed it
sometimes copies the name (or omits the id after naming the target in the
player's text). Rules 3 canonicalises that back to one offered id, but only
when exactly one candidate matches; an invented, ambiguous or generic fragment
must still be refused. Rules 2 behaviour is unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from llm_rpg.core.action_authorization import (
    _authorize_rules_v2_player_action,
    _content_item_candidates,
    _unique_input_reference,
    _unique_offered_reference,
)
from llm_rpg.core.action_reason import ActionDetailCode
from llm_rpg.models.action_contract import TakeIntentParams, UseIntentParams


@dataclass(frozen=True)
class _Instance:
    owner_type: str
    owner_ref: str


@dataclass
class _Ctx:
    content_engine_rules_version: int = 3
    content_current_location_code: str = "trial_peak"
    content_item_definitions: dict = field(default_factory=dict)
    content_item_instances: dict = field(default_factory=dict)
    content_lore_names: dict = field(default_factory=dict)
    content_location_names: dict = field(default_factory=dict)
    content_player_knowledge: frozenset = frozenset()
    player_input: str = ""


def _item(item_id: str, name: str, *, owner_type: str = "player", owner_ref: str = "player") -> tuple:
    return (
        item_id,
        {"id": item_id, "name": name, "player_can_take": True, "player_can_use": True},
        _Instance(owner_type, owner_ref),
    )


def _ctx(*items: tuple, location: str = "trial_peak", text: str = "", version: int = 3) -> _Ctx:
    definitions = {item[0]: item[1] for item in items}
    instances = {item[0]: item[2] for item in items}
    return _Ctx(
        content_engine_rules_version=version,
        content_current_location_code=location,
        content_item_definitions=definitions,
        content_item_instances=instances,
        player_input=text,
    )


def test_offered_name_and_unique_fragment_resolve_to_the_offered_id():
    candidates = {"trial_token": "试炼令牌"}
    assert _unique_offered_reference("试炼令牌", candidates) == "trial_token"
    assert _unique_offered_reference("令牌", candidates) == "trial_token"
    assert _unique_offered_reference(" 令牌 ", candidates) == "trial_token"


def test_offered_name_ambiguity_and_one_character_fragments_are_refused():
    candidates = {"a": "试炼令牌", "b": "备选令牌"}
    assert _unique_offered_reference("令牌", candidates) is None
    assert _unique_offered_reference("令", {"a": "试炼令牌"}) is None
    assert _unique_offered_reference("不存在的物品", candidates) is None
    assert _unique_offered_reference(None, candidates) is None


def test_input_fallback_needs_a_unique_longest_fragment():
    assert _unique_input_reference("仍使用令牌。", {"trial_token": "试炼令牌"}) == "trial_token"
    assert _unique_input_reference("仔细调查阵法档案。", {"archive": "阵法档案"}) == "archive"
    assert _unique_input_reference("向师姐出示证据。", {"sister": "静璃师姐"}) == "sister"
    # A generic observation must not silently become a targeted interaction.
    assert _unique_input_reference("观察四周。", {"archive": "阵法档案"}) is None
    # Equal-length evidence for two candidates is ambiguous.
    assert _unique_input_reference("令牌与档案。", {"a": "试炼令牌", "b": "阵法档案"}) is None


def test_item_candidates_only_include_the_items_this_action_could_address():
    ctx = _ctx(
        _item("held", "试炼令牌"),
        _item("ground", "地上的令牌", owner_type="location", owner_ref="trial_peak"),
        _item("elsewhere", "远处的令牌", owner_type="location", owner_ref="outer_plaza"),
    )
    use_candidates = _content_item_candidates(ctx, "use")
    take_candidates = _content_item_candidates(ctx, "take")
    assert set(use_candidates) == {"held"}
    assert set(take_candidates) == {"ground"}


def test_rules3_use_accepts_the_offered_name():
    ctx = _ctx(_item("trial_token", "试炼令牌"))
    outcome = _authorize_rules_v2_player_action(
        ctx, UseIntentParams(action_type="use", target_item_id="试炼令牌")
    )
    assert outcome is not None and outcome.authorized
    assert outcome.action.target_ref == "trial_token"


def test_rules3_use_recovers_a_missing_target_from_the_player_text():
    ctx = _ctx(_item("trial_token", "试炼令牌"), text="没有防护也使用令牌。")
    outcome = _authorize_rules_v2_player_action(
        ctx, UseIntentParams(action_type="use", target_item_id=None)
    )
    assert outcome is not None and outcome.authorized
    assert outcome.action.target_ref == "trial_token"


def test_rules3_take_accepts_the_offered_name_only_at_its_location():
    ctx = _ctx(
        _item("trial_token", "试炼令牌", owner_type="location", owner_ref="outer_plaza"),
        location="outer_plaza",
    )
    outcome = _authorize_rules_v2_player_action(
        ctx, TakeIntentParams(action_type="take", target_item_id="试炼令牌")
    )
    assert outcome is not None and outcome.authorized
    assert outcome.action.target_ref == "trial_token"


def test_rules3_unknown_or_ambiguous_item_is_still_refused():
    ctx = _ctx(_item("a", "试炼令牌"), _item("b", "备选令牌"), text="使用令牌。")
    outcome = _authorize_rules_v2_player_action(
        ctx, UseIntentParams(action_type="use", target_item_id="令牌")
    )
    assert outcome is not None
    assert not outcome.authorized
    assert outcome.detail_code is ActionDetailCode.ENTITY_NOT_FOUND


def test_rules3_missing_target_without_a_named_item_is_refused():
    ctx = _ctx(_item("trial_token", "试炼令牌"), text="随便试试。")
    outcome = _authorize_rules_v2_player_action(
        ctx, UseIntentParams(action_type="use", target_item_id=None)
    )
    assert outcome is not None
    assert not outcome.authorized
    assert outcome.detail_code is ActionDetailCode.MISSING_TARGET


def test_rules2_keeps_the_strict_id_only_contract():
    ctx = _ctx(_item("trial_token", "试炼令牌"), version=2)
    outcome = _authorize_rules_v2_player_action(
        ctx, UseIntentParams(action_type="use", target_item_id="试炼令牌")
    )
    assert outcome is not None
    assert not outcome.authorized
    assert outcome.detail_code is ActionDetailCode.ENTITY_NOT_FOUND


def test_talk_recovery_uses_the_visible_npc_and_learned_lore():
    from llm_rpg.core.action_authorization import _talk_recovery_intent

    intent = _talk_recovery_intent(
        "把阵法隐患证据出示给师姐，请她协助。",
        {"npc-sister": "静璃师姐"},
        {"formation_flaw_evidence": "阵法隐患的证据"},
        frozenset({"formation_flaw_evidence"}),
    )
    assert intent is not None
    assert intent.intent.action_type == "talk"
    assert intent.intent.target_npc_id == "npc-sister"
    assert intent.intent.evidence_lore_id == "formation_flaw_evidence"


def test_talk_recovery_does_not_invent_targets():
    from llm_rpg.core.action_authorization import _talk_recovery_intent

    # No talk cue: a genuine move stays a move.
    assert _talk_recovery_intent("前往外门广场。", {"n": "静璃师姐"}, {}, frozenset()) is None
    # No offered/visible NPC.
    assert _talk_recovery_intent("出示证据给师姐。", {}, {}, frozenset()) is None
    # Two equally good NPC fragments are ambiguous.
    assert _talk_recovery_intent(
        "出示证据给师姐。", {"a": "静璃师姐", "b": "静水师姐"}, {}, frozenset()
    ) is None


def test_talk_recovery_omits_unlearned_evidence_instead_of_guessing():
    from llm_rpg.core.action_authorization import _talk_recovery_intent

    intent = _talk_recovery_intent(
        "把阵法隐患证据出示给师姐，请她协助。",
        {"npc-sister": "静璃师姐"},
        {"formation_flaw_evidence": "阵法隐患的证据"},
        frozenset(),
    )
    assert intent is not None
    assert intent.intent.action_type == "talk"
    assert intent.intent.evidence_lore_id is None


def test_concrete_move_is_reinterpreted_only_for_a_strong_presentation(monkeypatch):
    from llm_rpg.core import action_authorization as aa

    monkeypatch.setattr(
        aa,
        "_visible_npc_name_candidates",
        lambda _ctx: {"npc-sister": "静璃师姐"},
    )
    ctx = _Ctx(
        content_lore_names={"formation_flaw_evidence": "阵法隐患的证据"},
        content_location_names={"scriptorium": "藏书阁", "plaza": "外门广场"},
        content_player_knowledge=frozenset({"formation_flaw_evidence"}),
    )
    text = "把刚发现的阵法隐患证据当面出示给师姐，请她协助。"
    intent = aa.recover_talk_intent_from_text(ctx, text, allow_concrete_move=True)
    assert intent is not None
    assert intent.intent.action_type == "talk"
    assert intent.intent.target_npc_id == "npc-sister"
    assert intent.intent.evidence_lore_id == "formation_flaw_evidence"

    # A destination keeps the model's move.
    assert aa.recover_talk_intent_from_text(
        ctx, "去藏书阁当面出示证据给师姐。", allow_concrete_move=True
    ) is None
    # Negated or forged evidence never becomes a presentation.
    assert aa.recover_talk_intent_from_text(
        ctx, "当面出示给师姐，但不出示任何证据。", allow_concrete_move=True
    ) is None
    assert aa.recover_talk_intent_from_text(
        ctx, "向师姐当面出示我伪造的证据。", allow_concrete_move=True
    ) is None
    # Without the strong cue a concrete move is not overridden.
    assert aa.recover_talk_intent_from_text(
        ctx, "请师姐看看这份证据。", allow_concrete_move=True
    ) is None
