"""
Game API - Turn Execution Endpoints

Provides endpoints for executing game turns with full transaction support.
"""

from typing import Any, Dict, List, Optional
from datetime import datetime
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from ..storage.database import get_db
from ..storage.models import (
    SessionModel,
    SessionStateModel,
    SessionPlayerStateModel,
    EventLogModel,
    TurnTransactionModel,
)
from ..storage.repositories import (
    SessionRepository,
    SessionStateRepository,
    SessionPlayerStateRepository,
    EventLogRepository,
    LocationRepository,
)

from .auth import get_current_active_user
from .turn_output import finalize_turn_output
from .turn_factory import build_turn_orchestrator
from ..storage.models import UserModel

from ..core.turn_orchestrator import TurnOrchestrator, TurnValidationError
from ..core.turn_service import (
    execute_turn_service,
    SessionNotFoundError as TurnServiceSessionNotFoundError,
    StoryEndedError,
    TurnServiceError,
    TurnBudgetExceededError,
    TurnClaimConflictError,
    TurnRecoveryIncompleteError,
    TurnReceiptPendingError,
    TurnValidationError as TurnServiceValidationError,
    LLMConfigurationError,
    _create_llm_service_from_config,
)
from ..core.state_reconstruction import reconstruct_canonical_state, StateReconstructionError
from ..core.turn_response import (
    TurnResponsePending, execute_with_response_deadline, is_mvp_world,
)
from ..core.canonical_state import CanonicalStateManager
from ..core.projections import resolve_content_public_visibility
from ..llm.service import LLMService
from ..services.settings import SystemSettingsService

from ..models.states import (
    CanonicalState,
    PlayerState,
    WorldState,
    CurrentSceneState,
    NPCState,
    LocationState,
)
from ..models.events import WorldTime


router = APIRouter(prefix="/game", tags=["game"])

# Cache for game orchestrators to persist state across requests
# Cache key includes provider signature to rebuild when provider config changes
_game_orchestrators: dict[str, TurnOrchestrator] = {}
_orchestrator_provider_signatures: dict[str, str] = {}


def _resolve_location_id(
    canonical_location_id: Optional[str],
    db: Session,
    session: SessionModel,
) -> Optional[str]:
    if not canonical_location_id:
        return None

    location_repo = LocationRepository(db)
    location = location_repo.get_by_id(canonical_location_id)
    if location and location.world_id == session.world_id:
        return location.id

    if canonical_location_id.startswith("loc_"):
        code = canonical_location_id[4:]
        location = location_repo.get_by_code(session.world_id, code)
        if location:
            return location.id

    return None


def get_or_create_orchestrator(game_id: str, db: Session) -> TurnOrchestrator:
    """
    Get existing orchestrator or create new one for the game.
    
    Rebuilds orchestrator when provider configuration changes by comparing
    provider signatures. This ensures LLM provider changes are reflected
    without requiring server restart.
    """
    current_signature = _get_provider_signature(db)
    
    if game_id in _game_orchestrators:
        cached_signature = _orchestrator_provider_signatures.get(game_id, "")
        if cached_signature == current_signature:
            return _game_orchestrators[game_id]
    
    try:
        orchestrator = get_turn_orchestrator(db)
    except LLMConfigurationError:
        orchestrator = build_turn_orchestrator()
    _game_orchestrators[game_id] = orchestrator
    _orchestrator_provider_signatures[game_id] = current_signature
    return orchestrator


class StructuredActionRequest(BaseModel):
    """An explicit structured player action (wire contract 3, rules 2 sessions)."""

    action_type: str = Field(..., description="One of move/talk/inspect/idle/wait/take/use")
    params: Optional[Dict[str, Any]] = Field(
        None, description="Bounded action parameters (target ids, wait minutes)"
    )


class TurnRequest(BaseModel):
    action: str = Field(..., description="Player action input")
    idempotency_key: Optional[str] = Field(None, description="Idempotency key for deduplication")
    request_fingerprint: Optional[str] = Field(None, description="Canonical request fingerprint")
    structured_action: Optional[StructuredActionRequest] = Field(
        None,
        description=(
            "Explicit structured action. Hashed under the v2 fingerprint protocol "
            "and authorized against the session's content version; never via the "
            "client-supplied request_fingerprint."
        ),
    )


class TurnResponse(BaseModel):
    turn_index: int
    narration: str
    recommended_actions: List[str] = []
    world_time: dict
    player_state: dict
    events_committed: int
    actions_committed: int
    validation_passed: bool
    transaction_id: str
    idempotency_key: Optional[str] = None
    time_advance_result: Optional[Dict[str, Any]] = None
    # Phase 2: the public action-resolution summary of a *committed* turn. It is
    # read back verbatim on a same-key recovery and is ``None`` for a legacy
    # snapshot that predates the field (never recomputed on read).
    action_resolution: Optional[Dict[str, Any]] = None
    # Rules 2 terminal outcome ({status, reason, tick}) once the story has ended.
    content_outcome: Optional[Dict[str, Any]] = None


class ReplayRequest(BaseModel):
    start_turn: int = Field(default=1, description="Starting turn index")
    end_turn: Optional[int] = Field(None, description="Ending turn index (default: current)")


class ReplayResponse(BaseModel):
    game_id: str
    start_turn: int
    end_turn: int
    reconstructed_state: dict
    events_replayed: int


class AuditLogEntry(BaseModel):
    audit_id: str
    timestamp: str
    type: str
    transaction_id: Optional[str] = None
    errors: Optional[List[str]] = None


def _resolve_llm_service(db: Session) -> LLMService:
    """
    Resolve LLMService based on system settings.
    
    Delegates to _create_llm_service_from_config which implements:
    - 'mock': Always returns MockLLMProvider
    - 'auto': Uses OpenAI if key available, otherwise MockLLMProvider (silent fallback)
    - 'openai': Requires OpenAI API key; raises LLMConfigurationError if unavailable
    - 'custom': Requires custom base URL AND custom API key; raises LLMConfigurationError if either unavailable

    Raises:
        LLMConfigurationError: When explicit provider mode lacks required config.
    """
    settings_service = SystemSettingsService(db)
    provider_config = settings_service.get_provider_config()
    return _create_llm_service_from_config(db, provider_config)


def _get_provider_signature(db: Session) -> str:
    """Generate a signature for the current provider configuration."""
    settings_service = SystemSettingsService(db)
    provider_config = settings_service.get_provider_config()
    return f"{provider_config['provider_mode']}:{provider_config.get('default_model', '')}"


def get_turn_orchestrator(db: Session) -> TurnOrchestrator:
    """Factory function to create turn orchestrator with LLM service."""
    llm_service = _resolve_llm_service(db)
    return build_turn_orchestrator(llm_service=llm_service)


def _initialize_game_state(game_id: str, state_manager: CanonicalStateManager) -> CanonicalState:
    """Initialize a new game state with demo content."""
    world_time = WorldTime(
        calendar="青岚历",
        season="春",
        day=1,
        period="辰时",
    )

    player_state = PlayerState(
        entity_id="player",
        name="沈青",
        location_id="loc_square",
        flags={"turn_index": 0},
    )

    world_state = WorldState(
        entity_id="world",
        world_id=game_id,
        current_time=world_time,
    )

    scene_state = CurrentSceneState(
        entity_id="scene",
        scene_id="scene_square",
        location_id="loc_square",
        active_actor_ids=["player"],
    )

    canonical_state = state_manager.initialize_game(
        game_id=game_id,
        player_state=player_state,
        world_state=world_state,
        scene_state=scene_state,
    )

    canonical_state.npc_states["npc_senior_sister"] = NPCState(
        entity_id="npc_senior_sister",
        npc_id="npc_senior_sister",
        name="师姐凌月",
        location_id="loc_trial_hall",
        mood="calm",
    )

    canonical_state.location_states["loc_square"] = LocationState(
        entity_id="loc_square",
        location_id="loc_square",
        name="山门广场",
        known_to_player=True,
    )

    canonical_state.location_states["loc_trial_hall"] = LocationState(
        entity_id="loc_trial_hall",
        location_id="loc_trial_hall",
        name="试炼堂",
        known_to_player=True,
    )

    return canonical_state


@router.post("/sessions/{session_id}/turn", response_model=TurnResponse)
def execute_turn(
    session_id: str,
    request: TurnRequest,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """
    Execute a game turn with full transaction support.
    
    The turn follows the deterministic pipeline:
    1. Parse player input
    2. World tick
    3. NPC decisions
    4. Conflict resolution
    5. Validation
    6. Atomic commit
    7. Narration generation
    
    If validation fails, no state changes are committed and an audit error is recorded.
    """
    started_at = time.monotonic()
    session_repo = SessionRepository(db)
    session = session_repo.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    bounded_response = is_mvp_world(db, session.world_id)
    effective_key = request.idempotency_key or str(uuid.uuid4())
    arguments = {
        "session_id": session_id,
        "player_input": request.action,
        "request_fingerprint": request.request_fingerprint,
        "structured_action": (
            request.structured_action.model_dump(exclude_none=True)
            if request.structured_action is not None else None
        ),
    }
    try:
        if bounded_response:
            factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
            # Release this handler's read transaction. Only the worker owns the
            # independent Session used by the authoritative turn service.
            db.rollback()
            result = execute_with_response_deadline(
                execute_turn_service, factory, started_at=started_at,
                idempotency_key=effective_key, **arguments,
            )
        else:
            result = execute_turn_service(db=db, idempotency_key=effective_key, **arguments)

        return TurnResponse(
            turn_index=result.turn_no,
            narration=result.narration,
            recommended_actions=result.recommended_actions,
            world_time=result.world_time,
            player_state=result.player_state,
            events_committed=result.events_committed,
            actions_committed=result.actions_committed,
            validation_passed=result.validation_passed,
            transaction_id=result.transaction_id or "",
            idempotency_key=result.idempotency_key,
            time_advance_result=result.time_advance_result,
            action_resolution=result.action_resolution,
            content_outcome=(
                result.content_outcome if isinstance(result.content_outcome, dict) else None
            ),
        )
    except (TurnResponsePending, TurnReceiptPendingError) as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": e.code, "idempotency_key": e.idempotency_key,
                    "message": "结果待确认，请查询原请求，不要创建新请求重试"},
        )
    except StoryEndedError as e:
        # A post-terminal session refuses new actions read-only: 409 with the
        # saved outcome, never a re-run and never a fresh adjudication.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": e.code, "message": str(e), "outcome": e.outcome},
        )
    except TurnClaimConflictError as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": e.code, "message": str(e)},
        )
    except TurnBudgetExceededError as e:
        # 504 rather than 408: the request was received in full and was valid, so the
        # client is not the slow party. The server acts as a gateway to the model
        # providers, and its configured service-level turn budget elapsed while waiting
        # on that upstream work; the turn is refused before any uncommitted result is
        # persisted, and the same idempotency key can be retried later.
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail={"code": e.code, "message": str(e)},
        )
    except TurnRecoveryIncompleteError as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": e.code, "message": str(e)},
        )
    except LLMConfigurationError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "message": str(e),
                "provider_mode": e.provider_mode,
                "missing_config": e.missing_config,
            },
        )
    except TurnServiceValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": str(e),
                "errors": e.errors,
            },
        )
    except TurnServiceSessionNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )
    except TurnServiceError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        )
    except TurnValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": str(e),
                "errors": e.validation_result.errors,
                "warnings": e.validation_result.warnings,
                "audit_event_id": e.audit_event_id,
            }
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )


class TurnStatusResponse(BaseModel):
    """Read-only claim adjudication for one idempotency key."""

    session_id: str
    idempotency_key: str
    status: str
    transaction_id: Optional[str] = None
    turn_no: Optional[int] = None
    request_fingerprint: Optional[str] = None
    fact_deadline_at: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    model: Optional[str] = None


class LatestTurnStatusResponse(BaseModel):
    """Latest owner-visible pending or committed receipt for a session."""

    session_id: str
    status: str
    idempotency_key: Optional[str] = None
    transaction_id: Optional[str] = None
    turn_no: Optional[int] = None
    request_fingerprint: Optional[str] = None
    fact_deadline_at: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    model: Optional[str] = None


def _public_saved_turn_result(
    db: Session,
    session_id: str,
    claim: TurnTransactionModel,
) -> Optional[Dict[str, Any]]:
    """Project only a complete, persisted player-turn result for recovery.

    A claim marked committed is authoritative even when its receipt snapshot is
    absent or partial. In that case return no result (the caller keeps the key
    locked) rather than synthesizing defaults that could hide committed facts.
    """
    event = (
        db.query(EventLogModel)
        .filter(
            EventLogModel.session_id == session_id,
            EventLogModel.turn_no == claim.turn_no,
            EventLogModel.event_type == "player_turn",
        )
        .one_or_none()
    )
    if event is None or not isinstance(event.result_json, dict):
        return None

    result_json = event.result_json
    snapshot = result_json.get("turn_result_v1")
    if not isinstance(snapshot, dict):
        snapshot = result_json
    required = {
        "world_time",
        "player_state",
        "events_committed",
        "actions_committed",
        "validation_passed",
    }
    if (
        not required.issubset(snapshot)
        or snapshot.get("recovery_status") == "legacy_partial"
        or not isinstance(snapshot.get("world_time"), dict)
        or not isinstance(snapshot.get("player_state"), dict)
        or not isinstance(snapshot.get("validation_passed"), bool)
    ):
        return None

    narration = event.narrative_text
    if not isinstance(narration, str):
        narration = snapshot.get("narration", result_json.get("narration"))
    if not isinstance(narration, str):
        return None

    # This must be the outcome frozen with this receipt. Never read current
    # session state here: it could belong to a later turn than this claim.
    content_outcome = snapshot.get("content_outcome", result_json.get("content_outcome"))

    transaction_id = (
        snapshot.get("transaction_id")
        or result_json.get("transaction_id")
        or claim.id
    )
    return {
        "turn_index": snapshot.get("turn_no", claim.turn_no),
        "narration": narration,
        "recommended_actions": (
            snapshot.get("recommended_actions", result_json.get("recommended_actions", []))
            if isinstance(snapshot.get("recommended_actions", result_json.get("recommended_actions", [])), list)
            else []
        ),
        "world_time": snapshot["world_time"],
        "player_state": snapshot["player_state"],
        "events_committed": snapshot["events_committed"],
        "actions_committed": snapshot["actions_committed"],
        "validation_passed": snapshot["validation_passed"],
        "transaction_id": transaction_id,
        "idempotency_key": claim.idempotency_key,
        "time_advance_result": snapshot.get(
            "time_advance_result", result_json.get("time_advance_result")
        ),
        "action_resolution": snapshot.get(
            "action_resolution", result_json.get("action_resolution")
        ),
        "content_outcome": content_outcome,
    }


def _owner_session_or_404(
    session_id: str,
    current_user: UserModel,
    db: Session,
) -> SessionModel:
    session = SessionRepository(db).get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    return session


@router.get("/sessions/{session_id}/turn-status", response_model=TurnStatusResponse)
def get_turn_status(
    session_id: str,
    idempotency_key: str,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Owner-only, read-only status query for one session + idempotency key.

    GET never claims, replays, generates narration, or repairs data. A committed
    claim without a complete saved result remains committed with ``result=null``.
    """
    _owner_session_or_404(session_id, current_user, db)
    row = (
        db.query(TurnTransactionModel)
        .filter(
            TurnTransactionModel.session_id == session_id,
            TurnTransactionModel.idempotency_key == idempotency_key,
        )
        .one_or_none()
    )
    if row is None:
        return TurnStatusResponse(
            session_id=session_id,
            idempotency_key=idempotency_key,
            status="unknown",
        )

    result_payload = (
        _public_saved_turn_result(db, session_id, row)
        if row.status == "committed"
        else None
    )
    return TurnStatusResponse(
        session_id=session_id,
        idempotency_key=idempotency_key,
        status=str(row.status or "unknown"),
        transaction_id=row.id,
        turn_no=row.turn_no,
        request_fingerprint=row.request_fingerprint,
        fact_deadline_at=row.fact_deadline_at.isoformat() if row.fact_deadline_at else None,
        result=result_payload,
        model=(
            _dispatched_model_for_turn(db, session_id, row)
            if str(row.status or "") == "committed"
            else None
        ),
    )


def _dispatched_model_for_turn(
    db: Session, session_id: str, claim: TurnTransactionModel
) -> Optional[str]:
    """The provider model the committed generation itself wrote, if any.

    Read-only and generation-bound: the snapshot is only accepted when it was
    written for this exact transaction, so a reclaimed attempt can never inherit
    a previous generation's identity evidence (or a failed call's log row).
    """
    if claim.turn_no is None:
        return None
    event = (
        db.query(EventLogModel)
        .filter(
            EventLogModel.session_id == session_id,
            EventLogModel.turn_no == claim.turn_no,
            EventLogModel.event_type == "player_turn",
        )
        .one_or_none()
    )
    if event is None or not isinstance(event.result_json, dict):
        return None
    snapshot = event.result_json.get("turn_result_v1")
    if not isinstance(snapshot, dict):
        return None
    # Fail closed on legacy/unknown provenance: both generations must be exact
    # positive integers and identical, and the snapshot must be the finalized
    # presentation of this transaction.
    claim_generation = claim.fencing_generation
    snapshot_generation = snapshot.get("generation")
    if type(claim_generation) is not int or claim_generation <= 0:
        return None
    if type(snapshot_generation) is not int or snapshot_generation != claim_generation:
        return None
    if snapshot.get("transaction_id") != claim.id:
        return None
    if snapshot.get("turn_no") != claim.turn_no:
        return None
    if snapshot.get("presentation_status") != "finalized":
        return None
    model = snapshot.get("dispatch_model")
    return model if isinstance(model, str) and model.strip() else None


@router.get(
    "/sessions/{session_id}/latest-turn-status",
    response_model=LatestTurnStatusResponse,
)
def get_latest_turn_status(
    session_id: str,
    acknowledged_key: Optional[str] = None,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Return the latest pending/unacknowledged committed receipt, read-only.

    ``acknowledged_key`` lets a client suppress the same already-rendered
    committed receipt. It never suppresses a pending or incomplete committed
    claim. This endpoint never claims, executes, retries or repairs a turn.
    """
    _owner_session_or_404(session_id, current_user, db)
    row = (
        db.query(TurnTransactionModel)
        .filter(
            TurnTransactionModel.session_id == session_id,
            TurnTransactionModel.status.in_(("pending", "committed")),
        )
        .order_by(TurnTransactionModel.turn_no.desc())
        .first()
    )
    if row is None:
        return LatestTurnStatusResponse(session_id=session_id, status="none")

    result_payload = (
        _public_saved_turn_result(db, session_id, row)
        if row.status == "committed"
        else None
    )
    if (
        row.status == "committed"
        and row.idempotency_key == acknowledged_key
        and result_payload is not None
    ):
        return LatestTurnStatusResponse(session_id=session_id, status="none")
    return LatestTurnStatusResponse(
        session_id=session_id,
        status=str(row.status or "unknown"),
        idempotency_key=row.idempotency_key,
        transaction_id=row.id,
        turn_no=row.turn_no,
        request_fingerprint=row.request_fingerprint,
        fact_deadline_at=row.fact_deadline_at.isoformat() if row.fact_deadline_at else None,
        result=result_payload,
        model=(
            _dispatched_model_for_turn(db, session_id, row)
            if str(row.status or "") == "committed"
            else None
        ),
    )


@router.post("/sessions/{session_id}/replay", response_model=ReplayResponse)
def replay_turns(
    session_id: str,
    request: ReplayRequest,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """
    Replay turns from event log to reconstruct canonical state.
    
    Used for:
    - State verification
    - Debugging
    - Recovery from snapshots
    """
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
    
    game_id = f"game_{session_id}"
    event_log_repo = EventLogRepository(db)
    recent_events = event_log_repo.get_recent(session_id, limit=1)
    current_turn = int(getattr(recent_events[0], "turn_no", 0)) if recent_events else 0

    end_turn = request.end_turn if request.end_turn is not None else current_turn

    if end_turn > current_turn:
        end_turn = current_turn
    
    try:
        reconstructed_state = reconstruct_canonical_state(db, session_id)
        if reconstructed_state is None:
            raise ValueError(f"Session not found: {session_id}")

        events = [
            event for event in event_log_repo.get_by_session_ordered(session_id)
            if request.start_turn <= int(getattr(event, "turn_no", 0)) <= end_turn
        ]
        world_state = reconstructed_state.world_state.model_dump()
        global_flags = world_state.get("global_flags")
        if isinstance(global_flags, dict):
            world_state["global_flags"] = {
                key: value
                for key, value in global_flags.items()
                if not (isinstance(key, str) and key.startswith("__"))
            }
        content_visibility = resolve_content_public_visibility(db, session)
        if content_visibility is None:
            # Preserve the legacy/phase-3 historical total-count contract.
            npc_count = len(reconstructed_state.npc_states)
        else:
            npc_count = sum(
                npc_code in content_visibility.perceivable_npc_codes
                for npc_code in reconstructed_state.npc_states
            )
        
        return ReplayResponse(
            game_id=game_id,
            start_turn=request.start_turn,
            end_turn=end_turn,
            reconstructed_state={
                "player_state": reconstructed_state.player_state.model_dump(),
                "world_state": world_state,
                "scene_state": reconstructed_state.current_scene_state.model_dump(),
                "npc_count": npc_count,
                "location_count": len(reconstructed_state.location_states),
            },
            events_replayed=len(events),
        )
    except StateReconstructionError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )


@router.get("/sessions/{session_id}/audit-log")
def get_audit_log(
    session_id: str,
    transaction_id: Optional[str] = None,
    current_user: UserModel = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Get audit log for a session, optionally filtered by transaction."""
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
    
    game_id = f"game_{session_id}"
    event_log_repo = EventLogRepository(db)

    audit_entries = []
    for event in event_log_repo.get_by_session_ordered(session_id):
        result_json_raw = getattr(event, "result_json", None)
        result_json = result_json_raw if isinstance(result_json_raw, dict) else {}
        event_transaction_id = result_json.get("transaction_id")
        if transaction_id and event_transaction_id != transaction_id:
            continue
        occurred_at = getattr(event, "occurred_at", None)
        audit_entries.append({
            "audit_id": str(getattr(event, "id", "")),
            "timestamp": occurred_at.isoformat() if isinstance(occurred_at, datetime) else "",
            "type": str(getattr(event, "event_type", "")),
            "transaction_id": event_transaction_id,
            "errors": result_json.get("validation_errors"),
        })
    
    return {
        "session_id": session_id,
        "game_id": game_id,
        "entries": audit_entries,
        "count": len(audit_entries),
    }
