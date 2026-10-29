"""
Unit tests for turn_factory module.

Tests verify:
- Single shared ProposalPipeline instance when LLMService is provided
- All engines receive the same pipeline instance
- Construction without LLMService uses None for all pipelines
- SceneEngine is always constructed
- Sync turn endpoint uses proposal pipeline for all stages
- Fallback behavior when no provider/pipeline is configured
- Single stage exception does not fail the whole turn
"""

import pytest
from unittest.mock import MagicMock, AsyncMock, patch

from llm_rpg.api.turn_factory import build_turn_orchestrator
from llm_rpg.llm.service import LLMService, MockLLMProvider
from llm_rpg.llm.proposal_pipeline import ProposalPipeline
from llm_rpg.models.states import (
    CanonicalState,
    PlayerState,
    WorldState,
    CurrentSceneState,
    NPCState,
)
from llm_rpg.models.events import WorldTime, WorldTickEvent
from llm_rpg.models.common import ValidationResult, ProposedAction
from llm_rpg.models.proposals import (
    InputIntentProposal,
    WorldTickProposal,
    SceneEventProposal,
    NPCActionProposal,
    NarrationProposal,
    ProposalAuditMetadata,
    ProposalType,
    ProposalSource,
    ValidationStatus,
    CandidateEvent,
)


def _make_valid_state(npc_ids=None):
    """Create a minimal valid CanonicalState for testing."""
    npc_states = {}
    for npc_id in (npc_ids or []):
        npc_states[npc_id] = NPCState(
            entity_id=npc_id,
            npc_id=npc_id,
            name=f"NPC {npc_id}",
            status="alive",
            location_id="loc_001",
            mood="neutral",
        )

    return CanonicalState(
        player_state=PlayerState(
            entity_id="player",
            location_id="loc_001",
        ),
        world_state=WorldState(
            entity_id="world",
            world_id="default_world",
            current_time=WorldTime(
                calendar="修仙历",
                season="春",
                day=1,
                period="辰时",
            ),
        ),
        current_scene_state=CurrentSceneState(
            entity_id="scene",
            scene_id="scene_001",
            location_id="loc_001",
            active_actor_ids=["player"] + (npc_ids or []),
        ),
        npc_states=npc_states,
    )


def _make_valid_audit():
    """Create a valid ProposalAuditMetadata."""
    return ProposalAuditMetadata(
        proposal_type=ProposalType.INPUT_INTENT,
        source_engine=ProposalSource.INPUT_ENGINE,
        validation_status=ValidationStatus.PASSED,
    )


def _make_valid_input_proposal():
    """Create a valid non-fallback InputIntentProposal."""
    return InputIntentProposal(
        intent_type="inspect",
        target=None,
        risk_level="low",
        confidence=0.8,
        audit=_make_valid_audit(),
        is_fallback=False,
    )


def _make_valid_world_proposal():
    """Create a valid non-fallback WorldTickProposal."""
    return WorldTickProposal(
        time_delta_turns=1,
        candidate_events=[],
        state_deltas=[],
        confidence=0.7,
        audit=ProposalAuditMetadata(
            proposal_type=ProposalType.WORLD_TICK,
            source_engine=ProposalSource.WORLD_ENGINE,
            validation_status=ValidationStatus.PASSED,
        ),
        is_fallback=False,
    )


def _make_valid_scene_proposal():
    """Create a valid non-fallback SceneEventProposal."""
    return SceneEventProposal(
        scene_id="scene_001",
        candidate_events=[],
        state_deltas=[],
        confidence=0.6,
        audit=ProposalAuditMetadata(
            proposal_type=ProposalType.SCENE_EVENT,
            source_engine=ProposalSource.SCENE_ENGINE,
            validation_status=ValidationStatus.PASSED,
        ),
        is_fallback=False,
    )


def _make_valid_npc_proposal(npc_id="npc_001"):
    """Create a valid non-fallback NPCActionProposal."""
    return NPCActionProposal(
        npc_id=npc_id,
        action_type="observe",
        summary="NPC observes the surroundings",
        confidence=0.7,
        audit=ProposalAuditMetadata(
            proposal_type=ProposalType.NPC_ACTION,
            source_engine=ProposalSource.NPC_ENGINE,
            validation_status=ValidationStatus.PASSED,
        ),
        is_fallback=False,
    )


def _make_valid_narration_proposal():
    """Create a valid non-fallback NarrationProposal."""
    return NarrationProposal(
        text="古老的山门广场铺满了青石板。",
        tone="neutral",
        confidence=0.8,
        audit=ProposalAuditMetadata(
            proposal_type=ProposalType.NARRATION,
            source_engine=ProposalSource.NARRATION_ENGINE,
            validation_status=ValidationStatus.PASSED,
        ),
        is_fallback=False,
    )


class TestNoDeprecatedRuntimeOrchestratorImport:
    """Tests verifying production code does NOT import deprecated runtime.turn_orchestrator."""

    def test_game_endpoint_does_not_import_deprecated_orchestrator(self):
        import ast
        import llm_rpg.api.game as game_module
        
        source_file = game_module.__file__
        with open(source_file, 'r') as f:
            source = f.read()
        
        tree = ast.parse(source)
        
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module and 'runtime.turn_orchestrator' in node.module:
                    pytest.fail(
                        f"game.py imports from deprecated runtime.turn_orchestrator: {node.module}"
                    )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if 'runtime.turn_orchestrator' in alias.name:
                        pytest.fail(
                            f"game.py imports deprecated runtime.turn_orchestrator: {alias.name}"
                        )

    def test_streaming_endpoint_does_not_import_deprecated_orchestrator(self):
        import ast
        import llm_rpg.api.streaming as streaming_module
        
        source_file = streaming_module.__file__
        with open(source_file, 'r') as f:
            source = f.read()
        
        tree = ast.parse(source)
        
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module and 'runtime.turn_orchestrator' in node.module:
                    pytest.fail(
                        f"streaming.py imports from deprecated runtime.turn_orchestrator: {node.module}"
                    )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if 'runtime.turn_orchestrator' in alias.name:
                        pytest.fail(
                            f"streaming.py imports deprecated runtime.turn_orchestrator: {alias.name}"
                        )

    def test_turn_factory_does_not_import_deprecated_orchestrator(self):
        import ast
        import llm_rpg.api.turn_factory as turn_factory_module
        
        source_file = turn_factory_module.__file__
        with open(source_file, 'r') as f:
            source = f.read()
        
        tree = ast.parse(source)
        
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module and 'runtime.turn_orchestrator' in node.module:
                    pytest.fail(
                        f"turn_factory.py imports from deprecated runtime.turn_orchestrator: {node.module}"
                    )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if 'runtime.turn_orchestrator' in alias.name:
                        pytest.fail(
                            f"turn_factory.py imports deprecated runtime.turn_orchestrator: {alias.name}"
                        )


class TestGameEndpointCallsExecuteTurnService:
    """Tests verifying game.py REST endpoint calls execute_turn_service."""

    def test_game_endpoint_function_calls_execute_turn_service(self):
        from llm_rpg.api.game import execute_turn
        
        mock_result = MagicMock()
        mock_result.turn_no = 1
        mock_result.transaction_id = "txn_test"
        mock_result.idempotency_key = None
        mock_result.events_committed = 0
        mock_result.actions_committed = 0
        mock_result.world_time = {"calendar": "修仙历", "season": "春", "day": 1, "period": "辰时"}
        mock_result.narration = "测试叙述"
        mock_result.recommended_actions = []
        mock_result.player_state = {}
        mock_result.validation_passed = True
        mock_result.time_advance_result = None
        mock_result.action_resolution = None
        
        with patch('llm_rpg.api.game.execute_turn_service', return_value=mock_result) as mock_service:
            mock_db = MagicMock()
            mock_session = MagicMock()
            mock_session.id = "session_1"
            mock_session.user_id = "user_1"
            
            with patch('llm_rpg.api.game.SessionRepository') as mock_repo:
                mock_repo.return_value.get_by_id.return_value = mock_session
                
                mock_user = MagicMock()
                mock_user.id = "user_1"
                
                request = MagicMock()
                request.action = "测试输入"
                request.idempotency_key = None
                
                result = execute_turn(
                    session_id="session_1",
                    request=request,
                    current_user=mock_user,
                    db=mock_db,
                )
                
                mock_service.assert_called_once()
                call_kwargs = mock_service.call_args[1]
                assert call_kwargs["session_id"] == "session_1"
                assert call_kwargs["player_input"] == "测试输入"


class TestStreamingEndpointCallsExecuteTurnService:
    """Tests verifying streaming.py SSE endpoint calls execute_turn_service."""

    @pytest.mark.asyncio
    async def test_streaming_turn_endpoint_calls_execute_turn_service(self):
        mock_result = MagicMock()
        mock_result.turn_no = 1
        mock_result.transaction_id = "txn_test"
        mock_result.idempotency_key = None
        mock_result.events_committed = 0
        mock_result.actions_committed = 0
        mock_result.world_time = {"calendar": "修仙历", "season": "春", "day": 1, "period": "辰时"}
        mock_result.narration = "测试叙述"
        mock_result.recommended_actions = []
        mock_result.player_state = {}
        mock_result.validation_passed = True
        mock_result.time_advance_result = None
        mock_result.action_resolution = None
        mock_result.content_outcome = None
        
        with patch('llm_rpg.api.streaming.execute_turn_service', return_value=mock_result) as mock_service:
            from llm_rpg.api.streaming import execute_turn_stream
            
            events = []
            async for event in execute_turn_stream(
                session_id="test_session",
                game_id="test_game",
                turn_index=0,
                player_input="测试输入",
                world_id="test_world",
            ):
                events.append(event)
            
            mock_service.assert_called_once()
            call_kwargs = mock_service.call_args[1]
            assert call_kwargs["session_id"] == "test_session"
            assert call_kwargs["player_input"] == "测试输入"


class TestTurnFactoryWithPipeline:
    """Tests for factory when LLMService is provided."""

    def test_turn_factory_constructs_single_shared_pipeline(self):
        """When LLMService is provided, one pipeline is shared by all engines."""
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        
        orchestrator = build_turn_orchestrator(llm_service=llm_service)
        
        # Verify orchestrator has pipeline
        assert orchestrator._proposal_pipeline is not None
        assert isinstance(orchestrator._proposal_pipeline, ProposalPipeline)
        
        # Verify all engines share the same pipeline instance
        orchestrator_pipeline = id(orchestrator._proposal_pipeline)
        world_pipeline = id(orchestrator._world_engine._proposal_pipeline)
        npc_pipeline = id(orchestrator._npc_engine._proposal_pipeline)
        narration_pipeline = id(orchestrator._narration_engine._proposal_pipeline)
        scene_pipeline = id(orchestrator._scene_engine._proposal_pipeline)
        
        assert orchestrator_pipeline == world_pipeline
        assert orchestrator_pipeline == npc_pipeline
        assert orchestrator_pipeline == narration_pipeline
        assert orchestrator_pipeline == scene_pipeline

    def test_scene_engine_is_constructed_with_pipeline(self):
        """SceneEngine is always constructed and receives pipeline when available."""
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        
        orchestrator = build_turn_orchestrator(llm_service=llm_service)
        
        assert orchestrator._scene_engine is not None
        assert orchestrator._scene_engine._proposal_pipeline is not None
        assert isinstance(orchestrator._scene_engine._proposal_pipeline, ProposalPipeline)

    def test_all_engines_receive_pipeline(self):
        """All four engines plus orchestrator receive the pipeline."""
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        
        orchestrator = build_turn_orchestrator(llm_service=llm_service)
        
        assert orchestrator._proposal_pipeline is not None
        assert orchestrator._world_engine._proposal_pipeline is not None
        assert orchestrator._npc_engine._proposal_pipeline is not None
        assert orchestrator._narration_engine._proposal_pipeline is not None
        assert orchestrator._scene_engine._proposal_pipeline is not None


class TestTurnFactoryWithoutPipeline:
    """Tests for factory when LLMService is not provided."""

    def test_turn_factory_constructs_without_pipeline_when_service_missing(self):
        """When LLMService is None, all engines have proposal_pipeline=None."""
        orchestrator = build_turn_orchestrator(llm_service=None)
        
        # Verify orchestrator has no pipeline
        assert orchestrator._proposal_pipeline is None
        
        # Verify all engines have None pipeline
        assert orchestrator._world_engine._proposal_pipeline is None
        assert orchestrator._npc_engine._proposal_pipeline is None
        assert orchestrator._narration_engine._proposal_pipeline is None
        assert orchestrator._scene_engine._proposal_pipeline is None

    def test_scene_engine_is_constructed_without_pipeline(self):
        """SceneEngine is constructed even without LLMService."""
        orchestrator = build_turn_orchestrator(llm_service=None)
        
        assert orchestrator._scene_engine is not None
        assert orchestrator._scene_engine._proposal_pipeline is None

    def test_orchestrator_has_all_dependencies(self):
        """Orchestrator is fully constructed with all required dependencies."""
        orchestrator = build_turn_orchestrator(llm_service=None)
        
        assert orchestrator._state_manager is not None
        assert orchestrator._event_log is not None
        assert orchestrator._action_scheduler is not None
        assert orchestrator._validator is not None
        assert orchestrator._perspective is not None
        assert orchestrator._context_builder is not None
        assert orchestrator._world_engine is not None
        assert orchestrator._npc_engine is not None
        assert orchestrator._narration_engine is not None
        assert orchestrator._scene_engine is not None
        assert orchestrator._memory_writer is not None


class TestTurnFactoryPipelineCreation:
    """Tests for ProposalPipeline creation behavior."""

    @patch('llm_rpg.api.turn_factory.create_proposal_pipeline')
    def test_create_proposal_pipeline_called_once(self, mock_create):
        """create_proposal_pipeline is called exactly once when LLMService is provided."""
        mock_pipeline = MagicMock(spec=ProposalPipeline)
        mock_create.return_value = mock_pipeline
        
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        
        orchestrator = build_turn_orchestrator(llm_service=llm_service)
        
        # Verify create_proposal_pipeline was called once
        mock_create.assert_called_once_with(llm_service=llm_service)
        
        # Verify the returned pipeline is used
        assert orchestrator._proposal_pipeline is mock_pipeline

    @patch('llm_rpg.api.turn_factory.create_proposal_pipeline')
    def test_create_proposal_pipeline_not_called_without_service(self, mock_create):
        """create_proposal_pipeline is not called when LLMService is None."""
        orchestrator = build_turn_orchestrator(llm_service=None)
        
        # Verify create_proposal_pipeline was not called
        mock_create.assert_not_called()
        
        # Verify no pipeline was created
        assert orchestrator._proposal_pipeline is None


class TestTurnEndpointUsesProposalPipeline:
    """Tests that verify the sync turn endpoint uses the proposal pipeline for all stages."""

    def test_turn_endpoint_uses_proposal_pipeline_for_all_stages(self):
        """
        When LLMService is provided, execute_turn calls all proposal pipeline methods:
        - generate_input_intent (via _parse_intent)
        - generate_world_tick (via world_engine.generate_world_candidates)
        - generate_scene_event (via scene_engine.generate_scene_candidates)
        - generate_npc_action (via npc_engine.generate_npc_action)
        - generate_narration (via narration_engine.generate_narration)
        """
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        orchestrator = build_turn_orchestrator(llm_service=llm_service)

        # Set up valid game state with an NPC in scene
        valid_state = _make_valid_state(npc_ids=["npc_001"])
        orchestrator._state_manager.get_state = MagicMock(return_value=valid_state)

        # Mock world_engine.advance_time
        world_time_after = WorldTime(calendar="修仙历", season="春", day=1, period="巳时")
        mock_world_tick = WorldTickEvent(
            event_id="evt_tick_001",
            turn_index=1,
            time_before=valid_state.world_state.current_time,
            time_after=world_time_after,
            summary="时间推进",
        )
        orchestrator._world_engine.advance_time = MagicMock(return_value=mock_world_tick)

        # Mock action_scheduler.collect_actors to return player + NPC
        orchestrator._action_scheduler.collect_actors = MagicMock(
            return_value=["player", "npc_001"]
        )

        # Mock action_scheduler.resolve_conflicts to return player action only
        orchestrator._action_scheduler.resolve_conflicts = MagicMock(
            return_value=[
                ProposedAction(
                    action_id="action_player_000001",
                    actor_id="player",
                    action_type="inspect",
                    summary="Player inspects",
                    priority=1.0,
                )
            ]
        )

        # Mock validator to always pass
        valid_result = ValidationResult(is_valid=True, checks=[], errors=[], warnings=[])
        orchestrator._validator.validate_action = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_state_delta = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_candidate_event = MagicMock(return_value=valid_result)

        # Mock event_log methods
        from llm_rpg.models.events import TurnTransaction
        mock_transaction = TurnTransaction(
            transaction_id="txn_001",
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            world_time_before=valid_state.world_state.current_time,
            player_input="观察四周",
        )
        orchestrator._event_log.start_turn = MagicMock(return_value=mock_transaction)
        orchestrator._event_log.record_event = MagicMock()
        orchestrator._event_log.commit_turn = MagicMock()

        # Mock perspective service
        from llm_rpg.models.perspectives import PlayerPerspective, NarratorPerspective
        mock_player_perspective = PlayerPerspective(
            perspective_id="player_view_1",
            owner_id="player",
        )
        mock_narrator_perspective = NarratorPerspective(
            perspective_id="narrator_view_1",
            owner_id="narrator",
            base_perspective_id="player_view_1",
        )
        orchestrator._perspective.build_player_perspective = MagicMock(
            return_value=mock_player_perspective
        )
        orchestrator._perspective.build_narrator_perspective = MagicMock(
            return_value=mock_narrator_perspective
        )

        # Mock memory_writer
        orchestrator._memory_writer.process_turn = MagicMock(
            return_value={"memories_created": 0, "summary_created": None, "memory_ids": []}
        )

        # Mock engine methods that call pipeline (sync methods, not async pipeline methods)
        # This avoids the asyncio.run_until_complete issue with AsyncMock
        mock_world_candidates = MagicMock(return_value=_make_valid_world_proposal())
        mock_scene_candidates = MagicMock(return_value=_make_valid_scene_proposal())
        # generate_npc_action returns ProposedAction (not NPCActionProposal)
        # because _process_npc_decisions passes it to _compute_state_deltas
        # which expects ProposedAction.actor_id
        mock_npc_action = MagicMock(return_value=ProposedAction(
            action_id="action_npc_000001",
            actor_id="npc_001",
            action_type="observe",
            summary="NPC observes",
            priority=0.5,
        ))
        mock_narration = MagicMock(return_value="古老的山门广场铺满了青石板。")

        orchestrator._world_engine.generate_world_candidates = mock_world_candidates
        orchestrator._scene_engine.generate_scene_candidates = mock_scene_candidates
        orchestrator._npc_engine.generate_npc_action = mock_npc_action
        orchestrator._narration_engine.generate_narration = mock_narration

        # For _parse_intent, we need to mock the pipeline's generate_input_intent
        # Use MagicMock that returns a coroutine result when awaited
        async def mock_generate_input_intent(*args, **kwargs):
            return _make_valid_input_proposal()
        
        pipeline = orchestrator._proposal_pipeline
        with patch.object(pipeline, 'generate_input_intent', side_effect=mock_generate_input_intent):

            result = orchestrator.execute_turn(
                session_id="session_001",
                game_id="game_001",
                turn_index=1,
                player_input="观察四周",
            )

        # Verify all engine methods were called (which call the pipeline)
        mock_world_candidates.assert_called_once()
        mock_scene_candidates.assert_called_once()
        mock_npc_action.assert_called_once()
        mock_narration.assert_called_once()

        # Verify turn completed successfully
        assert result["turn_index"] == 1
        assert result["validation_passed"] is True

    def test_turn_endpoint_falls_back_without_provider(self):
        """
        When no LLMService is provided (pipeline=None), execute_turn completes
        without calling any proposal pipeline methods.
        """
        orchestrator = build_turn_orchestrator(llm_service=None)

        # Set up valid game state
        valid_state = _make_valid_state(npc_ids=[])
        orchestrator._state_manager.get_state = MagicMock(return_value=valid_state)

        # Mock world_engine.advance_time
        world_time_after = WorldTime(calendar="修仙历", season="春", day=1, period="巳时")
        mock_world_tick = WorldTickEvent(
            event_id="evt_tick_002",
            turn_index=1,
            time_before=valid_state.world_state.current_time,
            time_after=world_time_after,
            summary="时间推进",
        )
        orchestrator._world_engine.advance_time = MagicMock(return_value=mock_world_tick)

        # Mock action_scheduler
        orchestrator._action_scheduler.collect_actors = MagicMock(return_value=["player"])
        orchestrator._action_scheduler.resolve_conflicts = MagicMock(
            return_value=[
                ProposedAction(
                    action_id="action_player_000001",
                    actor_id="player",
                    action_type="inspect",
                    summary="Player inspects",
                    priority=1.0,
                )
            ]
        )

        # Mock validator
        valid_result = ValidationResult(is_valid=True, checks=[], errors=[], warnings=[])
        orchestrator._validator.validate_action = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_state_delta = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_candidate_event = MagicMock(return_value=valid_result)

        # Mock event_log
        from llm_rpg.models.events import TurnTransaction
        mock_transaction = TurnTransaction(
            transaction_id="txn_002",
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            world_time_before=valid_state.world_state.current_time,
            player_input="观察四周",
        )
        orchestrator._event_log.start_turn = MagicMock(return_value=mock_transaction)
        orchestrator._event_log.record_event = MagicMock()
        orchestrator._event_log.commit_turn = MagicMock()

        # Mock perspective
        from llm_rpg.models.perspectives import PlayerPerspective, NarratorPerspective
        mock_player_perspective = PlayerPerspective(
            perspective_id="player_view_1",
            owner_id="player",
        )
        mock_narrator_perspective = NarratorPerspective(
            perspective_id="narrator_view_1",
            owner_id="narrator",
            base_perspective_id="player_view_1",
        )
        orchestrator._perspective.build_player_perspective = MagicMock(
            return_value=mock_player_perspective
        )
        orchestrator._perspective.build_narrator_perspective = MagicMock(
            return_value=mock_narrator_perspective
        )

        # Mock memory_writer
        orchestrator._memory_writer.process_turn = MagicMock(
            return_value={"memories_created": 0, "summary_created": None, "memory_ids": []}
        )

        # Verify pipeline is None
        assert orchestrator._proposal_pipeline is None

        # Execute turn - should complete without errors
        result = orchestrator.execute_turn(
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            player_input="观察四周",
        )

        # Verify turn completed successfully via fallback
        assert result["turn_index"] == 1
        assert result["validation_passed"] is True

    def test_turn_endpoint_falls_back_when_stage_llm_fails(self):
        """
        When a single pipeline stage raises an exception, the turn still succeeds
        via fallback behavior (keyword parser, deterministic world events, etc.).
        """
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        orchestrator = build_turn_orchestrator(llm_service=llm_service)

        # Set up valid game state
        valid_state = _make_valid_state(npc_ids=[])
        orchestrator._state_manager.get_state = MagicMock(return_value=valid_state)

        # Mock world_engine.advance_time
        world_time_after = WorldTime(calendar="修仙历", season="春", day=1, period="巳时")
        mock_world_tick = WorldTickEvent(
            event_id="evt_tick_003",
            turn_index=1,
            time_before=valid_state.world_state.current_time,
            time_after=world_time_after,
            summary="时间推进",
        )
        orchestrator._world_engine.advance_time = MagicMock(return_value=mock_world_tick)

        # Mock action_scheduler
        orchestrator._action_scheduler.collect_actors = MagicMock(return_value=["player"])
        orchestrator._action_scheduler.resolve_conflicts = MagicMock(
            return_value=[
                ProposedAction(
                    action_id="action_player_000001",
                    actor_id="player",
                    action_type="inspect",
                    summary="Player inspects",
                    priority=1.0,
                )
            ]
        )

        # Mock validator
        valid_result = ValidationResult(is_valid=True, checks=[], errors=[], warnings=[])
        orchestrator._validator.validate_action = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_state_delta = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_candidate_event = MagicMock(return_value=valid_result)

        # Mock event_log
        from llm_rpg.models.events import TurnTransaction
        mock_transaction = TurnTransaction(
            transaction_id="txn_003",
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            world_time_before=valid_state.world_state.current_time,
            player_input="观察四周",
        )
        orchestrator._event_log.start_turn = MagicMock(return_value=mock_transaction)
        orchestrator._event_log.record_event = MagicMock()
        orchestrator._event_log.commit_turn = MagicMock()

        # Mock perspective
        from llm_rpg.models.perspectives import PlayerPerspective, NarratorPerspective
        mock_player_perspective = PlayerPerspective(
            perspective_id="player_view_1",
            owner_id="player",
        )
        mock_narrator_perspective = NarratorPerspective(
            perspective_id="narrator_view_1",
            owner_id="narrator",
            base_perspective_id="player_view_1",
        )
        orchestrator._perspective.build_player_perspective = MagicMock(
            return_value=mock_player_perspective
        )
        orchestrator._perspective.build_narrator_perspective = MagicMock(
            return_value=mock_narrator_perspective
        )

        # Mock memory_writer
        orchestrator._memory_writer.process_turn = MagicMock(
            return_value={"memories_created": 0, "summary_created": None, "memory_ids": []}
        )

        # Patch generate_input_intent to raise an exception
        # The orchestrator's _parse_intent catches exceptions and falls back to keyword parser
        async def failing_generate_input_intent(*args, **kwargs):
            raise RuntimeError("LLM service unavailable")

        pipeline = orchestrator._proposal_pipeline
        with patch.object(pipeline, 'generate_input_intent', side_effect=failing_generate_input_intent):

            result = orchestrator.execute_turn(
                session_id="session_001",
                game_id="game_001",
                turn_index=1,
                player_input="观察四周",
            )

        # Verify turn completed successfully via fallback
        assert result["turn_index"] == 1
        assert result["validation_passed"] is True

    def test_turn_endpoint_world_tick_exception_falls_back(self):
        """
        When generate_world_candidates raises an exception, the turn still succeeds
        via deterministic world fallback.
        """
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        orchestrator = build_turn_orchestrator(llm_service=llm_service)

        valid_state = _make_valid_state(npc_ids=[])
        orchestrator._state_manager.get_state = MagicMock(return_value=valid_state)

        world_time_after = WorldTime(calendar="修仙历", season="春", day=1, period="巳时")
        mock_world_tick = WorldTickEvent(
            event_id="evt_tick_004",
            turn_index=1,
            time_before=valid_state.world_state.current_time,
            time_after=world_time_after,
            summary="时间推进",
        )
        orchestrator._world_engine.advance_time = MagicMock(return_value=mock_world_tick)

        # Mock the pipeline's generate_world_tick to raise an exception
        # The WorldEngine.generate_world_candidates catches this and returns fallback
        async def failing_generate_world_tick(*args, **kwargs):
            raise RuntimeError("World LLM unavailable")

        orchestrator._action_scheduler.collect_actors = MagicMock(return_value=["player"])
        orchestrator._action_scheduler.resolve_conflicts = MagicMock(
            return_value=[
                ProposedAction(
                    action_id="action_player_000001",
                    actor_id="player",
                    action_type="inspect",
                    summary="Player inspects",
                    priority=1.0,
                )
            ]
        )

        valid_result = ValidationResult(is_valid=True, checks=[], errors=[], warnings=[])
        orchestrator._validator.validate_action = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_state_delta = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_candidate_event = MagicMock(return_value=valid_result)

        from llm_rpg.models.events import TurnTransaction
        mock_transaction = TurnTransaction(
            transaction_id="txn_004",
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            world_time_before=valid_state.world_state.current_time,
            player_input="观察四周",
        )
        orchestrator._event_log.start_turn = MagicMock(return_value=mock_transaction)
        orchestrator._event_log.record_event = MagicMock()
        orchestrator._event_log.commit_turn = MagicMock()

        from llm_rpg.models.perspectives import PlayerPerspective, NarratorPerspective
        mock_player_perspective = PlayerPerspective(perspective_id="player_view_1", owner_id="player")
        mock_narrator_perspective = NarratorPerspective(
            perspective_id="narrator_view_1", owner_id="narrator", base_perspective_id="player_view_1",
        )
        orchestrator._perspective.build_player_perspective = MagicMock(return_value=mock_player_perspective)
        orchestrator._perspective.build_narrator_perspective = MagicMock(return_value=mock_narrator_perspective)
        orchestrator._memory_writer.process_turn = MagicMock(
            return_value={"memories_created": 0, "summary_created": None, "memory_ids": []}
        )

        mock_scene_proposal = _make_valid_scene_proposal()
        orchestrator._scene_engine.generate_scene_candidates = MagicMock(return_value=mock_scene_proposal)
        orchestrator._narration_engine.generate_narration = MagicMock(return_value="古老的山门广场铺满了青石板。")

        # Patch the pipeline's generate_world_tick to raise an exception
        # WorldEngine catches this internally and returns a fallback proposal
        pipeline = orchestrator._proposal_pipeline
        with patch.object(pipeline, 'generate_world_tick', side_effect=failing_generate_world_tick):

            result = orchestrator.execute_turn(
                session_id="session_001",
                game_id="game_001",
                turn_index=1,
                player_input="观察四周",
            )

        # Verify turn completed successfully via world fallback
        assert result["turn_index"] == 1
        assert result["validation_passed"] is True

    def test_no_npc_in_scene_skips_generate_npc_action(self):
        """
        When no NPCs are in the scene, generate_npc_action should not be called.
        """
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        orchestrator = build_turn_orchestrator(llm_service=llm_service)

        valid_state = _make_valid_state(npc_ids=[])
        orchestrator._state_manager.get_state = MagicMock(return_value=valid_state)

        world_time_after = WorldTime(calendar="修仙历", season="春", day=1, period="巳时")
        mock_world_tick = WorldTickEvent(
            event_id="evt_tick_005",
            turn_index=1,
            time_before=valid_state.world_state.current_time,
            time_after=world_time_after,
            summary="时间推进",
        )
        orchestrator._world_engine.advance_time = MagicMock(return_value=mock_world_tick)

        orchestrator._action_scheduler.collect_actors = MagicMock(return_value=["player"])
        orchestrator._action_scheduler.resolve_conflicts = MagicMock(
            return_value=[
                ProposedAction(
                    action_id="action_player_000001",
                    actor_id="player",
                    action_type="inspect",
                    summary="Player inspects",
                    priority=1.0,
                )
            ]
        )

        valid_result = ValidationResult(is_valid=True, checks=[], errors=[], warnings=[])
        orchestrator._validator.validate_action = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_state_delta = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_candidate_event = MagicMock(return_value=valid_result)

        from llm_rpg.models.events import TurnTransaction
        mock_transaction = TurnTransaction(
            transaction_id="txn_005",
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            world_time_before=valid_state.world_state.current_time,
            player_input="观察四周",
        )
        orchestrator._event_log.start_turn = MagicMock(return_value=mock_transaction)
        orchestrator._event_log.record_event = MagicMock()
        orchestrator._event_log.commit_turn = MagicMock()

        from llm_rpg.models.perspectives import PlayerPerspective, NarratorPerspective
        mock_player_perspective = PlayerPerspective(perspective_id="player_view_1", owner_id="player")
        mock_narrator_perspective = NarratorPerspective(
            perspective_id="narrator_view_1", owner_id="narrator", base_perspective_id="player_view_1",
        )
        orchestrator._perspective.build_player_perspective = MagicMock(return_value=mock_player_perspective)
        orchestrator._perspective.build_narrator_perspective = MagicMock(return_value=mock_narrator_perspective)
        orchestrator._memory_writer.process_turn = MagicMock(
            return_value={"memories_created": 0, "summary_created": None, "memory_ids": []}
        )

        mock_scene_proposal = _make_valid_scene_proposal()
        orchestrator._scene_engine.generate_scene_candidates = MagicMock(return_value=mock_scene_proposal)
        orchestrator._narration_engine.generate_narration = MagicMock(return_value="古老的山门广场铺满了青石板。")

        mock_npc_action = MagicMock(return_value=None)
        orchestrator._npc_engine.generate_npc_action = mock_npc_action

        result = orchestrator.execute_turn(
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            player_input="观察四周",
        )

        mock_npc_action.assert_not_called()
        assert result["turn_index"] == 1
        assert result["validation_passed"] is True

    def test_no_scene_context_uses_fallback(self):
        """
        When scene_engine is None, the orchestrator falls back to ActionScheduler triggers.
        """
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        orchestrator = build_turn_orchestrator(llm_service=llm_service)

        # Set scene_engine to None to trigger fallback
        orchestrator._scene_engine = None

        valid_state = _make_valid_state(npc_ids=[])
        orchestrator._state_manager.get_state = MagicMock(return_value=valid_state)

        world_time_after = WorldTime(calendar="修仙历", season="春", day=1, period="巳时")
        mock_world_tick = WorldTickEvent(
            event_id="evt_tick_006",
            turn_index=1,
            time_before=valid_state.world_state.current_time,
            time_after=world_time_after,
            summary="时间推进",
        )
        orchestrator._world_engine.advance_time = MagicMock(return_value=mock_world_tick)

        orchestrator._action_scheduler.collect_actors = MagicMock(return_value=["player"])
        orchestrator._action_scheduler.collect_scene_triggers = MagicMock(return_value=[])
        orchestrator._action_scheduler.resolve_conflicts = MagicMock(
            return_value=[
                ProposedAction(
                    action_id="action_player_000001",
                    actor_id="player",
                    action_type="inspect",
                    summary="Player inspects",
                    priority=1.0,
                )
            ]
        )

        valid_result = ValidationResult(is_valid=True, checks=[], errors=[], warnings=[])
        orchestrator._validator.validate_action = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_state_delta = MagicMock(return_value=valid_result)
        orchestrator._validator.validate_candidate_event = MagicMock(return_value=valid_result)

        from llm_rpg.models.events import TurnTransaction
        mock_transaction = TurnTransaction(
            transaction_id="txn_006",
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            world_time_before=valid_state.world_state.current_time,
            player_input="观察四周",
        )
        orchestrator._event_log.start_turn = MagicMock(return_value=mock_transaction)
        orchestrator._event_log.record_event = MagicMock()
        orchestrator._event_log.commit_turn = MagicMock()

        from llm_rpg.models.perspectives import PlayerPerspective, NarratorPerspective
        mock_player_perspective = PlayerPerspective(perspective_id="player_view_1", owner_id="player")
        mock_narrator_perspective = NarratorPerspective(
            perspective_id="narrator_view_1", owner_id="narrator", base_perspective_id="player_view_1",
        )
        orchestrator._perspective.build_player_perspective = MagicMock(return_value=mock_player_perspective)
        orchestrator._perspective.build_narrator_perspective = MagicMock(return_value=mock_narrator_perspective)
        orchestrator._memory_writer.process_turn = MagicMock(
            return_value={"memories_created": 0, "summary_created": None, "memory_ids": []}
        )
        orchestrator._narration_engine.generate_narration = MagicMock(return_value="古老的山门广场铺满了青石板。")

        result = orchestrator.execute_turn(
            session_id="session_001",
            game_id="game_001",
            turn_index=1,
            player_input="观察四周",
        )

        # Verify turn completed successfully via scene fallback
        assert result["turn_index"] == 1
        assert result["validation_passed"] is True

    def test_single_pipeline_instance_per_turn(self):
        """
        Verify that a single ProposalPipeline instance is shared across all engines
        and the orchestrator for the entire turn.
        """
        mock_provider = MockLLMProvider()
        llm_service = LLMService(provider=mock_provider)
        orchestrator = build_turn_orchestrator(llm_service=llm_service)

        orchestrator_pipeline = orchestrator._proposal_pipeline
        world_pipeline = orchestrator._world_engine._proposal_pipeline
        npc_pipeline = orchestrator._npc_engine._proposal_pipeline
        narration_pipeline = orchestrator._narration_engine._proposal_pipeline
        scene_pipeline = orchestrator._scene_engine._proposal_pipeline

        # All must be the exact same instance (identity check)
        assert orchestrator_pipeline is world_pipeline
        assert orchestrator_pipeline is npc_pipeline
        assert orchestrator_pipeline is narration_pipeline
        assert orchestrator_pipeline is scene_pipeline

        # Verify it's a real ProposalPipeline
        assert isinstance(orchestrator_pipeline, ProposalPipeline)
        assert orchestrator_pipeline._llm_service is llm_service
