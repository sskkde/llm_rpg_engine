"""Phase 2: reference and permission checks for LLM proposals.

This module turns a *validated contract* (``contract_version=2`` DTO) into a
:class:`AuthorizedAction`, or rejects it with a restricted-audit detail code.

Hard rules it enforces:

* A model may only reference stable IDs that this turn's context supplied. The
  engine never trusts a string that merely *looks* like an identifier. Rules 3
  adds one narrow exception: a human-readable name copied from the offered
  surface is canonicalised back to the one offered id it names, and only when
  exactly one candidate matches; it can never widen that surface.
* Identity namespaces are explicit: a session-state NPC id, an NPC template code
  and a location code are different kinds and are resolved by different lookups.
  They are never conflated by string similarity.
* The player's production actions carry an explicit ``PlayerPerspective`` built
  from this session's committed state, so a hidden/undiscovered location cannot
  be reached merely because the model guessed its id.
* Targets must exist, belong to this world/session, be present and alive, and be
  visible/interactive. Visibility is decided by the engine; the model cannot
  promote a private result into a public fact.
* Event and recommended-action references are bound to this turn; a reference id
  is not itself an execution grant.

The module produces pure data: it never writes to the database and never commits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from ..models.action_contract import (
    NPCActionV2,
    NPC_ACTION_ALIASES,
    PlayerIntentV2,
    PlayerIntentV3,
    SceneEventV2,
    WorldTickV2,
)
from ..models.perspectives import PlayerPerspective
from ..models.states import CanonicalState
from ..rules.action_schema import (
    ActionPermission,
    ActorRole,
    TimePolicy,
    normalize_production_action_type,
    resolve_production_permission,
)
from ..storage.models import LocationModel, NPCTemplateModel, SessionNPCStateModel
from ..storage.repositories import (
    LocationRepository,
    NPCTemplateRepository,
    SessionNPCStateRepository,
)
from .action_reason import ActionDetailCode, ActionReasonCode, public_reason_for_detail

#: Location tags / types that mark a place as concealed. A concealed place is
#: only reachable once the engine recorded a persistent discovery marker for it.
CONCEALED_LOCATION_TAGS = frozenset({"hidden", "secret", "concealed", "locked", "forbidden"})
CONCEALED_LOCATION_TYPES = frozenset({"hidden", "secret", "concealed"})

#: NPC status flags that make an NPC unavailable as a target.
UNAVAILABLE_NPC_STATUSES = frozenset({"dead", "missing", "gone", "removed"})


@dataclass(frozen=True)
class AuthorizedAction:
    """A pure-data, engine-checked authorization result.

    Carrying the resolved references here is what lets the resolution layer stop
    looking at model text: everything below has already been checked against the
    committed state and the current session.
    """

    actor_id: str
    actor_role: ActorRole
    action_type: str
    handler: str
    time_policy: TimePolicy
    # Resolved references
    target_location_id: Optional[str] = None
    target_location_code: Optional[str] = None
    target_npc_id: Optional[str] = None
    target_npc_template_id: Optional[str] = None
    target_npc_name: Optional[str] = None
    # Rules 2 structured actions: item id for take/use, interaction id for
    # inspect, or evidence lore id for a targeted talk presentation.
    target_ref: Optional[str] = None
    # Canonical content character code, consumed only by the content kernel.
    target_actor_code: Optional[str] = None
    wait_minutes: Optional[int] = None
    topic: Optional[str] = None
    utterance: Optional[str] = None
    visible_to_player: bool = True
    used_memory_ids: Tuple[str, ...] = ()
    referenced_event_ids: Tuple[str, ...] = ()
    recommended_actions: Tuple[str, ...] = ()
    display_hint: Optional[str] = None
    summary: Optional[str] = None
    visible_motivation: Optional[str] = None
    # Provenance for restricted audit (never returned to clients)
    provenance: Tuple[ActionDetailCode, ...] = ()
    permission: Optional[ActionPermission] = None

    @property
    def has_physical_effect(self) -> bool:
        """Whether this action can change authoritative state.

        Only the movement handler changes state in this phase; every other
        authorized action is speech, observation or waiting.
        """
        return self.handler == "player_move"


@dataclass(frozen=True)
class AuthorizationOutcome:
    """Outcome of authorizing one proposal."""

    action: Optional[AuthorizedAction] = None
    detail_code: Optional[ActionDetailCode] = None
    detail_message: str = ""

    @property
    def authorized(self) -> bool:
        """Whether an :class:`AuthorizedAction` was produced."""
        return self.action is not None

    @property
    def public_reason(self) -> Optional[ActionReasonCode]:
        """The coarse, non-disclosing public reason code (``None`` if authorized)."""
        if self.authorized:
            return None
        return public_reason_for_detail(self.detail_code) or ActionReasonCode.INVALID_PARAMS


def _reject(detail: ActionDetailCode, message: str = "") -> AuthorizationOutcome:
    return AuthorizationOutcome(detail_code=detail, detail_message=message)


@dataclass(frozen=True)
class AuthorizationContext:
    """Everything the authorizer may read. Built once per turn from committed state."""

    db: Session
    session_id: str
    world_id: str
    turn_no: int
    canonical_state: CanonicalState
    current_location_id: Optional[str] = None
    #: Session-state NPC ids the model was offered for this turn's context.
    visible_npc_ids: FrozenSet[str] = field(default_factory=frozenset)
    #: Memory ids actually supplied to this NPC decision (``None`` = none supplied).
    available_memory_ids: Optional[FrozenSet[str]] = None
    #: Engine event ids this turn may be referenced by world/scene proposals.
    allowed_event_ids: FrozenSet[str] = field(default_factory=frozenset)
    #: The engine's legal recommended actions for this turn.
    legal_recommended_actions: Tuple[str, ...] = ()
    # Rules 2 content authorization surface. Populated only for content_v1
    # sessions with engine rules >= 2; legacy profiles keep the old vocabulary.
    content_engine_rules_version: int = 1
    content_current_location_code: Optional[str] = None
    content_item_instances: Any = field(default_factory=dict)
    content_item_definitions: Any = field(default_factory=dict)
    content_interactions: Any = field(default_factory=dict)
    content_player_knowledge: FrozenSet[str] = field(default_factory=frozenset)
    content_lore_names: Any = field(default_factory=dict)
    content_location_names: Any = field(default_factory=dict)
    #: The player's literal text for this turn. Rules 3 may use it to recover the
    #: one offered target the player named in words; it never invents an id or
    #: widens the offered surface.
    player_input: str = ""


# ---------------------------------------------------------------------------
# Canonical keys and identity mapping
# ---------------------------------------------------------------------------


def location_canonical_key(location: LocationModel) -> str:
    """The key this location uses inside ``CanonicalState.location_states``."""
    return location.code or location.id


def npc_canonical_key(npc_template: Any) -> str:
    """The key this NPC uses inside ``CanonicalState.npc_states``."""
    return getattr(npc_template, "code", None) or npc_template.id


def public_map_location_keys(ctx: AuthorizationContext) -> FrozenSet[str]:
    """Keys of this world's *open* map locations.

    The compatibility rule for player movement is: the current location, the
    existing public map and persistent discovery markers are reachable; only a
    concealed location needs a discovery marker of its own. "Public/concealed" is
    decided by the location's own data (tags, type, declared discovery rules), never
    by model text, so a model can neither widen nor narrow the open map.
    """
    keys: set[str] = set()
    for location in LocationRepository(ctx.db).get_by_world(ctx.world_id):
        if _location_is_concealed(location):
            continue
        keys.add(location.id)
        canonical_key = location_canonical_key(location)
        if canonical_key:
            keys.add(canonical_key)
    return frozenset(keys)


def build_player_perspective(ctx: AuthorizationContext) -> PlayerPerspective:
    """Build the explicit player perspective for this session.

    ``discovered_locations`` is the union of the current location, this world's
    existing public map, the canonical ``LocationState.known_to_player`` markers and
    the persistent ``discovered_<key>`` player flags. Those are the only discovery
    sources; no new discovery DSL is introduced, and a concealed location stays
    absent until the engine records one of those markers for it.
    """
    discovered: List[str] = []
    if ctx.current_location_id:
        discovered.append(ctx.current_location_id)

    discovered.extend(public_map_location_keys(ctx))

    for key, loc_state in (ctx.canonical_state.location_states or {}).items():
        if getattr(loc_state, "known_to_player", False):
            discovered.append(key)
            if getattr(loc_state, "location_id", None):
                discovered.append(loc_state.location_id)

    flags = getattr(ctx.canonical_state.player_state, "flags", None) or {}
    for flag_key, flag_value in flags.items():
        if flag_value and flag_key.startswith("discovered_"):
            discovered.append(flag_key[len("discovered_"):])

    return PlayerPerspective(
        perspective_id=f"player:{ctx.session_id}",
        owner_id="player",
        discovered_locations=sorted(set(discovered)),
    )


def _discovered_keys(ctx: AuthorizationContext) -> FrozenSet[str]:
    return frozenset(build_player_perspective(ctx).discovered_locations)


def _location_is_concealed(location: LocationModel) -> bool:
    tags = {str(tag).lower() for tag in (location.tags or [])}
    if tags & CONCEALED_LOCATION_TAGS:
        return True
    location_type = (location.location_type or "").lower()
    if location_type in CONCEALED_LOCATION_TYPES:
        return True
    # A location that declares discovery rules is not part of the open map.
    return bool(location.discovery_rules_json)


def location_is_reachable(
    ctx: AuthorizationContext,
    location: LocationModel,
) -> Tuple[bool, Optional[ActionDetailCode]]:
    """Whether the player may select this location, and why not when they may not.

    Compatibility rule (plan section 3.3): the current location, the existing
    public map and persistent discovery markers are reachable; a concealed
    location is not reachable until the engine has recorded a discovery marker
    for it.
    """
    canonical_key = location_canonical_key(location)
    if ctx.current_location_id and ctx.current_location_id in (location.id, canonical_key):
        return True, None

    discovered = _discovered_keys(ctx)
    if location.id in discovered or canonical_key in discovered:
        return True, None

    if _location_is_concealed(location):
        return False, ActionDetailCode.LOCATION_NOT_DISCOVERED

    return True, None


def resolve_location_reference(
    ctx: AuthorizationContext,
    reference: str,
) -> Tuple[Optional[LocationModel], Optional[ActionDetailCode]]:
    """Resolve a location id-or-code inside this session's world.

    The reference is never matched by string similarity: an id is looked up as an
    id, a code as a code, and a world mismatch is reported as such.
    """
    if not reference:
        return None, ActionDetailCode.ENTITY_NOT_FOUND

    location_repo = LocationRepository(ctx.db)
    by_id = location_repo.get_by_id(reference)
    if by_id is not None:
        if by_id.world_id != ctx.world_id:
            return None, ActionDetailCode.ENTITY_WRONG_WORLD
        return by_id, None

    by_code = location_repo.get_by_code(ctx.world_id, reference)
    if by_code is not None:
        return by_code, None

    # The reference may be a code that exists in another world: report the world
    # mismatch explicitly rather than pretending the entity does not exist.
    for other in ctx.db.query(LocationModel).filter(LocationModel.code == reference).all():
        if other.world_id != ctx.world_id:
            return None, ActionDetailCode.ENTITY_WRONG_WORLD

    return None, ActionDetailCode.ENTITY_NOT_FOUND


def resolve_npc_reference(
    ctx: AuthorizationContext,
    reference: str,
) -> Tuple[Optional[SessionNPCStateModel], Optional[ActionDetailCode]]:
    """Resolve an NPC reference in the session-state id namespace.

    Only session-state ids are accepted here. An NPC template code is a different
    namespace and must go through :func:`resolve_npc_template_reference`; mixing
    the two would let a model address an NPC that is not in this session.
    """
    if not reference:
        return None, ActionDetailCode.ENTITY_NOT_FOUND

    npc_state_repo = SessionNPCStateRepository(ctx.db)
    row = npc_state_repo.get_by_id(reference)
    if row is None:
        return None, ActionDetailCode.ENTITY_NOT_FOUND
    if row.session_id != ctx.session_id:
        return None, ActionDetailCode.ENTITY_WRONG_SESSION
    return row, None


def resolve_npc_template_reference(
    ctx: AuthorizationContext,
    reference: str,
) -> Tuple[Optional[SessionNPCStateModel], Optional[ActionDetailCode]]:
    """Resolve an NPC template code/id to this session's NPC state row."""
    if not reference:
        return None, ActionDetailCode.ENTITY_NOT_FOUND

    template_repo = NPCTemplateRepository(ctx.db)
    template = template_repo.get_by_id(reference)
    if template is None:
        template = template_repo.get_by_code(ctx.world_id, reference)
    if template is None:
        return None, ActionDetailCode.ENTITY_NOT_FOUND
    if template.world_id != ctx.world_id:
        return None, ActionDetailCode.ENTITY_WRONG_WORLD

    row = SessionNPCStateRepository(ctx.db).get_by_session_and_npc(
        ctx.session_id, template.id
    )
    if row is None:
        return None, ActionDetailCode.ENTITY_WRONG_SESSION
    return row, None


def npc_is_available(
    ctx: AuthorizationContext,
    npc_state: SessionNPCStateModel,
) -> Tuple[bool, Optional[ActionDetailCode]]:
    """Whether an NPC state row may act or be addressed in this turn."""
    if npc_state.session_id != ctx.session_id:
        return False, ActionDetailCode.ENTITY_WRONG_SESSION

    status_flags = npc_state.status_flags or {}
    status = str(status_flags.get("status", "alive")).lower()
    if status in UNAVAILABLE_NPC_STATUSES:
        return False, ActionDetailCode.ENTITY_NOT_ALIVE

    return True, None


def npc_is_visible_to_player(
    ctx: AuthorizationContext,
    npc_state: SessionNPCStateModel,
) -> Tuple[bool, Optional[ActionDetailCode]]:
    """Whether the player may address this NPC: same scene, alive, engine-visible."""
    available, detail = npc_is_available(ctx, npc_state)
    if not available:
        return False, detail

    if not ctx.current_location_id or npc_state.current_location_id != ctx.current_location_id:
        return False, ActionDetailCode.ENTITY_NOT_PRESENT

    if npc_state.id not in ctx.visible_npc_ids:
        # Present in the session but not offered as visible this turn: the engine
        # decides visibility, so the reference is refused rather than promoted.
        return False, ActionDetailCode.ENTITY_NOT_VISIBLE

    return True, None


def resolve_npc_by_name(
    ctx: AuthorizationContext,
    name: str,
) -> Tuple[Optional[SessionNPCStateModel], Optional[ActionDetailCode]]:
    """Deterministically resolve a player-written NPC name within this session.

    Duplicate names are **not** resolved arbitrarily: an ambiguous name returns
    ``ENTITY_NOT_VISIBLE`` so the caller can ask the player to be specific instead
    of silently picking the first match.
    """
    needle = (name or "").strip()
    if not needle:
        return None, ActionDetailCode.ENTITY_NOT_FOUND

    template_repo = NPCTemplateRepository(ctx.db)
    matches: List[SessionNPCStateModel] = []
    for row in SessionNPCStateRepository(ctx.db).get_by_session(ctx.session_id):
        template = template_repo.get_by_id(row.npc_template_id)
        if template is None:
            continue
        candidates = {template.name, template.code}
        if needle in {str(candidate) for candidate in candidates if candidate}:
            matches.append(row)

    if not matches:
        return None, ActionDetailCode.ENTITY_NOT_FOUND
    if len(matches) > 1:
        return None, ActionDetailCode.ENTITY_NOT_VISIBLE
    return matches[0], None


def _unique_offered_reference(reference: Any, candidates: Dict[str, str]) -> Optional[str]:
    """Map a model-supplied name to the one offered id it names.

    Rules 3 offers both ids and human-readable names. A model that copies the
    name (or a unique fragment of it) into an id field has still chosen one of
    the offered targets, so the server resolves it deterministically. An empty,
    ambiguous or absent fragment returns ``None``; an invented target still
    fails, because only ``candidates`` is considered.
    """
    if not isinstance(reference, str):
        return None
    needle = reference.strip()
    if not needle:
        return None
    exact = [target_id for target_id, name in candidates.items() if name == needle]
    if len(exact) == 1:
        return exact[0]
    if len(needle) < 2:
        return None
    partial = [target_id for target_id, name in candidates.items() if needle in name]
    if len(partial) == 1:
        return partial[0]
    return None


def _unique_input_reference(text: str, candidates: Dict[str, str]) -> Optional[str]:
    """Resolve a target the player literally named in the turn's text.

    Only the offered candidates are considered, and only a unique longest
    fragment of at least two characters counts. A tie is ambiguous and resolves
    to nothing, so the caller keeps its normal refusal instead of guessing.
    """
    if not isinstance(text, str):
        return None
    haystack = text.strip()
    if not haystack:
        return None
    scored: List[Tuple[int, str]] = []
    for target_id, name in candidates.items():
        if not isinstance(name, str) or len(name) < 2:
            continue
        best = 0
        for length in range(len(name), 1, -1):
            if any(
                name[start:start + length] in haystack
                for start in range(len(name) - length + 1)
            ):
                best = length
                break
        if best:
            scored.append((best, target_id))
    if not scored:
        return None
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


def _content_item_candidates(ctx: AuthorizationContext, action_type: str) -> Dict[str, str]:
    """Ids and names the turn offered for one item action (rules 3 only)."""
    definitions = ctx.content_item_definitions or {}
    instances = ctx.content_item_instances or {}
    if not isinstance(definitions, dict) or not isinstance(instances, dict):
        return {}
    candidates: Dict[str, str] = {}
    for item_id, definition in definitions.items():
        if not isinstance(item_id, str) or not isinstance(definition, dict):
            continue
        instance = instances.get(item_id)
        if instance is None:
            continue
        owner_type = getattr(instance, "owner_type", None)
        owner_ref = getattr(instance, "owner_ref", None)
        if action_type == "take":
            if definition.get("player_can_take", True) is not True:
                continue
            if owner_type != "location" or owner_ref != ctx.content_current_location_code:
                continue
        else:
            if definition.get("player_can_use", False) is not True:
                continue
            if (owner_type, owner_ref) != ("player", "player"):
                continue
        name = definition.get("name")
        if isinstance(name, str) and name.strip():
            candidates[item_id] = name
    return candidates


def _content_interaction_candidates(ctx: AuthorizationContext) -> Dict[str, str]:
    """Ids and names of the interactions offered at the current location."""
    interactions = ctx.content_interactions or {}
    if not isinstance(interactions, dict):
        return {}
    candidates: Dict[str, str] = {}
    for interaction_id, interaction in interactions.items():
        if not isinstance(interaction_id, str) or not isinstance(interaction, dict):
            continue
        if interaction.get("location_id") != ctx.content_current_location_code:
            continue
        if interaction.get("action") not in {"observe", "inspect"}:
            continue
        name = interaction.get("name")
        if isinstance(name, str) and name.strip():
            candidates[interaction_id] = name
    return candidates


def _visible_npc_name_candidates(ctx: AuthorizationContext) -> Dict[str, str]:
    """Ids and names of the NPCs the engine offered as visible this turn."""
    templates = NPCTemplateRepository(ctx.db)
    candidates: Dict[str, str] = {}
    for row in SessionNPCStateRepository(ctx.db).get_by_session(ctx.session_id):
        if row.id not in ctx.visible_npc_ids:
            continue
        template = templates.get_by_id(row.npc_template_id)
        name = getattr(template, "name", None)
        if isinstance(name, str) and name.strip():
            candidates[row.id] = name
    return candidates


#: Cues that a player is asking to speak to someone (or present something),
#: even when the model mislabelled the sentence as a targetless move.
_TALK_RECOVERY_CUES = ("出示", "告诉", "请她", "请他", "求助", "协助", "交谈", "说明", "解释")
#: A concrete move is only reinterpreted as talk when the player's sentence is
#: an unambiguous presentation/request to exactly one visible NPC. Destination
#: names and negated/forged evidence keep the model's move intact.
_STRONG_TALK_CUES = ("当面出示", "出示给", "请她协助", "向她出示", "向他出示", "告诉她")
_UNSAFE_EVIDENCE_CUES = ("不出示", "不要出示", "别出示", "伪造", "假的", "冒充")


def _talk_recovery_intent(
    text: str,
    npc_names: Dict[str, str],
    lore_names: Dict[str, str],
    known_lore: FrozenSet[str],
) -> Optional[PlayerIntentV3]:
    """Build one talk intent from the player's own words, or nothing.

    This is only consulted when the model produced a *targetless* move (a
    zero-time clarification). It never overrides a concrete action, and it still
    goes through the normal authorization chain: only an offered visible NPC and
    a learned lore id can be selected.
    """
    if not isinstance(text, str) or not any(cue in text for cue in _TALK_RECOVERY_CUES):
        return None
    npc_id = _unique_input_reference(text, npc_names)
    if npc_id is None:
        return None
    evidence_lore_id = None
    if (
        ("证据" in text or "出示" in text)
        and not any(cue in text for cue in _UNSAFE_EVIDENCE_CUES)
    ):
        available = {
            lore_id: name
            for lore_id, name in lore_names.items()
            if lore_id in (known_lore or frozenset())
        }
        evidence_lore_id = _unique_input_reference(text, available)
    try:
        return PlayerIntentV3.model_validate({
            "contract_version": 3,
            "intent": {
                "action_type": "talk",
                "target_npc_id": npc_id,
                "evidence_lore_id": evidence_lore_id,
                "topic": None,
            },
        })
    except ValueError:
        return None


def recover_talk_intent_from_text(
    ctx: AuthorizationContext,
    text: str,
    *,
    allow_concrete_move: bool = False,
) -> Optional[PlayerIntentV3]:
    """Rules-3 recovery for an explicit talk the model read as a move.

    ``allow_concrete_move`` is set only when the model produced a concrete move
    (not a targetless clarification). In that case the sentence must contain a
    strong evidence-presentation cue, must not name a destination, and must not
    negate or forge the evidence; otherwise the model's move is kept.
    """
    if ctx.content_engine_rules_version < 3:
        return None
    if allow_concrete_move:
        if not any(cue in text for cue in _STRONG_TALK_CUES):
            return None
        if any(cue in text for cue in _UNSAFE_EVIDENCE_CUES):
            return None
        location_names = (
            ctx.content_location_names
            if isinstance(ctx.content_location_names, dict)
            else {}
        )
        if any(
            isinstance(name, str) and name and name in text
            for name in location_names.values()
        ):
            return None
    lore_names = ctx.content_lore_names if isinstance(ctx.content_lore_names, dict) else {}
    return _talk_recovery_intent(
        text,
        _visible_npc_name_candidates(ctx),
        lore_names,
        ctx.content_player_knowledge or frozenset(),
    )


# ---------------------------------------------------------------------------
# Authorization entry points
# ---------------------------------------------------------------------------


def _authorize_actor_action(
    ctx: AuthorizationContext,
    role: ActorRole,
    action_type: str,
    *,
    actor_id: str,
) -> Tuple[Optional[ActionPermission], Optional[AuthorizationOutcome]]:
    """Shared gate: the (role, action) pair must have a production grant."""
    permission = resolve_production_permission(role, action_type)
    if permission is None:
        return None, _reject(
            ActionDetailCode.ACTION_NOT_AUTHORIZED,
            f"no production grant for role={role.value} action={action_type!r}",
        )
    return permission, None


def authorize_player_intent(
    ctx: AuthorizationContext,
    contract: "PlayerIntentV2 | PlayerIntentV3",
) -> AuthorizationOutcome:
    """Authorize a production player intent."""
    intent = contract.intent
    raw_action_type = intent.action_type

    if isinstance(contract, PlayerIntentV3) and ctx.content_engine_rules_version < 2:
        return _reject(
            ActionDetailCode.ACTION_NOT_AUTHORIZED,
            "contract v3 requires content engine rules version 2 or later",
        )

    rules_v2_takeover = None
    if raw_action_type in {"take", "use", "wait"}:
        # Rules 2 structured actions bypass the global grant table: they are
        # authorized only for engine rules >= 2 sessions, against the version's
        # own item/interaction declarations. Contract 2 worlds are unchanged.
        rules_v2_takeover = _authorize_rules_v2_player_action(ctx, intent)
        if rules_v2_takeover is not None:
            return rules_v2_takeover

    action_type = normalize_production_action_type(raw_action_type)

    permission, rejection = _authorize_actor_action(
        ctx, ActorRole.player, action_type, actor_id="player"
    )
    if rejection is not None:
        return rejection
    assert permission is not None

    if action_type == "move":
        reference = getattr(intent, "target_location_id", None)
        if reference is None:
            # A move without a target is an explicit ambiguity, handled by the
            # caller as a zero-time clarification rather than a rejection.
            return _reject(
                ActionDetailCode.MISSING_TARGET,
                "move intent without a target location",
            )
        location, detail = resolve_location_reference(ctx, reference)
        if location is None:
            return _reject(detail or ActionDetailCode.ENTITY_NOT_FOUND, reference)
        reachable, detail = location_is_reachable(ctx, location)
        if not reachable:
            return _reject(detail or ActionDetailCode.LOCATION_NOT_DISCOVERED, reference)
        return AuthorizationOutcome(action=AuthorizedAction(
            actor_id="player",
            actor_role=ActorRole.player,
            action_type=action_type,
            handler=permission.handler,
            time_policy=permission.time_policy,
            target_location_id=location.id,
            target_location_code=location_canonical_key(location),
            provenance=(ActionDetailCode.DOMAIN_RULE_BLOCKED,),
            permission=permission,
        ))

    if action_type == "talk":
        reference = getattr(intent, "target_npc_id", None)
        topic = getattr(intent, "topic", None)
        if reference is None and not isinstance(contract, PlayerIntentV3):
            # An untargeted v2 talk is only an attempt facing the current scene.
            return AuthorizationOutcome(action=AuthorizedAction(
                actor_id="player",
                actor_role=ActorRole.player,
                action_type=action_type,
                handler=permission.handler,
                time_policy=permission.time_policy,
                topic=topic,
                permission=permission,
            ))
        row = None
        detail = ActionDetailCode.ENTITY_NOT_FOUND
        if isinstance(reference, str) and reference:
            row, detail = resolve_npc_reference(ctx, reference)
        if (
            row is None
            and ctx.content_engine_rules_version >= 3
            and detail == ActionDetailCode.ENTITY_NOT_FOUND
        ):
            # Rules 3: the model may have copied the offered name (or a unique
            # fragment of it) into the id field. Resolve only within the visible
            # NPCs this turn actually offered.
            candidates = _visible_npc_name_candidates(ctx)
            resolved = _unique_offered_reference(reference, candidates)
            if resolved is None and not reference:
                resolved = _unique_input_reference(ctx.player_input, candidates)
            if resolved is not None:
                row, detail = resolve_npc_reference(ctx, resolved)
        if row is None:
            if reference is None:
                return _reject(ActionDetailCode.MISSING_TARGET, "v3 talk requires a target NPC")
            return _reject(detail or ActionDetailCode.ENTITY_NOT_FOUND, reference)
        visible, detail = npc_is_visible_to_player(ctx, row)
        if not visible:
            return _reject(detail or ActionDetailCode.ENTITY_NOT_VISIBLE, reference)

        target_actor_code = None
        evidence_lore_id = None
        if isinstance(contract, PlayerIntentV3):
            evidence_lore_id = getattr(intent, "evidence_lore_id", None)
            known_lore = ctx.content_player_knowledge or frozenset()
            if (
                evidence_lore_id is not None
                and evidence_lore_id not in known_lore
                and ctx.content_engine_rules_version >= 3
                and isinstance(ctx.content_lore_names, dict)
            ):
                # Rules 3: the model may copy the offered lore name instead of
                # the id. Only learned lore is a candidate, so this cannot
                # disclose or present evidence the player does not hold.
                candidates = {
                    lore_id: name
                    for lore_id, name in ctx.content_lore_names.items()
                    if lore_id in known_lore
                }
                resolved = _unique_offered_reference(evidence_lore_id, candidates)
                if resolved is None and not evidence_lore_id:
                    resolved = _unique_input_reference(ctx.player_input, candidates)
                if resolved is not None:
                    evidence_lore_id = resolved
            if evidence_lore_id is not None and evidence_lore_id not in known_lore:
                return _reject(
                    ActionDetailCode.ENTITY_NOT_VISIBLE,
                    f"player has not learned evidence {evidence_lore_id!r}",
                )
            template = ctx.db.get(NPCTemplateModel, row.npc_template_id)
            if template is None or not isinstance(template.code, str) or not template.code:
                return _reject(ActionDetailCode.ENTITY_NOT_FOUND, reference)
            target_actor_code = template.code

        return AuthorizationOutcome(action=AuthorizedAction(
            actor_id="player",
            actor_role=ActorRole.player,
            action_type=action_type,
            handler=permission.handler,
            time_policy=permission.time_policy,
            target_npc_id=row.id,
            target_npc_template_id=row.npc_template_id,
            target_ref=evidence_lore_id,
            target_actor_code=target_actor_code,
            topic=topic,
            permission=permission,
        ))

    if action_type == "inspect":
        interaction_id = getattr(intent, "interaction_id", None)
        reference = getattr(intent, "target_npc_id", None)
        interactions = (
            ctx.content_interactions if isinstance(ctx.content_interactions, dict) else {}
        )
        if (
            ctx.content_engine_rules_version >= 3
            and interaction_id is not None
            and interaction_id not in interactions
        ):
            # Rules 3: accept the offered interaction name when the model copied
            # it instead of the id. A known id at another location still falls
            # through to the existing ENTITY_NOT_PRESENT rejection.
            candidates = _content_interaction_candidates(ctx)
            resolved = _unique_offered_reference(interaction_id, candidates)
            if resolved is None and not interaction_id:
                resolved = _unique_input_reference(ctx.player_input, candidates)
            if resolved is not None:
                interaction_id = resolved
        if (
            ctx.content_engine_rules_version >= 3
            and interaction_id is None
            and reference is None
        ):
            # A plain observation stays a plain observation unless the player's
            # own words name exactly one interaction offered here.
            candidates = _content_interaction_candidates(ctx)
            resolved = _unique_input_reference(ctx.player_input, candidates)
            if resolved is not None:
                interaction_id = resolved
        if interaction_id is not None:
            if not isinstance(contract, PlayerIntentV3):
                return _reject(ActionDetailCode.ACTION_NOT_AUTHORIZED, "interaction targets require contract v3")
            if reference is not None:
                return _reject(ActionDetailCode.ACTION_NOT_AUTHORIZED, "inspect cannot target both interaction and NPC")
            interaction = interactions.get(interaction_id)
            if not isinstance(interaction, dict):
                return _reject(ActionDetailCode.ENTITY_NOT_FOUND, interaction_id)
            if interaction.get("location_id") != ctx.content_current_location_code:
                return _reject(ActionDetailCode.ENTITY_NOT_PRESENT, interaction_id)
            if interaction.get("action") not in {"observe", "inspect"}:
                return _reject(ActionDetailCode.ACTION_NOT_AUTHORIZED, interaction_id)
            return AuthorizationOutcome(action=AuthorizedAction(
                actor_id="player",
                actor_role=ActorRole.player,
                action_type=action_type,
                handler=permission.handler,
                time_policy=permission.time_policy,
                target_ref=interaction_id,
                permission=permission,
            ))
        if reference is None:
            return AuthorizationOutcome(action=AuthorizedAction(
                actor_id="player",
                actor_role=ActorRole.player,
                action_type=action_type,
                handler=permission.handler,
                time_policy=permission.time_policy,
                permission=permission,
            ))
        row, detail = resolve_npc_reference(ctx, reference)
        if row is None:
            return _reject(detail or ActionDetailCode.ENTITY_NOT_FOUND, reference)
        visible, detail = npc_is_visible_to_player(ctx, row)
        if not visible:
            return _reject(detail or ActionDetailCode.ENTITY_NOT_VISIBLE, reference)
        return AuthorizationOutcome(action=AuthorizedAction(
            actor_id="player",
            actor_role=ActorRole.player,
            action_type=action_type,
            handler=permission.handler,
            time_policy=permission.time_policy,
            target_npc_id=row.id,
            target_npc_template_id=row.npc_template_id,
            permission=permission,
        ))

    # idle: no business parameters at all
    return AuthorizationOutcome(action=AuthorizedAction(
        actor_id="player",
        actor_role=ActorRole.player,
        action_type=action_type,
        handler=permission.handler,
        time_policy=permission.time_policy,
        permission=permission,
    ))


def _rules_v2_permission(handler: str, action_type: str) -> "ActionPermission":
    return ActionPermission(
        action_type=action_type,
        role=ActorRole.player,
        params_model=f"{action_type}_intent_params",
        target_kinds=(),
        handler=handler,
        time_policy=TimePolicy.ENGINE_ADJUDICATED,
        note="rules 2 structured action; server-owned duration and effect",
    )


def _authorize_rules_v2_player_action(ctx: AuthorizationContext, intent: Any) -> Optional["AuthorizationOutcome"]:
    """Authorize take/use/wait for engine rules 2 sessions, else return None.

    Returning ``None`` means "not a rules 2 action" so the caller falls back to
    the legacy grant table (which will answer unauthorized, as before).
    """
    if ctx.content_engine_rules_version < 2:
        return None
    action_type = intent.action_type
    if action_type == "wait":
        minutes = getattr(intent, "duration_minutes", None)
        if minutes is not None and (isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 60):
            return _reject(ActionDetailCode.INVALID_PARAMS, "wait duration must be an integer 1-60")
        return AuthorizationOutcome(action=AuthorizedAction(
            actor_id="player",
            actor_role=ActorRole.player,
            action_type="wait",
            handler="player_wait",
            time_policy=TimePolicy.ENGINE_ADJUDICATED,
            wait_minutes=int(minutes) if minutes is not None else 1,
            permission=_rules_v2_permission("player_wait", "wait"),
        ))
    reference = getattr(intent, "target_item_id", None)
    definitions = (
        ctx.content_item_definitions if isinstance(ctx.content_item_definitions, dict) else {}
    )
    instances = (
        ctx.content_item_instances if isinstance(ctx.content_item_instances, dict) else {}
    )
    item_id = reference if isinstance(reference, str) and reference else None
    definition = definitions.get(item_id) if item_id else None
    if definition is None and ctx.content_engine_rules_version >= 3:
        # Rules 3: the model was offered both ids and names. If it copied the
        # name (or omitted the id and named the target in the player's text),
        # resolve it against exactly the items this action could address.
        candidates = _content_item_candidates(ctx, action_type)
        item_id = _unique_offered_reference(reference, candidates)
        if item_id is None and not reference:
            item_id = _unique_input_reference(ctx.player_input, candidates)
        definition = definitions.get(item_id) if item_id else None
    if not item_id:
        if isinstance(reference, str) and reference:
            return _reject(ActionDetailCode.ENTITY_NOT_FOUND, reference)
        return _reject(ActionDetailCode.MISSING_TARGET, f"{action_type} intent without a target item")
    if definition is None:
        return _reject(ActionDetailCode.ENTITY_NOT_FOUND, str(reference))
    instance = instances.get(item_id)
    if instance is None:
        return _reject(ActionDetailCode.ENTITY_NOT_FOUND, item_id)
    if action_type == "take":
        if definition.get("player_can_take", True) is not True:
            return _reject(ActionDetailCode.ACTION_NOT_AUTHORIZED, f"item {item_id!r} cannot be taken")
        if instance.owner_type != "location" or instance.owner_ref != ctx.content_current_location_code:
            return _reject(ActionDetailCode.ENTITY_NOT_VISIBLE, item_id)
        return AuthorizationOutcome(action=AuthorizedAction(
            actor_id="player",
            actor_role=ActorRole.player,
            action_type="take",
            handler="player_take",
            time_policy=TimePolicy.ENGINE_ADJUDICATED,
            target_ref=item_id,
            permission=_rules_v2_permission("player_take", "take"),
        ))
    if definition.get("player_can_use", False) is not True:
        return _reject(ActionDetailCode.ACTION_NOT_AUTHORIZED, f"item {item_id!r} cannot be used")
    if (instance.owner_type, instance.owner_ref) != ("player", "player"):
        return _reject(ActionDetailCode.ENTITY_NOT_VISIBLE, item_id)
    return AuthorizationOutcome(action=AuthorizedAction(
        actor_id="player",
        actor_role=ActorRole.player,
        action_type="use",
        handler="player_use",
        time_policy=TimePolicy.ENGINE_ADJUDICATED,
        target_ref=item_id,
        permission=_rules_v2_permission("player_use", "use"),
    ))


def resolve_location_text_reference(
    ctx: AuthorizationContext,
    text: str,
) -> Tuple[Optional[LocationModel], Optional[ActionDetailCode]]:
    """Deterministically resolve player-written location text.

    The player's own words are the one place where a name or alias may be used, and
    the deterministic alias table resolves it in this world only. This is *not* a
    loosening for model output: a model may only reference the stable ids the
    context supplied.
    """
    from .movement_handler import _resolve_location_code

    candidate = (text or "").strip()
    if not candidate:
        return None, ActionDetailCode.ENTITY_NOT_FOUND

    code = _resolve_location_code(candidate)
    if code:
        location = LocationRepository(ctx.db).get_by_code(ctx.world_id, code)
        if location is not None:
            return location, None

    # A world's own place names are a legitimate player-text source. The alias
    # table above is the default world's colloquial table; a world that names its
    # own locations (the phase-3 slice does) must still be addressable by those
    # exact names. Matching stays exact -- never by similarity -- an ambiguous name
    # is refused instead of resolved arbitrarily, and concealed locations are
    # excluded so a name probe still cannot disclose their existence.
    matches = [
        location
        for location in LocationRepository(ctx.db).get_by_world(ctx.world_id)
        if not _location_is_concealed(location)
        and (location.name or "").strip() == candidate
    ]
    if len(matches) == 1:
        return matches[0], None

    return resolve_location_reference(ctx, candidate)


def authorize_deterministic_player_intent(
    ctx: AuthorizationContext,
    action_type: str,
    target: Optional[str],
) -> AuthorizationOutcome:
    """Authorize a deterministically parsed player input.

    When no model contract is available, the deterministic parser is the only
    source of the action, and it must pass through *the same* authorization chain:
    no target or parameter from a rejected proposal may be reused, and an
    unsupported action must still answer unsupported.
    """
    canonical_action = normalize_production_action_type(action_type or "unknown")
    permission, rejection = _authorize_actor_action(
        ctx, ActorRole.player, canonical_action, actor_id="player"
    )
    if rejection is not None:
        return rejection
    assert permission is not None

    if canonical_action == "move":
        if not target:
            return _reject(
                ActionDetailCode.MISSING_TARGET,
                "move intent without a target location",
            )
        location, detail = resolve_location_text_reference(ctx, target)
        if location is None:
            return _reject(detail or ActionDetailCode.ENTITY_NOT_FOUND, target)
        reachable, detail = location_is_reachable(ctx, location)
        if not reachable:
            return _reject(detail or ActionDetailCode.LOCATION_NOT_DISCOVERED, target)
        return AuthorizationOutcome(action=AuthorizedAction(
            actor_id="player",
            actor_role=ActorRole.player,
            action_type=canonical_action,
            handler=permission.handler,
            time_policy=permission.time_policy,
            target_location_id=location.id,
            target_location_code=location_canonical_key(location),
            provenance=(ActionDetailCode.ENTITY_NOT_FOUND,),
            permission=permission,
        ))

    if canonical_action in ("talk", "inspect"):
        if not target:
            return AuthorizationOutcome(action=AuthorizedAction(
                actor_id="player",
                actor_role=ActorRole.player,
                action_type=canonical_action,
                handler=permission.handler,
                time_policy=permission.time_policy,
                permission=permission,
            ))
        row, detail = resolve_npc_by_name(ctx, target)
        if row is None:
            return _reject(detail or ActionDetailCode.ENTITY_NOT_FOUND, target)
        visible, detail = npc_is_visible_to_player(ctx, row)
        if not visible:
            return _reject(detail or ActionDetailCode.ENTITY_NOT_VISIBLE, target)
        return AuthorizationOutcome(action=AuthorizedAction(
            actor_id="player",
            actor_role=ActorRole.player,
            action_type=canonical_action,
            handler=permission.handler,
            time_policy=permission.time_policy,
            target_npc_id=row.id,
            target_npc_template_id=row.npc_template_id,
            permission=permission,
        ))

    # idle and any other authorized action without business parameters
    return AuthorizationOutcome(action=AuthorizedAction(
        actor_id="player",
        actor_role=ActorRole.player,
        action_type=canonical_action,
        handler=permission.handler,
        time_policy=permission.time_policy,
        permission=permission,
    ))


def authorize_npc_action(
    ctx: AuthorizationContext,
    contract: NPCActionV2,
    *,
    npc_id: str,
    npc_template_id: str,
    npc_name: Optional[str] = None,
) -> AuthorizationOutcome:
    """Authorize a production NPC action.

    The actor is bound by the server: ``npc_id``/``npc_template_id`` come from the
    stage's own iteration over the session's active NPCs, never from the wire.
    """
    raw_action_type = contract.action.action_type
    action_type = NPC_ACTION_ALIASES.get(raw_action_type, raw_action_type)

    permission, rejection = _authorize_actor_action(
        ctx, ActorRole.npc, action_type, actor_id=npc_id
    )
    if rejection is not None:
        return rejection
    assert permission is not None

    npc_state_repo = SessionNPCStateRepository(ctx.db)
    npc_state = npc_state_repo.get_by_id(npc_id)
    if npc_state is None:
        return _reject(ActionDetailCode.ACTOR_NOT_BOUND, npc_id)
    if npc_state.session_id != ctx.session_id:
        return _reject(ActionDetailCode.ENTITY_WRONG_SESSION, npc_id)
    if npc_state.npc_template_id != npc_template_id:
        # The stage's binding must match the persisted row; a mismatch means the
        # caller tried to act as a different identity.
        return _reject(ActionDetailCode.ACTOR_IMPERSONATION, npc_id)
    available, detail = npc_is_available(ctx, npc_state)
    if not available:
        return _reject(detail or ActionDetailCode.ENTITY_NOT_ALIVE, npc_id)

    # Memory references must be exactly the set the engine supplied this call.
    allowed_memory_ids = ctx.available_memory_ids or frozenset()
    used_memory_ids = tuple(contract.used_memory_ids or ())
    for memory_id in used_memory_ids:
        if memory_id not in allowed_memory_ids:
            return _reject(ActionDetailCode.MEMORY_ID_NOT_AVAILABLE, memory_id)

    target_id: Optional[str] = None
    target_template_id: Optional[str] = None
    target_name: Optional[str] = None
    wire_target = getattr(contract.action, "target_id", None)
    if wire_target:
        target_row, detail = resolve_npc_reference(ctx, wire_target)
        if target_row is None:
            # The NPC may be addressing the player rather than another NPC.
            if wire_target not in ("player", "player_self"):
                return _reject(detail or ActionDetailCode.ENTITY_NOT_FOUND, wire_target)
        else:
            target_available, detail = npc_is_available(ctx, target_row)
            if not target_available:
                return _reject(detail or ActionDetailCode.ENTITY_NOT_ALIVE, wire_target)
            # An NPC may only address someone who is actually in its scene: being in
            # the same session and alive is not enough (plan section 3.3 requires a
            # present, visible/interactive target).
            if (
                not npc_state.current_location_id
                or target_row.current_location_id != npc_state.current_location_id
            ):
                return _reject(ActionDetailCode.ENTITY_NOT_PRESENT, wire_target)
            target_id = target_row.id
            target_template_id = target_row.npc_template_id

    # Visibility ceiling is decided by the server and the wire can only *narrow* it.
    # Only co-located, alive NPCs reach this point (the stage iterates the session's
    # active NPCs at the current location), so the ceiling is "player visible"; a
    # model that answers visible_to_player=true can never widen it beyond that, and a
    # model that answers false only hides its own action.
    visibility_ceiling = bool(
        ctx.current_location_id
        and npc_state.current_location_id == ctx.current_location_id
    )
    visible_to_player = bool(contract.visible_to_player) and visibility_ceiling

    return AuthorizationOutcome(action=AuthorizedAction(
        actor_id=npc_id,
        actor_role=ActorRole.npc,
        action_type=action_type,
        handler=permission.handler,
        time_policy=permission.time_policy,
        target_npc_id=target_id,
        target_npc_template_id=target_template_id,
        target_npc_name=target_name or npc_name,
        utterance=getattr(contract.action, "utterance", None),
        visible_to_player=visible_to_player,
        used_memory_ids=used_memory_ids,
        summary=contract.summary,
        visible_motivation=contract.visible_motivation,
        permission=permission,
    ))


def authorize_world_tick(
    ctx: AuthorizationContext,
    contract: WorldTickV2,
) -> AuthorizationOutcome:
    """Authorize a world-stage proposal: reference-only, engine-bound."""
    referenced: List[str] = []
    for event_id in contract.referenced_event_ids or ():
        if event_id not in ctx.allowed_event_ids:
            return _reject(ActionDetailCode.EVENT_REFERENCE_FOREIGN, event_id)
        referenced.append(event_id)

    return AuthorizationOutcome(action=AuthorizedAction(
        actor_id="world_engine",
        actor_role=ActorRole.world,
        action_type="reference",
        handler="world_reference",
        time_policy=TimePolicy.NONE,
        referenced_event_ids=tuple(referenced),
        display_hint=contract.display_hint,
    ))


def authorize_scene_event(
    ctx: AuthorizationContext,
    contract: SceneEventV2,
) -> AuthorizationOutcome:
    """Authorize a scene-stage proposal: reference-only, engine-bound.

    Unknown recommended actions are dropped rather than fabricated; the engine's
    deterministic list remains the fallback, so the model can select but never
    invent a player-facing hint.
    """
    referenced: List[str] = []
    for event_id in contract.referenced_event_ids or ():
        if event_id not in ctx.allowed_event_ids:
            return _reject(ActionDetailCode.EVENT_REFERENCE_FOREIGN, event_id)
        referenced.append(event_id)

    legal = list(ctx.legal_recommended_actions or ())
    selected: List[str] = []
    for candidate in contract.recommended_actions or ():
        if candidate in legal and candidate not in selected:
            selected.append(candidate)

    return AuthorizationOutcome(action=AuthorizedAction(
        actor_id="scene_engine",
        actor_role=ActorRole.scene,
        action_type="reference",
        handler="scene_reference",
        time_policy=TimePolicy.NONE,
        referenced_event_ids=tuple(referenced),
        recommended_actions=tuple(selected),
        display_hint=contract.display_hint,
    ))


def authorized_event_ids(planned_events: Sequence[Any]) -> FrozenSet[str]:
    """Engine event ids a world/scene proposal may reference this turn.

    Only *this turn's* planned engine events count: a reference id is bound to the
    turn it was produced in, so an id from an earlier turn is not a grant.
    """
    ids: List[str] = []
    for planned in planned_events or ():
        event_id = getattr(planned, "id", None)
        if event_id:
            ids.append(event_id)
    return frozenset(ids)


__all__ = [
    "CONCEALED_LOCATION_TAGS",
    "CONCEALED_LOCATION_TYPES",
    "UNAVAILABLE_NPC_STATUSES",
    "AuthorizedAction",
    "AuthorizationOutcome",
    "AuthorizationContext",
    "location_canonical_key",
    "npc_canonical_key",
    "build_player_perspective",
    "public_map_location_keys",
    "location_is_reachable",
    "resolve_location_reference",
    "resolve_location_text_reference",
    "resolve_npc_reference",
    "resolve_npc_template_reference",
    "resolve_npc_by_name",
    "npc_is_available",
    "npc_is_visible_to_player",
    "authorize_player_intent",
    "authorize_deterministic_player_intent",
    "authorize_npc_action",
    "authorize_world_tick",
    "authorize_scene_event",
    "authorized_event_ids",
]
