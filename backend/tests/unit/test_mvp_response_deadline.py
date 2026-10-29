"""Response-edge tests: timeout reports uncertainty, never closes a running worker."""
from __future__ import annotations

import threading
import time

import pytest

from llm_rpg.core.request_deadline import current_request_deadline
from llm_rpg.core.turn_response import TurnResponsePending, execute_with_response_deadline


class OwnedSession:
    def __init__(self):
        self.closed = threading.Event()

    def close(self):
        self.closed.set()


def test_expired_response_does_not_start_new_execution():
    called = []
    with pytest.raises(TurnResponsePending) as failure:
        execute_with_response_deadline(
            lambda **kwargs: called.append(kwargs),
            OwnedSession,
            started_at=time.monotonic() - 10,
            response_seconds=1,
            idempotency_key="expired-key",
        )
    assert failure.value.idempotency_key == "expired-key"
    assert called == []


def test_pending_receipt_keeps_worker_session_alive_until_worker_really_stops():
    entered = threading.Event()
    release = threading.Event()
    worker = OwnedSession()
    calls = []

    def execute(**kwargs):
        calls.append(kwargs)
        entered.set()
        assert release.wait(3)
        return {"committed": True}

    try:
        with pytest.raises(TurnResponsePending) as failure:
            execute_with_response_deadline(
                execute,
                lambda: worker,
                started_at=time.monotonic(),
                response_seconds=0.05,
                idempotency_key="same-key",
                session_id="session-one",
                player_input="等待一分钟",
            )
        assert entered.is_set()
        assert not worker.closed.is_set()
        assert failure.value.code == "turn_pending"
        assert failure.value.idempotency_key == "same-key"
        assert len(calls) == 1
        assert calls[0]["idempotency_key"] == "same-key"
    finally:
        release.set()
        assert worker.closed.wait(3)


def test_complete_response_preserves_result_and_closes_its_own_session():
    worker = OwnedSession()
    result = {"transaction_id": "tx-one", "content_outcome": {"status": "succeeded"}}
    actual = execute_with_response_deadline(
        lambda **kwargs: result,
        lambda: worker,
        started_at=time.monotonic(),
        response_seconds=2,
        idempotency_key="completed-key",
    )
    assert actual is result
    assert worker.closed.is_set()


def test_worker_exception_is_not_replaced_with_a_fake_rollback_result():
    worker = OwnedSession()

    def fail(**kwargs):
        raise RuntimeError("receipt unknown")

    with pytest.raises(RuntimeError, match="receipt unknown"):
        execute_with_response_deadline(
            fail,
            lambda: worker,
            started_at=time.monotonic(),
            response_seconds=2,
            idempotency_key="unknown-key",
        )
    assert worker.closed.is_set()


def test_turn_entry_cleans_deadline_context_even_on_early_session_error():
    from llm_rpg.core.turn_service import execute_turn_service

    class MissingSession:
        def query(self, *args, **kwargs):
            raise RuntimeError("no database available")

    assert current_request_deadline() is None
    with pytest.raises(Exception):
        execute_turn_service(MissingSession(), "missing", "观察")
    assert current_request_deadline() is None
