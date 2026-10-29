"""Regression tests for admission-time fact deadlines across claim generations."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from llm_rpg.core import turn_claim
from llm_rpg.core.request_deadline import activate_mvp_deadline, turn_request_scope
from llm_rpg.core.turn_claim import (
    ClaimRejected,
    ClaimStatus,
    abort_claim,
    commit_claim,
    create_or_resume_claim,
    expire_or_steal_claim,
    heartbeat_claim,
)
from llm_rpg.storage.database import Base
from llm_rpg.storage.models import SessionModel, TurnTransactionModel


@pytest.fixture
def claim_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    db = Session(engine)
    session_id = "claim-deadline-session"
    db.add(SessionModel(id=session_id, user_id="user", world_id="world"))
    db.commit()
    yield db, session_id
    db.close()
    engine.dispose()


def _new_claim(db, session_id, key="request-key", fingerprint="fingerprint", seconds=90.0):
    return create_or_resume_claim(
        db,
        session_id,
        key,
        fingerprint,
        turn_no=1,
        fact_deadline_seconds=seconds,
    )


def _only_claim(db, session_id):
    return db.query(TurnTransactionModel).filter_by(session_id=session_id).one()


@pytest.mark.parametrize("retry_with_same_key", [True, False], ids=["same-key-retry", "new-key-takeover"])
def test_aborted_new_generation_gets_new_deadline_and_fences_old_token(
    claim_db, retry_with_same_key, monkeypatch
):
    db, session_id = claim_db
    initial = _new_claim(db, session_id, seconds=120.0)
    assert initial.status is ClaimStatus.NEW
    old_token = initial.token
    row = _only_claim(db, session_id)
    abort_claim(db, old_token, {"category": "test-abort"})
    db.refresh(row)
    old_deadline = row.fact_deadline_at

    key = "request-key" if retry_with_same_key else "replacement-key"
    fingerprint = "fingerprint" if retry_with_same_key else "replacement-fingerprint"
    server_now = datetime(2030, 1, 2, 3, 4, 5)
    monkeypatch.setattr(turn_claim, "db_now", lambda _session: server_now)
    replacement = create_or_resume_claim(
        db,
        session_id,
        key,
        fingerprint,
        turn_no=1,
        fact_deadline_seconds=24.0,
    )

    db.refresh(row)
    assert replacement.status is ClaimStatus.NEW
    assert replacement.token.generation == old_token.generation + 1
    assert row.fencing_generation == replacement.token.generation
    assert row.fact_deadline_at is not None
    assert row.fact_deadline_at == server_now + timedelta(seconds=24.0)
    assert row.fact_deadline_at != old_deadline
    with pytest.raises(ClaimRejected):
        commit_claim(db, old_token)



def test_expired_pending_takeover_gets_new_deadline_and_fences_old_token(claim_db, monkeypatch):
    db, session_id = claim_db
    initial = _new_claim(db, session_id, seconds=120.0)
    old_token = initial.token
    row = _only_claim(db, session_id)
    old_deadline = row.fact_deadline_at
    row.lease_expires_at = turn_claim.db_now(db) - timedelta(seconds=5)
    db.flush()
    server_now = datetime(2030, 1, 2, 3, 4, 5)
    monkeypatch.setattr(turn_claim, "db_now", lambda _session: server_now)

    replacement = create_or_resume_claim(
        db,
        session_id,
        "replacement-key",
        "replacement-fingerprint",
        turn_no=1,
        fact_deadline_seconds=31.0,
    )

    db.refresh(row)
    assert replacement.status is ClaimStatus.NEW
    assert replacement.token.generation == old_token.generation + 1
    assert row.fact_deadline_at == server_now + timedelta(seconds=31.0)
    assert row.fact_deadline_at != old_deadline
    with pytest.raises(ClaimRejected):
        commit_claim(db, old_token)


def test_active_pending_conflict_and_committed_resume_do_not_extend_deadline(claim_db):
    db, session_id = claim_db
    initial = _new_claim(db, session_id, seconds=40.0)
    row = _only_claim(db, session_id)
    original_deadline = row.fact_deadline_at

    conflict = create_or_resume_claim(
        db,
        session_id,
        "request-key",
        "fingerprint",
        turn_no=1,
        fact_deadline_seconds=300.0,
    )
    db.refresh(row)
    assert conflict.status is ClaimStatus.ACTIVE_CONFLICT
    assert row.fact_deadline_at == original_deadline

    commit_claim(db, initial.token)
    db.refresh(row)
    committed_deadline = row.fact_deadline_at
    resumed = create_or_resume_claim(
        db,
        session_id,
        "request-key",
        "fingerprint",
        turn_no=1,
        fact_deadline_seconds=300.0,
    )
    db.refresh(row)
    assert resumed.status is ClaimStatus.RESUME_COMMITTED
    assert row.fact_deadline_at == committed_deadline == original_deadline


def test_legacy_none_retry_preserves_existing_fact_deadline(claim_db):
    db, session_id = claim_db
    initial = _new_claim(db, session_id, seconds=45.0)
    row = _only_claim(db, session_id)
    original_deadline = row.fact_deadline_at
    abort_claim(db, initial.token, {"category": "test-abort"})

    retry = create_or_resume_claim(
        db, session_id, "request-key", "fingerprint", turn_no=1
    )

    db.refresh(row)
    assert retry.status is ClaimStatus.NEW
    assert retry.token.generation == initial.token.generation + 1
    assert row.fact_deadline_at == original_deadline


def test_legacy_explicit_takeover_without_deadline_keeps_existing_value(claim_db):
    db, session_id = claim_db
    initial = _new_claim(db, session_id, seconds=45.0)
    row = _only_claim(db, session_id)
    original_deadline = row.fact_deadline_at
    row.lease_expires_at = turn_claim.db_now(db) - timedelta(seconds=5)
    db.flush()

    takeover = expire_or_steal_claim(
        db, session_id, "replacement-key", "replacement-fingerprint", 1
    )

    db.refresh(row)
    assert takeover.status is ClaimStatus.NEW
    assert takeover.token.generation == initial.token.generation + 1
    assert row.fact_deadline_at == original_deadline


def test_active_request_deadline_is_re_read_after_lock_and_db_clock(claim_db, monkeypatch):
    db, session_id = claim_db
    server_now = datetime(2030, 1, 2, 3, 4, 5)
    order = []
    original_lock = turn_claim._lock_session

    def tracked_lock(session, claim_session_id):
        original_lock(session, claim_session_id)
        order.append("lock")

    def server_clock(_session):
        order.append("db-clock")
        return server_now

    monkeypatch.setattr(turn_claim, "_lock_session", tracked_lock)
    monkeypatch.setattr(turn_claim, "db_now", server_clock)

    with turn_request_scope(started_at=1.0) as request_deadline:
        activate_mvp_deadline()

        def remaining(phase):
            order.append(f"remaining:{phase}")
            return 12.5

        monkeypatch.setattr(request_deadline, "remaining", remaining)
        outcome = create_or_resume_claim(
            db,
            session_id,
            "request-key",
            "fingerprint",
            turn_no=1,
            fact_deadline_seconds=90.0,
        )

    row = _only_claim(db, session_id)
    assert outcome.status is ClaimStatus.NEW
    assert order[:3] == ["lock", "db-clock", "remaining:fact"]
    assert row.started_at == server_now
    assert row.fact_deadline_at == server_now + timedelta(seconds=12.5)


def test_zero_seconds_is_an_immediate_non_null_deadline(claim_db):
    db, session_id = claim_db
    outcome = _new_claim(db, session_id, seconds=0.0)
    row = _only_claim(db, session_id)

    assert outcome.status is ClaimStatus.NEW
    assert row.fact_deadline_at is not None
    assert row.fact_deadline_at == row.started_at


def test_heartbeat_still_clamps_lease_to_fact_deadline(claim_db, monkeypatch):
    db, session_id = claim_db
    server_now = datetime.now() + timedelta(minutes=2)
    monkeypatch.setattr(turn_claim, "db_now", lambda _session: server_now)
    initial = _new_claim(db, session_id, seconds=10.0)
    row = _only_claim(db, session_id)

    monkeypatch.setattr(
        turn_claim,
        "db_now",
        lambda _session: server_now + timedelta(seconds=5),
    )
    heartbeat_claim(db, initial.token)
    db.refresh(row)

    assert row.fact_deadline_at == server_now + timedelta(seconds=10.0)
    assert row.lease_expires_at <= row.fact_deadline_at
