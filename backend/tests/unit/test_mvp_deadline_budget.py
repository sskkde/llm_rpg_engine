"""Production-entry regressions for post-commit phases and unknown receipts."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from llm_rpg.core import request_deadline, turn_service
from llm_rpg.core.content_publish_service import publish_content_pack_version
from llm_rpg.core.playthrough_instance_service import create_content_v1_instance
from llm_rpg.core.request_deadline import (
    activate_mvp_deadline,
    current_request_deadline,
    remaining_provider_timeout,
    response_deadline_scope,
    turn_request_scope,
)
from llm_rpg.storage.database import Base
from llm_rpg.storage.models import TurnTransactionModel, UserModel


@pytest.fixture
def mvp_session():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        user = UserModel(id=uuid.uuid4().hex, username=f"deadline-{uuid.uuid4().hex}", is_admin=False)
        db.add(user)
        db.commit()
        pack = Path(__file__).resolve().parents[3] / "content_packs/qingyun_trial_mvp"
        version = publish_content_pack_version(db, pack_dir=pack)
        instance = create_content_v1_instance(db, user_id=user.id, version_id=version.version_id)
        yield db, instance["session_id"]
    engine.dispose()


def test_response_phase_uses_remaining_115s_for_database_but_forbids_models(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(request_deadline.time, "monotonic", lambda: clock[0])
    parameters = []

    class Connection:
        dialect = SimpleNamespace(name="postgresql")

        def execute(self, statement, values):
            parameters.append(values)

    with turn_request_scope(started_at=0):
        activate_mvp_deadline()
        clock[0] = 95.0
        assert current_request_deadline().remaining("fact") == 0
        with response_deadline_scope():
            turn_service._configure_deadline_transaction(Connection())
            assert parameters[-1] == {"statement": "20000", "lock": "5000"}
            with pytest.raises(RuntimeError, match="response-only"):
                remaining_provider_timeout(30)
        assert current_request_deadline().phase == "fact"
    assert current_request_deadline() is None


def test_production_postcommit_finalize_runs_under_response_phase(mvp_session, monkeypatch):
    db, session_id = mvp_session
    clock = [0.0]
    phases = []
    original_finalize = turn_service._finalize_turn_presentation
    monkeypatch.setattr(request_deadline.time, "monotonic", lambda: clock[0])

    def narrate(**kwargs):
        assert current_request_deadline().phase == "presentation"
        clock[0] = 100.0
        return turn_service.LLMStageResult(
            stage_name="narration", enabled=True, timeout=30, accepted=True,
            parsed_proposal={"text": "山门前的风依然轻柔。"},
        )

    def finalize(*args, **kwargs):
        phases.append(current_request_deadline().phase)
        assert current_request_deadline().remaining() == 15
        return original_finalize(*args, **kwargs)

    monkeypatch.setattr(turn_service, "_execute_narration_stage", narrate)
    monkeypatch.setattr(turn_service, "_finalize_turn_presentation", finalize)
    result = turn_service.execute_turn_service(
        db, session_id, "等待一分钟", idempotency_key="phase-key", use_mock=True,
        request_started_at=0,
        structured_action={"action_type": "wait", "params": {"duration_minutes": 1}},
    )
    assert phases == ["response"]
    assert result.presentation_version == 1
    assert result.narration == "山门前的风依然轻柔。"
    saved = turn_service._get_existing_turn_result(db, session_id, result.turn_no)
    assert saved.narration == result.narration
    assert current_request_deadline() is None


def test_commit_success_then_unknown_probe_returns_pending_without_abort(mvp_session, monkeypatch):
    db, session_id = mvp_session
    original_commit = db.commit
    raised = []
    abort_calls = []

    def uncertain_commit():
        original_commit()
        if db.info.get("turn_write_buffer") is not None and not raised:
            raised.append(True)
            raise RuntimeError("connection lost while reading commit receipt")

    monkeypatch.setattr(db, "commit", uncertain_commit)
    monkeypatch.setattr(turn_service, "_claim_row_is_committed", lambda *args: None)
    monkeypatch.setattr(turn_service, "abort_claim", lambda *args, **kwargs: abort_calls.append(args))
    with pytest.raises(turn_service.TurnReceiptPendingError) as failure:
        turn_service.execute_turn_service(
            db, session_id, "等待一分钟", idempotency_key="unknown-receipt-key", use_mock=True,
            structured_action={"action_type": "wait", "params": {"duration_minutes": 1}},
        )
    assert failure.value.idempotency_key == "unknown-receipt-key"
    assert failure.value.code == "turn_pending"
    assert raised == [True]
    assert abort_calls == []
    row = db.query(TurnTransactionModel).filter_by(
        session_id=session_id, idempotency_key="unknown-receipt-key",
    ).one()
    assert row.status == "committed"
    assert turn_service._get_existing_turn_result(db, session_id, row.turn_no) is not None


def test_receipt_read_and_rollback_errors_are_unknown_not_false():
    class BrokenDatabase:
        def rollback(self):
            raise RuntimeError("connection unavailable")

        def query(self, *args):
            raise RuntimeError("database read unavailable")

    token = SimpleNamespace(transaction_id="tx", session_id="session")
    assert turn_service._claim_row_is_committed(BrokenDatabase(), token) is None
