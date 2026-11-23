from datetime import datetime
from typing import List, Optional, Dict, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from ..storage.database import get_db
from ..storage.models import (
    UserModel, SessionModel, SessionStateModel, SessionPlayerStateModel, EventLogModel,
    StoryPackageVersionModel, WorldModel, LocationModel,
)
from ..storage.repositories import (
    SessionRepository,
    SessionStateRepository,
    SessionPlayerStateRepository,
    EventLogRepository,
    StoryPackageVersionRepository,
)
from .auth import get_current_active_user
from .turn_output import recommended_actions_from_result
from ..core.feature_flags import story_package_instance_enabled
from ..core.content_runtime import load_content_runtime_context
from ..core.projections import resolve_content_public_visibility
from ..core.action_authorization import CONCEALED_LOCATION_TAGS, CONCEALED_LOCATION_TYPES

router = APIRouter(prefix="/sessions", tags=["sessions"])


class PlayerStateSnapshot(BaseModel):
    realm_stage: str
    hp: int
    max_hp: int
    stamina: int
    spirit_power: int
    conditions: List[str] = []


class SessionStateSnapshot(BaseModel):
    current_time: Optional[str] = None
    time_phase: Optional[str] = None
    active_mode: str
    current_location_id: Optional[str] = None


class SessionSnapshotResponse(BaseModel):
    session_id: str
    user_id: str
    world_id: str
    status: str
    save_slot_id: Optional[str] = None
    started_at: datetime
    last_played_at: datetime
    session_state: Optional[SessionStateSnapshot] = None
    player_state: Optional[PlayerStateSnapshot] = None


class LoadSessionResponse(BaseModel):
    session_id: str
    world_id: str
    message: str = "Session loaded successfully"


class AdventureLogEntryResponse(BaseModel):
    id: str
    turn_no: int
    event_type: str
    action: Optional[str] = None
    narration: str
    recommended_actions: List[str] = []
    occurred_at: datetime


class SessionListItem(BaseModel):
    id: str
    world_id: str
    save_slot_id: Optional[str] = None
    status: str
    started_at: datetime
    last_played_at: datetime

    class Config:
        from_attributes = True


@router.get("", response_model=List[SessionListItem])
def list_sessions(
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db)
):
    session_repo = SessionRepository(db)
    sessions = session_repo.get_by_user(current_user.id)
    
    return [
        SessionListItem(
            id=s.id,
            world_id=s.world_id,
            save_slot_id=s.save_slot_id,
            status=s.status,
            started_at=s.started_at,
            last_played_at=s.last_played_at
        )
        for s in sessions
    ]


@router.get("/{session_id}/snapshot", response_model=SessionSnapshotResponse)
def get_session_snapshot(
    session_id: str,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db)
):
    session_repo = SessionRepository(db)
    session = session_repo.get_by_id(session_id)
    
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found"
        )
    
    if session.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    state_repo = SessionStateRepository(db)
    player_repo = SessionPlayerStateRepository(db)
    
    session_state = state_repo.get_by_session(session_id)
    player_state = player_repo.get_by_session(session_id)
    
    snapshot = SessionSnapshotResponse(
        session_id=session.id,
        user_id=session.user_id,
        world_id=session.world_id,
        status=session.status,
        save_slot_id=session.save_slot_id,
        started_at=session.started_at,
        last_played_at=session.last_played_at,
    )
    
    if session_state:
        snapshot.session_state = SessionStateSnapshot(
            current_time=session_state.current_time,
            time_phase=session_state.time_phase,
            active_mode=session_state.active_mode,
            current_location_id=session_state.current_location_id
        )
    
    if player_state:
        conditions = player_state.conditions_json if player_state.conditions_json else []
        snapshot.player_state = PlayerStateSnapshot(
            realm_stage=player_state.realm_stage,
            hp=player_state.hp,
            max_hp=player_state.max_hp,
            stamina=player_state.stamina,
            spirit_power=player_state.spirit_power,
            conditions=conditions
        )
    
    return snapshot


@router.post("/{session_id}/load", response_model=LoadSessionResponse)
def load_session(
    session_id: str,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db)
):
    session_repo = SessionRepository(db)
    session = session_repo.get_by_id(session_id)
    
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found"
        )
    
    if session.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    session_repo.update_last_played(session_id)
    
    return LoadSessionResponse(
        session_id=session.id,
        world_id=session.world_id
    )


@router.get("/{session_id}/adventure-log", response_model=List[AdventureLogEntryResponse])
def get_adventure_log(
    session_id: str,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db)
):
    session_repo = SessionRepository(db)
    session = session_repo.get_by_id(session_id)
    
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found"
        )
    
    if session.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    event_log_repo = EventLogRepository(db)
    event_log_repo.ensure_initial_scene(session_id)
    
    entries = event_log_repo.get_by_session_ordered(session_id)
    
    return [
        AdventureLogEntryResponse(
            id=entry.id,
            turn_no=entry.turn_no,
            event_type=entry.event_type,
            action=entry.input_text,
            narration=entry.narrative_text or "",
            recommended_actions=recommended_actions_from_result(entry.result_json),
            occurred_at=entry.occurred_at
        )
        for entry in entries
    ]


# =============================================================================
# Public content catalog
# =============================================================================

class PublicContentVersionResponse(BaseModel):
    version_id: str
    version: str
    published_at: Optional[datetime] = None


class PublicContentPackageResponse(BaseModel):
    story_package_id: str
    versions: List[PublicContentVersionResponse] = Field(default_factory=list)


class PublicContentCatalogResponse(BaseModel):
    packages: List[PublicContentPackageResponse] = Field(default_factory=list)


@router.get("/content-catalog", response_model=PublicContentCatalogResponse)
def list_public_content_catalog(
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """List only public identifiers for published, bound content_v1 versions.

    The response is an explicit metadata allowlist: it never serializes a
    version manifest, runtime bundle, rules, plans, or Lore.
    """
    rows = (
        db.query(StoryPackageVersionModel, WorldModel)
        .join(WorldModel, StoryPackageVersionModel.world_id == WorldModel.id)
        .filter(StoryPackageVersionModel.status == "published")
        .order_by(
            StoryPackageVersionModel.story_package_id.asc(),
            desc(StoryPackageVersionModel.published_at),
            StoryPackageVersionModel.version.asc(),
            StoryPackageVersionModel.id.asc(),
        )
        .all()
    )
    packages: Dict[str, PublicContentPackageResponse] = {}
    for version, world in rows:
        ruleset = world.ruleset_json if isinstance(world.ruleset_json, dict) else {}
        profile = ruleset.get("content_profile")
        if (
            world.story_package_version_id != version.id
            or not isinstance(profile, dict)
            or profile.get("id") != "content_v1"
            or "phase3_profile" in ruleset
            or not isinstance(version.runtime_bundle_json, dict)
            or profile.get("runtime_hash") != version.runtime_hash
            or profile.get("schema_version") != version.runtime_schema_version
            or profile.get("engine_rules_version") != (version.engine_rules_version or 1)
        ):
            continue

        bound_worlds = (
            db.query(WorldModel.id)
            .filter(WorldModel.story_package_version_id == version.id)
            .limit(2)
            .all()
        )
        if len(bound_worlds) != 1 or bound_worlds[0][0] != world.id:
            continue

        package = packages.setdefault(
            version.story_package_id,
            PublicContentPackageResponse(story_package_id=version.story_package_id),
        )
        package.versions.append(
            PublicContentVersionResponse(
                version_id=version.id,
                version=version.version,
                published_at=version.published_at,
            )
        )

    return PublicContentCatalogResponse(packages=list(packages.values()))


# =============================================================================
# Player Story Package Instantiate
# =============================================================================

class PlayerInstantiateRequest(BaseModel):
    story_package_id: str = Field(..., min_length=1)
    config_json: Optional[Dict[str, Any]] = None
    version_id: Optional[str] = None
    runtime_mode: Optional[Literal["content_v1"]] = None


class PlayerInstantiateResponse(BaseModel):
    playthrough_instance_id: str
    session_id: str
    version_id: Optional[str] = None


@router.post(
    "/instantiate",
    response_model=PlayerInstantiateResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
def instantiate_story_package(
    request: PlayerInstantiateRequest,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """
    Instantiate the latest published StoryPackageVersion for a story_package_id.

    Player-facing endpoint: only published versions are allowed, and the
    latest published version by published_at is selected automatically.
    The authenticated user becomes the owner of the playthrough/session.

    Feature-gated by STORY_PACKAGE_INSTANCE_ENABLED.
    """
    if not story_package_instance_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Story package instantiation is not enabled",
        )

    if request.runtime_mode not in (None, "content_v1"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="runtime_mode must be content_v1",
        )

    spv_repo = StoryPackageVersionRepository(db)
    if request.version_id is not None:
        selected = db.get(StoryPackageVersionModel, request.version_id)
        if selected is None:
            if request.runtime_mode == "content_v1":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="CONTENT_VERSION_NOT_PUBLISHED: requested version does not exist",
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Story package version not found",
            )
    elif request.runtime_mode == "content_v1":
        selected = (
            db.query(StoryPackageVersionModel)
            .filter(
                StoryPackageVersionModel.story_package_id == request.story_package_id,
                StoryPackageVersionModel.status == "published",
            )
            .order_by(
                desc(StoryPackageVersionModel.published_at),
                desc(StoryPackageVersionModel.id),
            )
            .first()
        )
    else:
        # Preserve the legacy selector exactly for clients that omit both fields.
        selected = spv_repo.get_latest_published(request.story_package_id)

    if selected is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No published version found for this story package",
        )

    if request.runtime_mode == "content_v1" and selected.story_package_id != request.story_package_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CONTENT_VERSION_PACKAGE_MISMATCH: version belongs to another story package",
        )
    if request.runtime_mode == "content_v1" and selected.status != "published":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CONTENT_VERSION_NOT_PUBLISHED: requested version is not published",
        )

    selected_world = db.get(WorldModel, selected.world_id) if selected.world_id else None
    selected_ruleset = getattr(selected_world, "ruleset_json", None)
    selected_profile = selected_ruleset.get("content_profile") if isinstance(selected_ruleset, dict) else None
    is_content_world = (
        isinstance(selected_profile, dict)
        and selected_profile.get("id") == "content_v1"
    )
    use_content_factory = request.runtime_mode == "content_v1" or is_content_world

    from ..core.playthrough_instance_service import (
        create_content_v1_instance,
        create_playthrough_from_version,
        PlaythroughInstanceError,
    )
    from ..core.content_publish_service import ContentPublishError

    try:
        if use_content_factory:
            if (
                isinstance(selected_ruleset, dict)
                and "content_profile" in selected_ruleset
                and "phase3_profile" in selected_ruleset
            ):
                raise ContentPublishError(
                    "CONTENT_BINDING_CONFLICT",
                    "world carries both content_v1 and phase-3 profiles",
                )
            result = create_content_v1_instance(
                db,
                user_id=current_user.id,
                version_id=selected.id,
                story_package_id=request.story_package_id,
                config_json=request.config_json,
            )
            instance_id = result["instance_id"]
            session_id = result["session_id"]
        else:
            result = create_playthrough_from_version(
                db,
                version_id=selected.id,
                user_id=current_user.id,
                config_json=request.config_json,
            )
            instance_id = result.playthrough_instance_id
            session_id = result.session_id
    except (PlaythroughInstanceError, ContentPublishError) as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )

    return PlayerInstantiateResponse(
        playthrough_instance_id=instance_id,
        session_id=session_id,
        version_id=selected.id if use_content_factory else None,
    )


# =============================================================================
# Read-only player action affordances
# =============================================================================

class ActionAffordanceLocationResponse(BaseModel):
    location_id: str
    name: str


class ActionInteractionResponse(BaseModel):
    id: str
    name: str
    action: str


class ActionLoreResponse(BaseModel):
    id: str
    name: str
    text: str


class ActionItemResponse(BaseModel):
    id: str
    name: str
    owner_type: Literal["location", "player"]
    player_can_take: bool
    player_can_use: bool


class ActionMoveDestinationResponse(BaseModel):
    location_id: str
    name: str
    duration_minutes: int


class ActionQuestStepResponse(BaseModel):
    id: str
    name: Optional[str] = None
    completed: bool = False


class ActionQuestResponse(BaseModel):
    """Read-only owner projection of one versioned quest's progress."""

    id: str
    name: str
    steps: List[ActionQuestStepResponse] = Field(default_factory=list)
    completed: bool = False


class ActionAffordancesResponse(BaseModel):
    session_id: str
    enabled: bool
    runtime_mode: Literal["legacy", "content_v1"]
    engine_rules_version: Optional[int] = None
    location: Optional[ActionAffordanceLocationResponse] = None
    interactions: List[ActionInteractionResponse] = Field(default_factory=list)
    known_lore: List[ActionLoreResponse] = Field(default_factory=list)
    visible_items: List[ActionItemResponse] = Field(default_factory=list)
    move_destinations: List[ActionMoveDestinationResponse] = Field(default_factory=list)
    quests: List[ActionQuestResponse] = Field(default_factory=list)
    outcome: Optional[Dict[str, Any]] = None


def _empty_action_affordances(
    session_id: str,
    *,
    runtime_mode: Literal["legacy", "content_v1"] = "legacy",
    engine_rules_version: Optional[int] = None,
) -> ActionAffordancesResponse:
    return ActionAffordancesResponse(
        session_id=session_id,
        enabled=False,
        runtime_mode=runtime_mode,
        engine_rules_version=engine_rules_version,
    )


def _is_concealed_action_destination(location: LocationModel) -> bool:
    tags = {str(tag).lower() for tag in (location.tags or [])}
    if tags & CONCEALED_LOCATION_TAGS:
        return True
    if str(location.location_type or "").lower() in CONCEALED_LOCATION_TYPES:
        return True
    return bool(location.discovery_rules_json)


@router.get(
    "/{session_id}/action-affordances",
    response_model=ActionAffordancesResponse,
)
def get_session_action_affordances(
    session_id: str,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Return only owner-visible, currently legal structured-action targets.

    This projection is read-only. ``load_content_runtime_context`` builds an
    isolated state overlay for fresh sessions; it never persists defaults or
    materializes gameplay rows. NPC targets are intentionally omitted here and
    must come from the player current-location projection.
    """
    session = SessionRepository(db).get_by_id(session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    visibility = resolve_content_public_visibility(db, session)
    if visibility is None:
        return _empty_action_affordances(session_id)

    runtime = load_content_runtime_context(db, session_id=session_id)
    rules = runtime.rules
    engine_rules_version = rules.data.engine_rules_version
    current_code = runtime.state.player_location_code
    location_rows = (
        db.query(LocationModel)
        .filter(LocationModel.world_id == runtime.binding.world_id)
        .all()
    )
    locations_by_code = {row.code: row for row in location_rows if row.code}
    current_location = locations_by_code.get(current_code or "")
    current_location_response = (
        ActionAffordanceLocationResponse(location_id=current_location.id, name=current_location.name)
        if current_location is not None
        else None
    )

    # Structured action wire contract v3 is only authorized for rules 2. Keep
    # legacy/content rules 1 clients compatible and return no speculative targets.
    if engine_rules_version < 2:
        return _empty_action_affordances(
            session_id,
            runtime_mode="content_v1",
            engine_rules_version=engine_rules_version,
        )

    interactions = [
        ActionInteractionResponse(
            id=interaction_id,
            name=str(definition.get("name") or interaction_id),
            action=str(definition.get("action")),
        )
        for interaction_id, definition in sorted(rules.data.interactions.items())
        if definition.get("location_id") == current_code
        and definition.get("action") in {"observe", "inspect"}
    ]

    known_lore = []
    for lore_id in sorted(runtime.state.subject_knowledge.get("player", set())):
        lore = rules.data.lore.get(lore_id)
        if lore is None:
            continue
        known_lore.append(ActionLoreResponse(
            id=lore_id,
            name=str(lore.get("name") or lore_id),
            text=str(lore.get("text") or ""),
        ))

    visible_items = []
    for item_id, instance in sorted(runtime.state.item_instances.items()):
        definition = rules.data.items.get(item_id)
        if definition is None:
            continue
        if instance.owner_type == "player" and instance.owner_ref == "player":
            owner_type = "player"
        elif (
            instance.owner_type == "location"
            and instance.owner_ref == current_code
            and item_id in visibility.perceivable_item_instance_keys
        ):
            owner_type = "location"
        else:
            # In particular, never surface another NPC's carried inventory.
            continue
        visible_items.append(ActionItemResponse(
            id=item_id,
            name=str(definition.get("name") or item_id),
            owner_type=owner_type,
            player_can_take=(
                owner_type == "location" and definition.get("player_can_take", True) is True
            ),
            player_can_use=(
                owner_type == "player" and definition.get("player_can_use", False) is True
            ),
        ))

    move_destinations = []
    if current_code:
        for destination_code in sorted(rules.data.locations):
            if destination_code == current_code:
                continue
            if not runtime.state.route_is_open(current_code, destination_code):
                continue
            duration = rules.player_move_ticks(current_code, destination_code)
            destination = locations_by_code.get(destination_code)
            if (
                duration is None
                or destination is None
                or _is_concealed_action_destination(destination)
            ):
                continue
            move_destinations.append(ActionMoveDestinationResponse(
                location_id=destination.id,
                name=destination.name,
                duration_minutes=duration,
            ))

    # Rules 3: the versioned quest declarations plus this session's committed
    # declared-order progress. Plot-beat markers, hidden lore and beliefs are
    # intentionally absent from this owner projection.
    quests: List[ActionQuestResponse] = []
    if engine_rules_version >= 3:
        for quest in rules.data.quests:
            quest_id = str(quest["id"])
            completed_steps = set(runtime.state.quest_progress.get(quest_id, ()))
            steps = [
                ActionQuestStepResponse(
                    id=str(step["id"]),
                    completed=str(step["id"]) in completed_steps,
                )
                for step in quest["steps"]
            ]
            quests.append(ActionQuestResponse(
                id=quest_id,
                name=str(quest.get("name") or quest_id),
                steps=steps,
                completed=all(step.completed for step in steps),
            ))

    outcome = runtime.state.terminal_outcome
    return ActionAffordancesResponse(
        session_id=session_id,
        enabled=True,
        runtime_mode="content_v1",
        engine_rules_version=engine_rules_version,
        location=current_location_response,
        interactions=interactions,
        known_lore=known_lore,
        visible_items=visible_items,
        move_destinations=move_destinations,
        quests=quests,
        outcome=dict(outcome) if isinstance(outcome, dict) else None,
    )
