"""Immutable compiled runtime models for the content_v1 pure rules layer.

This module deliberately imports no ``core`` module: compiled configuration is
an immutable boundary between content validation and the simulation kernel.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional, Tuple

from llm_rpg.models.content_v2 import FROZEN_EVENT_TYPES, ContentV2Error


@dataclass(frozen=True)
class ItemInstanceState:
    code: str
    quantity: int
    owner_type: str  # "player" | "location" | "character"
    owner_ref: str


class PlanStatus(str, Enum):
    INACTIVE = "inactive"
    ACTIVE = "active"
    TRAVELING = "traveling"
    WAITING = "waiting"
    BLOCKED = "blocked"
    ACHIEVED = "achieved"
    FAILED = "failed"


@dataclass(frozen=True)
class CurrentPlanState:
    goal_id: str
    source: str  # "goal" | "schedule"
    generation: int
    recipe_step: int
    action: str  # move|wait|take|use|transfer
    target: Optional[str]
    start_tick: int
    expected_end_tick: int
    status: str
    failure_code: Optional[str] = None


@dataclass(frozen=True)
class CompiledTrigger:
    kind: str  # "on_time_crossed" | "on_action_completed"
    due_tick: Optional[int]
    phase: int
    action: Optional[str]
    actor: Optional[str]
    location: Optional[str]


@dataclass(frozen=True)
class CompiledRule:
    id: str
    priority: int
    trigger: CompiledTrigger
    condition: Any
    effects: tuple
    fire_mode: str  # "once_per_instance" | "once_per_source_event"


@dataclass(frozen=True)
class CompiledPlotBeat:
    """One declarative plot beat the rules-3 kernel may fire exactly once."""

    id: str
    trigger: CompiledTrigger
    effects: tuple
    visibility: str


@dataclass(frozen=True)
class CompiledContentRulesData:
    binding_hash: str
    world: Mapping[str, Any]
    locations: Mapping[str, Mapping[str, Any]]
    routes: Mapping[Tuple[str, str], Mapping[str, Any]]
    characters: Mapping[str, Mapping[str, Any]]
    items: Mapping[str, Mapping[str, Any]]
    declared_flags: Mapping[str, Any]
    rules: Tuple[CompiledRule, ...]
    schedules: Tuple[Mapping[str, Any], ...]
    goals: Tuple[Mapping[str, Any], ...]
    recipes: Mapping[str, Mapping[str, Any]]
    knowledge_rules: Tuple[Mapping[str, Any], ...]
    initial_state: Mapping[str, Any]
    # Schema 3 / engine rules 2 additions. Empty for legacy rules 1 bundles.
    engine_rules_version: int = 1
    lore: Mapping[str, Mapping[str, Any]] = field(default_factory=lambda: MappingProxyType({}))
    interactions: Mapping[str, Mapping[str, Any]] = field(default_factory=lambda: MappingProxyType({}))
    initial_beliefs: Tuple[Mapping[str, Any], ...] = ()
    outcomes: Mapping[str, Mapping[str, Any]] = field(default_factory=lambda: MappingProxyType({}))
    abilities: Tuple[Mapping[str, Any], ...] = ()
    events: Tuple[Mapping[str, Any], ...] = ()
    # Schema 4 / engine rules 3 additions. Empty for rules 1/2 bundles, where
    # these objects stay inert exactly as they were before.
    quests: Tuple[Mapping[str, Any], ...] = ()
    plot_beats: Tuple["CompiledPlotBeat", ...] = ()

    def location_ids(self) -> frozenset[str]:
        return frozenset(self.locations)

    def character_ids(self) -> frozenset[str]:
        return frozenset(self.characters)

    def item_ids(self) -> frozenset[str]:
        return frozenset(self.items)

    def lore_ids(self) -> frozenset[str]:
        return frozenset(self.lore)

    def interaction_ids(self) -> frozenset[str]:
        return frozenset(self.interactions)


# The profile's phase names intentionally map to literal frozen contract values;
# importing SimulationPhase here would create a content -> core dependency.
_PHASE_BY_NAME = {
    "environment": 1,
    "npc_move": 2,
    "item": 3,
    "player_continuous": 4,
}
_CONDITION_TYPES = frozenset(
    {
        "flag_equals",
        "actor_alive",
        "actor_at_location",
        "route_open",
        "item_owner_is",
        "item_has",
    }
)
_EFFECT_TYPES = frozenset(
    {
        "flag_set",
        "route_set_open",
        "npc_action_start",
        "plan_start",
        "item_transfer",
        "item_use",
        "interrupt",
        "emit_event",
        "event_schedule",
    }
)
_FIRE_MODES = frozenset({"once_per_instance", "once_per_source_event"})
# Engine rules 2 extends the closed vocabulary with the restricted MVP
# knowledge/belief/outcome operators. Rules 1 keeps exactly the legacy set.
_CONDITION_TYPES_V2 = frozenset(
    {
        "flag_equals",
        "actor_alive",
        "actor_at_location",
        "route_open",
        "item_owner_is",
        "item_has",
        "knowledge_has",
        "belief_is",
    }
)
_EFFECT_TYPES_V2 = frozenset(
    {
        "flag_set",
        "route_set_open",
        "npc_action_start",
        "plan_start",
        "item_transfer",
        "item_use",
        "interrupt",
        "emit_event",
        "event_schedule",
        "knowledge_reveal",
        "belief_correct",
        "outcome_set",
    }
)
_EVENT_PAYLOAD_KEYS = {
    "content_rule_fired": frozenset({"rule", "occurrence", "tick", "effects_applied"}),
    "route_changed": frozenset({"from", "to", "open", "tick"}),
    "flag_changed": frozenset({"key", "old_value", "new_value", "tick"}),
    "npc_travel_started": frozenset({"npc_id", "from", "to", "expected_end_tick"}),
    "npc_arrived": frozenset({"npc_id", "from", "to"}),
    "npc_wait_started": frozenset({"npc_id", "location", "expected_end_tick"}),
    "npc_wait_completed": frozenset({"npc_id", "location"}),
    "npc_travel_failed": frozenset({"npc_id", "from", "to", "reason"}),
    "item_acquired": frozenset({"item", "from", "to"}),
    "item_take_failed": frozenset({"item", "actor", "reason"}),
    "item_used": frozenset({"item", "actor", "effect"}),
    "item_use_failed": frozenset({"item", "actor", "reason"}),
    "world_interrupt": frozenset({"kind", "message", "tick"}),
    "plan_selected": frozenset(
        {"npc_id", "goal_id", "priority", "source", "generation", "recipe_step", "action", "target", "expected_end_tick"}
    ),
    "plan_failed": frozenset({"npc_id", "goal_id", "generation", "recipe_step", "failure_code"}),
    "plan_achieved": frozenset({"npc_id", "goal_id", "generation"}),
    "plan_blocked": frozenset({"npc_id", "reason"}),
    "player_move_completed": frozenset({"from", "to", "arrival_task", "tick"}),
    "player_action_completed": frozenset({"action_type", "action_kind", "tick"}),
    # Engine rules 2 event vocabulary additions (same payload discipline).
    "player_talk_completed": frozenset({"target_npc", "tick"}),
    "player_observed": frozenset({"interaction", "tick"}),
    "knowledge_revealed": frozenset({"subject", "lore", "tick"}),
    "belief_corrected": frozenset({"npc", "claim_ref", "value", "tick"}),
    "outcome_set": frozenset({"status", "reason", "tick"}),
}
# The event payload vocabulary must stay in lockstep with the frozen model
# constant; a divergence would let emit_event bypass the declared vocabulary.
assert set(_EVENT_PAYLOAD_KEYS) == set(FROZEN_EVENT_TYPES), "event vocabulary drift"

_RULE_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _unsupported(path: str, message: str) -> ContentV2Error:
    return ContentV2Error("CONTENT_UNSUPPORTED_FEATURE", path, message)


def _plain(value: Any) -> Any:
    """Normalize StrictModel/enum values to their canonical JSON-shaped form."""
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    if hasattr(value, "root") and not isinstance(value, Mapping):
        return _plain(value.root)
    if isinstance(value, Mapping):
        return {str(key): _plain(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(child) for child in value]
    return value


def _freeze(value: Any) -> Any:
    """Recursively freeze arbitrary canonical JSON values."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(child) for key, child in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(child) for child in value)
    return value


_MAPPING_MARKER = "__content_v1_mapping__"


def _freeze_tree(value: Any) -> Any:
    """Return an unambiguous, hash-safe tuple tree for condition/effect values."""
    if isinstance(value, Mapping):
        return (_MAPPING_MARKER, tuple((key, _freeze_tree(child)) for key, child in sorted(value.items())))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_tree(child) for child in value)
    return value


def _fields(node: Any, *, path: str) -> dict[str, Any]:
    value = _plain(node)
    if not isinstance(value, Mapping):
        raise _unsupported(path, "expected an object node")
    return dict(value)


def compile_condition(node: Any, *, engine_rules_version: int = 1) -> Any:
    """Compile a supported condition into a frozen ``(operator, args)`` tree."""
    condition_types = _CONDITION_TYPES if engine_rules_version == 1 else _CONDITION_TYPES_V2
    expected_by_type = {
        "flag_equals": {"type", "key", "value"},
        "actor_alive": {"type", "actor"},
        "actor_at_location": {"type", "actor", "location"},
        "route_open": {"type", "from", "to"},
        "item_owner_is": {"type", "item", "owner"},
        "item_has": {"type", "item", "actor"},
        "knowledge_has": {"type", "subject", "lore"},
        "belief_is": {"type", "npc", "claim_ref", "value"},
    }
    node_count = 0

    def compile_node(current: Any, depth: int) -> Any:
        nonlocal node_count
        node_count += 1
        if depth > 8:
            raise ContentV2Error("CONTENT_CONDITION_TOO_DEEP", "condition", "condition depth exceeds 8")
        if node_count > 128:
            raise ContentV2Error("CONTENT_CONDITION_TOO_LARGE", "condition", "condition node count exceeds 128")
        if current is None:
            return ("const", True)
        if isinstance(current, tuple) and current and isinstance(current[0], str):
            return current
        value = _fields(current, path="condition")
        compound_keys = [key for key in ("all", "any", "not") if key in value]
        if compound_keys:
            if len(compound_keys) != 1:
                raise _unsupported("condition", "compound condition operators are mutually exclusive")
            operator = compound_keys[0]
            if set(value) != {operator}:
                raise _unsupported("condition", f"unknown compound fields: {sorted(set(value) - {operator})}")
            if operator in {"all", "any"}:
                children = value[operator]
                if not isinstance(children, (list, tuple)) or not children:
                    raise _unsupported(f"condition.{operator}", "expected a non-empty list")
                return (operator, tuple(compile_node(child, depth + 1) for child in children))
            return ("not", compile_node(value["not"], depth + 1))

        condition_type = value.get("type")
        if condition_type not in condition_types:
            raise _unsupported("condition.type", f"unknown condition type {condition_type!r}")
        expected_fields = expected_by_type[condition_type]
        unknown = set(value) - expected_fields
        if unknown:
            raise _unsupported("condition", f"unknown fields: {sorted(unknown)}")
        args = tuple((key, _freeze_tree(child)) for key, child in sorted(value.items()) if key != "type")
        return (condition_type, args)

    return compile_node(node, 1)


def compile_effect(effect: Any, *, engine_rules_version: int = 1) -> Any:
    """Compile a supported effect into an immutable operator/field tuple."""
    effect_types = _EFFECT_TYPES if engine_rules_version == 1 else _EFFECT_TYPES_V2
    expected_by_type = {
        "flag_set": {"type", "key", "value"},
        "route_set_open": {"type", "from", "to", "open"},
        "npc_action_start": {"type", "actor", "action", "target", "ticks"},
        "plan_start": {"type", "actor", "goal"},
        "item_transfer": {"type", "item", "to"},
        "item_use": {"type", "item", "actor"},
        "interrupt": {"type", "kind", "message"},
        "emit_event": {"type", "event_type", "payload"},
        "event_schedule": {"type", "rule", "tick"},
        "knowledge_reveal": {"type", "lore", "subject"},
        "belief_correct": {"type", "npc", "claim_ref", "value", "evidence"},
        "outcome_set": {"type", "status", "reason"},
    }
    value = _fields(effect, path="effect")
    effect_type = value.get("type")
    if effect_type not in effect_types:
        raise _unsupported("effect.type", f"unknown effect type {effect_type!r}")
    expected_fields = expected_by_type[effect_type]
    unknown = set(value) - expected_fields
    if unknown:
        raise _unsupported("effect", f"unknown fields: {sorted(unknown)}")
    if effect_type == "npc_action_start":
        allowed_npc_actions = {"move", "wait"} if engine_rules_version == 1 else {"move", "wait", "take", "use", "transfer"}
        if value.get("action") not in allowed_npc_actions:
            raise _unsupported("effect.action", f"unknown NPC action {value.get('action')!r}")
    if effect_type == "knowledge_reveal" and value.get("subject") != "player":
        raise _unsupported("effect.subject", "knowledge_reveal only supports the player subject")
    if effect_type == "outcome_set" and value.get("status") not in {"succeeded", "failed"}:
        raise _unsupported("effect.status", f"unknown outcome status {value.get('status')!r}")
    if effect_type == "emit_event":
        event_type = value.get("event_type")
        allowed = _EVENT_PAYLOAD_KEYS.get(event_type)
        payload = value.get("payload", {})
        if allowed is None:
            raise _unsupported("effect.event_type", f"event type {event_type!r} is not in the frozen vocabulary")
        if not isinstance(payload, Mapping) or set(payload) != allowed:
            raise _unsupported(
                "effect.payload",
                f"{event_type!r} payload must have exactly {sorted(allowed)}",
            )
    args = tuple((key, _freeze_tree(child)) for key, child in sorted(value.items()) if key != "type")
    return (effect_type, args)


def _argument_map(node: Any) -> dict[str, Any]:
    return dict(node[1])


def _flag_condition_keys(node: Any) -> tuple[str, ...]:
    operator, args = node
    if operator == "flag_equals":
        return (str(_argument_map(node).get("key")),)
    if operator in {"all", "any"}:
        return tuple(key for child in args for key in _flag_condition_keys(child))
    if operator == "not":
        return _flag_condition_keys(args)
    return ()


def _thaw_tree(value: Any) -> Any:
    if isinstance(value, tuple) and len(value) == 2 and value[0] == _MAPPING_MARKER:
        return {key: _thaw_tree(child) for key, child in value[1]}
    if isinstance(value, tuple):
        return [_thaw_tree(child) for child in value]
    return value


def _raw_effect_args(effect: Any) -> dict[str, Any]:
    return {key: _thaw_tree(value) for key, value in effect[1]}


def build_compiled_rules(
    runtime_bundle: Mapping[str, Any],
    *,
    binding_hash: str,
    engine_rules_version: int = 1,
) -> CompiledContentRulesData:
    """Build a deeply immutable execution model from the canonical runtime bundle."""
    if type(engine_rules_version) is not int or engine_rules_version not in (1, 2, 3):
        # ``type(...) is int`` keeps bools and floats out: True == 1 and 2.0 == 2
        # would otherwise be reinterpreted as a supported version.
        raise _unsupported("engine_rules_version", f"unsupported engine rules version {engine_rules_version!r}")
    if not isinstance(runtime_bundle, Mapping):
        raise ContentV2Error("CONTENT_TYPE_ERROR", "runtime_bundle", "expected a mapping")
    bundle = _plain(runtime_bundle)
    world = bundle.get("world", {})
    locations = {entry["id"]: entry for entry in bundle.get("locations", [])}
    characters = {entry["id"]: entry for entry in bundle.get("characters", [])}
    items = {entry["id"]: entry for entry in bundle.get("items", [])}
    initial_state = bundle.get("initial_state", {})
    declared_flags = initial_state.get("flags", {})
    lore = {entry["id"]: entry for entry in bundle.get("lore", [])}
    interactions = {entry["id"]: entry for entry in bundle.get("interactions", [])}
    initial_beliefs = tuple(bundle.get("initial_beliefs", []))
    outcomes = {entry["id"]: entry for entry in bundle.get("outcomes", [])}
    abilities = tuple(bundle.get("abilities", []))
    events = tuple(bundle.get("events", []))
    declared_claim_refs = {
        str(belief.get("npc_id")): {str(belief.get("claim_ref"))}
        for belief in initial_beliefs
        if isinstance(belief, Mapping)
    }
    for belief in initial_beliefs:
        if isinstance(belief, Mapping):
            npc_id = belief.get("npc_id")
            claim_ref = belief.get("claim_ref")
            if isinstance(npc_id, str) and isinstance(claim_ref, str):
                declared_claim_refs.setdefault(npc_id, set()).add(claim_ref)
    outcome_reasons = {str(entry.get("reason_code")) for entry in outcomes.values()}
    authorized_actions = {"move", "idle"} if engine_rules_version == 1 else {
        "move", "idle", "inspect", "talk", "take", "use"
    }

    directed_routes: dict[tuple[str, str], dict[str, Any]] = {}
    for index, route in enumerate(bundle.get("routes", [])):
        source = route.get("from", route.get("from_"))
        target = route.get("to")
        if not isinstance(source, str) or not isinstance(target, str):
            raise ContentV2Error("CONTENT_TYPE_ERROR", f"routes.{index}", "route endpoints must be strings")
        normalized = dict(route)
        normalized["from"] = source
        normalized["to"] = target
        normalized["bidirectional"] = False
        directed_routes[(source, target)] = normalized
        if route.get("bidirectional") is True and source != target:
            reverse = dict(normalized)
            reverse["from"], reverse["to"] = target, source
            directed_routes[(target, source)] = reverse

    rule_specs: dict[str, Mapping[str, Any]] = {}
    rules: list[CompiledRule] = []
    for index, raw_rule in enumerate(bundle.get("rules", [])):
        path = f"rules.{index}"
        rule_id = raw_rule.get("id")
        if not isinstance(rule_id, str) or not _RULE_ID.fullmatch(rule_id) or rule_id in {"player", "world"}:
            raise _unsupported(f"{path}.id", f"unknown or invalid rule id {rule_id!r}")
        if rule_id in rule_specs:
            raise _unsupported(f"{path}.id", f"duplicate rule id {rule_id!r}")
        rule_specs[rule_id] = raw_rule

    for index, raw_rule in enumerate(bundle.get("rules", [])):
        path = f"rules.{index}"
        rule_id = raw_rule["id"]
        trigger = raw_rule.get("trigger")
        if not isinstance(trigger, Mapping):
            raise _unsupported(f"{path}.trigger", "trigger must be an object")
        trigger_type = trigger.get("type")
        if trigger_type == "on_time_crossed":
            phase_name = trigger.get("phase", "environment")
            phase = _PHASE_BY_NAME.get(phase_name)
            if phase is None:
                raise _unsupported(f"{path}.trigger.phase", f"unknown trigger phase {phase_name!r}")
            compiled_trigger = CompiledTrigger(
                kind=trigger_type,
                due_tick=trigger.get("due_tick"),
                phase=phase,
                action=None,
                actor=None,
                location=None,
            )
        elif trigger_type == "on_action_completed":
            action = trigger.get("action")
            actor = trigger.get("actor")
            if action not in authorized_actions or not isinstance(actor, str):
                raise _unsupported(f"{path}.trigger", "invalid on_action_completed trigger")
            # Player continuous completions use phase 4; NPC move/wait completion
            # is phase 2 and NPC item completion is phase 3, matching the frozen
            # schedule vocabulary.
            if actor == "player":
                phase = 4
            elif action in {"take", "use"}:
                phase = 3
            else:
                phase = 2
            compiled_trigger = CompiledTrigger(
                kind=trigger_type,
                due_tick=None,
                phase=phase,
                action=action,
                actor=actor,
                location=trigger.get("location"),
            )
        else:
            raise _unsupported(f"{path}.trigger.type", f"unknown trigger type {trigger_type!r}")

        fire_policy = raw_rule.get("fire_policy", {})
        fire_mode = fire_policy.get("mode") if isinstance(fire_policy, Mapping) else None
        if fire_mode not in _FIRE_MODES:
            raise _unsupported(f"{path}.fire_policy.mode", f"unknown fire mode {fire_mode!r}")

        condition = compile_condition(raw_rule.get("condition"), engine_rules_version=engine_rules_version)
        for key in _flag_condition_keys(condition):
            if key not in declared_flags:
                raise ContentV2Error("CONTENT_UNDECLARED_FLAG", f"{path}.condition.key", f"flag {key!r} is not declared")
        if engine_rules_version >= 2:
            _check_rules_v2_condition_args(
                condition,
                rule_path=f"{path}.condition",
                characters=characters,
                lore=lore,
                declared_claim_refs=declared_claim_refs,
            )
        effects = []
        for effect_index, raw_effect in enumerate(raw_rule.get("effects", [])):
            compiled_effect = compile_effect(raw_effect, engine_rules_version=engine_rules_version)
            effect_args = _argument_map(compiled_effect)
            if compiled_effect[0] == "flag_set" and effect_args.get("key") not in declared_flags:
                raise ContentV2Error(
                    "CONTENT_UNDECLARED_FLAG",
                    f"{path}.effects.{effect_index}.key",
                    f"flag {effect_args.get('key')!r} is not declared",
                )
            if engine_rules_version >= 2:
                _check_rules_v2_effect_args(
                    compiled_effect[0],
                    effect_args,
                    rule_path=f"{path}.effects.{effect_index}",
                    characters=characters,
                    lore=lore,
                    declared_claim_refs=declared_claim_refs,
                    outcome_reasons=outcome_reasons,
                )
            effects.append(compiled_effect)
        if raw_rule.get("enabled", True) is True:
            rules.append(
                CompiledRule(
                    id=rule_id,
                    priority=int(raw_rule.get("priority", 0)),
                    trigger=compiled_trigger,
                    condition=condition,
                    effects=tuple(effects),
                    fire_mode=fire_mode,
                )
            )

    active_rule_ids = {rule.id for rule in rules}
    for recipe_index, recipe in enumerate(bundle.get("recipes", [])):
        if len(recipe.get("steps", ())) > 16:
            raise ContentV2Error("CONTENT_RECIPE_TOO_LONG", f"recipes.{recipe_index}.steps", "recipe exceeds 16 steps")
    for rule in rules:
        for effect in rule.effects:
            if effect[0] == "event_schedule":
                target_rule = _argument_map(effect).get("rule")
                if target_rule not in active_rule_ids:
                    raise _unsupported(f"rules.{rule.id}.effects", f"unknown scheduled rule id {target_rule!r}")
                target = next(candidate for candidate in rules if candidate.id == target_rule)
                if target.trigger.kind != "on_time_crossed":
                    raise _unsupported(
                        f"rules.{rule.id}.effects",
                        "event_schedule may target only an on_time_crossed rule",
                    )
    if engine_rules_version >= 2:
        for index, interaction in enumerate(bundle.get("interactions", [])):
            if interaction.get("location_id") not in locations:
                raise _unsupported(
                    f"interactions.{index}.location_id",
                    f"interaction references unknown location {interaction.get('location_id')!r}",
                )
            for lore_id in interaction.get("reveals", ()):
                if lore_id not in lore:
                    raise _unsupported(
                        f"interactions.{index}.reveals",
                        f"interaction reveals unknown lore {lore_id!r}",
                    )
        for index, belief in enumerate(initial_beliefs):
            if belief.get("npc_id") not in characters:
                raise _unsupported(
                    f"initial_beliefs.{index}.npc_id",
                    f"initial belief references unknown character {belief.get('npc_id')!r}",
                )

    if engine_rules_version >= 3:
        compiled_quests = _compile_quests(bundle.get("quests", []), locations=locations)
        compiled_plot_beats = _compile_plot_beats(
            bundle.get("plot_beats", []),
            locations=locations,
            characters=characters,
            declared_flags=declared_flags,
            authorized_actions=authorized_actions,
        )
    else:
        # Rules 1/2 keep the pre-rules-3 meaning: these sections are carried in
        # the frozen bundle but never executed.
        compiled_quests = ()
        compiled_plot_beats = ()

    data = CompiledContentRulesData(
        binding_hash=str(binding_hash),
        world=_freeze(world),
        locations=_freeze(locations),
        routes=_freeze(directed_routes),
        characters=_freeze(characters),
        items=_freeze(items),
        declared_flags=_freeze(declared_flags),
        rules=tuple(rules),
        schedules=tuple(_freeze(entry) for entry in bundle.get("schedules", [])),
        goals=tuple(_freeze(entry) for entry in bundle.get("goals", [])),
        recipes=_freeze({entry["id"]: entry for entry in bundle.get("recipes", [])}),
        knowledge_rules=tuple(_freeze(entry) for entry in bundle.get("knowledge_rules", [])),
        initial_state=_freeze(initial_state),
        engine_rules_version=engine_rules_version,
        lore=_freeze(lore),
        interactions=_freeze(interactions),
        initial_beliefs=tuple(_freeze(entry) for entry in initial_beliefs),
        outcomes=_freeze(outcomes),
        abilities=tuple(_freeze(entry) for entry in abilities),
        events=tuple(_freeze(entry) for entry in events),
        quests=compiled_quests,
        plot_beats=compiled_plot_beats,
    )
    return data


_PLOT_BEAT_VISIBILITIES = frozenset({"hidden", "conditional", "revealed"})


def _compile_quests(raw_quests: Any, *, locations: Mapping[str, Any]) -> Tuple[Mapping[str, Any], ...]:
    """Compile declared-order quest steps; unknown objects fail closed."""
    if not isinstance(raw_quests, (list, tuple)):
        raise _unsupported("quests", "quests must be a list")
    compiled: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw_quest in enumerate(raw_quests):
        path = f"quests.{index}"
        quest = _fields(raw_quest, path=path)
        unknown = set(quest) - {"id", "name", "description", "steps"}
        if unknown:
            raise _unsupported(path, f"unknown fields: {sorted(unknown)}")
        quest_id = quest.get("id")
        if not isinstance(quest_id, str) or not _RULE_ID.fullmatch(quest_id):
            raise _unsupported(f"{path}.id", f"invalid quest id {quest_id!r}")
        if quest_id in seen_ids:
            raise _unsupported(f"{path}.id", f"duplicate quest id {quest_id!r}")
        seen_ids.add(quest_id)
        raw_steps = quest.get("steps")
        if not isinstance(raw_steps, (list, tuple)) or not raw_steps:
            raise _unsupported(f"{path}.steps", "quest must declare at least one step")
        steps: list[dict[str, Any]] = []
        step_ids: set[str] = set()
        for step_index, raw_step in enumerate(raw_steps):
            step_path = f"{path}.steps.{step_index}"
            step = _fields(raw_step, path=step_path)
            unknown = set(step) - {"id", "location_id"}
            if unknown:
                raise _unsupported(step_path, f"unknown fields: {sorted(unknown)}")
            step_id = step.get("id")
            if not isinstance(step_id, str) or not _RULE_ID.fullmatch(step_id):
                raise _unsupported(f"{step_path}.id", f"invalid quest step id {step_id!r}")
            if step_id in step_ids:
                raise _unsupported(f"{step_path}.id", f"duplicate quest step id {step_id!r}")
            step_ids.add(step_id)
            location_id = step.get("location_id")
            if location_id not in locations:
                raise _unsupported(f"{step_path}.location_id", f"unknown location {location_id!r}")
            steps.append({"id": step_id, "location_id": location_id})
        compiled.append({"id": quest_id, "name": str(quest.get("name") or ""), "steps": steps})
    return tuple(_freeze(entry) for entry in compiled)


def _compile_plot_beats(
    raw_beats: Any,
    *,
    locations: Mapping[str, Any],
    characters: Mapping[str, Any],
    declared_flags: Mapping[str, Any],
    authorized_actions: set[str],
) -> Tuple[CompiledPlotBeat, ...]:
    """Compile restricted plot beats: closed triggers, declared flags only."""
    if not isinstance(raw_beats, (list, tuple)):
        raise _unsupported("plot_beats", "plot_beats must be a list")
    compiled: list[CompiledPlotBeat] = []
    seen_ids: set[str] = set()
    for index, raw_beat in enumerate(raw_beats):
        path = f"plot_beats.{index}"
        beat = _fields(raw_beat, path=path)
        unknown = set(beat) - {"id", "name", "description", "trigger", "effects", "visibility"}
        if unknown:
            raise _unsupported(path, f"unknown fields: {sorted(unknown)}")
        beat_id = beat.get("id")
        if not isinstance(beat_id, str) or not _RULE_ID.fullmatch(beat_id):
            raise _unsupported(f"{path}.id", f"invalid plot beat id {beat_id!r}")
        if beat_id in seen_ids:
            raise _unsupported(f"{path}.id", f"duplicate plot beat id {beat_id!r}")
        seen_ids.add(beat_id)
        trigger = _compile_plot_beat_trigger(
            beat.get("trigger"),
            path=f"{path}.trigger",
            locations=locations,
            characters=characters,
            authorized_actions=authorized_actions,
        )
        raw_effects = beat.get("effects")
        if not isinstance(raw_effects, (list, tuple)) or not raw_effects:
            raise _unsupported(f"{path}.effects", "plot beat must declare at least one effect")
        effects = []
        for effect_index, raw_effect in enumerate(raw_effects):
            effect = compile_effect(raw_effect, engine_rules_version=3)
            if effect[0] != "flag_set":
                raise _unsupported(
                    f"{path}.effects.{effect_index}",
                    "plot beats may only set declared flags",
                )
            flag_key = dict(effect[1]).get("key")
            if flag_key not in declared_flags:
                raise _unsupported(
                    f"{path}.effects.{effect_index}.key",
                    f"flag {flag_key!r} is not declared",
                )
            effects.append(effect)
        visibility = beat.get("visibility", "conditional")
        if visibility not in _PLOT_BEAT_VISIBILITIES:
            raise _unsupported(f"{path}.visibility", f"unknown plot beat visibility {visibility!r}")
        compiled.append(
            CompiledPlotBeat(
                id=beat_id,
                trigger=trigger,
                effects=tuple(effects),
                visibility=visibility,
            )
        )
    return tuple(compiled)


def _compile_plot_beat_trigger(
    raw_trigger: Any,
    *,
    path: str,
    locations: Mapping[str, Any],
    characters: Mapping[str, Any],
    authorized_actions: set[str],
) -> CompiledTrigger:
    """Compile one restricted plot-beat trigger; never guess a phase."""
    trigger = _fields(raw_trigger, path=path)
    trigger_type = trigger.get("type")
    if trigger_type == "on_time_crossed":
        unknown = set(trigger) - {"type", "due_tick", "phase"}
        if unknown:
            raise _unsupported(path, f"unknown fields: {sorted(unknown)}")
        due_tick = trigger.get("due_tick")
        if isinstance(due_tick, bool) or not isinstance(due_tick, int) or due_tick < 1:
            raise _unsupported(f"{path}.due_tick", "due_tick must be an integer >= 1")
        phase_name = trigger.get("phase", "environment")
        phase = _PHASE_BY_NAME.get(phase_name)
        if phase is None:
            raise _unsupported(f"{path}.phase", f"unknown trigger phase {phase_name!r}")
        return CompiledTrigger(
            kind="on_time_crossed",
            due_tick=due_tick,
            phase=phase,
            action=None,
            actor=None,
            location=None,
        )
    if trigger_type == "on_action_completed":
        unknown = set(trigger) - {"type", "action", "actor", "location"}
        if unknown:
            raise _unsupported(path, f"unknown fields: {sorted(unknown)}")
        action = trigger.get("action")
        actor = trigger.get("actor")
        if action not in authorized_actions or not isinstance(actor, str):
            raise _unsupported(path, "invalid on_action_completed trigger")
        if actor != "player" and actor not in characters:
            raise _unsupported(f"{path}.actor", f"unknown actor {actor!r}")
        location = trigger.get("location")
        if location is not None and location not in locations:
            raise _unsupported(f"{path}.location", f"unknown location {location!r}")
        if actor == "player":
            phase = 4
        elif action in {"take", "use"}:
            phase = 3
        else:
            phase = 2
        return CompiledTrigger(
            kind="on_action_completed",
            due_tick=None,
            phase=phase,
            action=action,
            actor=actor,
            location=location,
        )
    raise _unsupported(f"{path}.type", f"unknown trigger type {trigger_type!r}")


def _check_rules_v2_condition_args(
    condition: Any,
    *,
    rule_path: str,
    characters: Mapping[str, Any],
    lore: Mapping[str, Any],
    declared_claim_refs: Mapping[str, set[str]],
) -> None:
    """Fail closed on rules 2 condition arguments outside the declared set."""

    def walk(node: Any) -> None:
        operator, args = node
        if operator == "const":
            return
        if operator in {"all", "any"}:
            for child in args:
                walk(child)
            return
        if operator == "not":
            walk(args)
            return
        arg_map = dict(args)
        if operator == "knowledge_has":
            subject = arg_map.get("subject")
            if subject != "player" and subject not in characters:
                raise _unsupported(f"{rule_path}.subject", f"unknown knowledge subject {subject!r}")
            if arg_map.get("lore") not in lore:
                raise _unsupported(f"{rule_path}.lore", f"unknown lore {arg_map.get('lore')!r}")
        elif operator == "belief_is":
            npc = arg_map.get("npc")
            if npc not in characters:
                raise _unsupported(f"{rule_path}.npc", f"unknown npc {npc!r}")
            if arg_map.get("claim_ref") not in declared_claim_refs.get(npc, set()):
                raise _unsupported(f"{rule_path}.claim_ref", f"claim ref {arg_map.get('claim_ref')!r} is not declared")

    walk(condition)


def _check_rules_v2_effect_args(
    effect_type: str,
    arg_map: Mapping[str, Any],
    *,
    rule_path: str,
    characters: Mapping[str, Any],
    lore: Mapping[str, Any],
    declared_claim_refs: Mapping[str, set[str]],
    outcome_reasons: set[str],
) -> None:
    """Fail closed on rules 2 effect arguments outside the declared set."""
    if effect_type == "knowledge_reveal":
        if arg_map.get("lore") not in lore:
            raise _unsupported(f"{rule_path}.lore", f"unknown lore {arg_map.get('lore')!r}")
    elif effect_type == "belief_correct":
        npc = arg_map.get("npc")
        if npc not in characters:
            raise _unsupported(f"{rule_path}.npc", f"unknown npc {npc!r}")
        if arg_map.get("claim_ref") not in declared_claim_refs.get(npc, set()):
            raise _unsupported(f"{rule_path}.claim_ref", f"claim ref {arg_map.get('claim_ref')!r} is not declared")
        if arg_map.get("evidence") not in lore:
            raise _unsupported(f"{rule_path}.evidence", f"unknown evidence lore {arg_map.get('evidence')!r}")
    elif effect_type == "outcome_set":
        if arg_map.get("reason") not in outcome_reasons:
            raise _unsupported(f"{rule_path}.reason", f"outcome reason {arg_map.get('reason')!r} is not declared")


__all__ = [
    "ItemInstanceState",
    "PlanStatus",
    "CurrentPlanState",
    "CompiledTrigger",
    "CompiledRule",
    "CompiledPlotBeat",
    "CompiledContentRulesData",
    "build_compiled_rules",
    "compile_condition",
    "compile_effect",
]
