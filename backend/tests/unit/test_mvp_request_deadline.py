"""Tests for the opt-in request-scoped MVP deadline context."""

from __future__ import annotations

import asyncio
import time
from contextvars import copy_context

import pytest

from llm_rpg.core import request_deadline
from llm_rpg.core.request_deadline import (
    RequestDeadlineExceeded,
    activate_mvp_deadline,
    current_request_deadline,
    presentation_deadline_scope,
    remaining_provider_timeout,
    turn_request_scope,
)
from llm_rpg.llm.service import LLMMessage, LLMResponse, LLMService


class SlowProvider:
    model = "mock-slow"
    timeout = 0.01

    def __init__(self):
        self.call_count = 0

    async def generate(self, **kwargs):
        self.call_count += 1
        await asyncio.sleep(1)
        return LLMResponse(content="late", model=self.model, usage={})


class CountingProvider:
    model = "mock-counting"
    timeout = 1.0

    def __init__(self):
        self.call_count = 0

    async def generate(self, **kwargs):
        self.call_count += 1
        return LLMResponse(content="ok", model=self.model, usage={})



def test_deadline_is_opt_in_and_legacy_timeout_is_unchanged():
    assert current_request_deadline() is None
    assert remaining_provider_timeout(23.5) == 23.5
    with turn_request_scope(started_at=100.0) as state:
        assert state.enabled is False
        assert state.deadline_for() is None
        assert remaining_provider_timeout(23.5) == 23.5
    assert current_request_deadline() is None


def test_activation_uses_original_admission_time_and_sets_three_edges():
    with turn_request_scope(started_at=100.0) as state:
        # Activation may happen later, but it must not reset the request origin.
        assert activate_mvp_deadline() is state
        assert state.fact_deadline_at == 190.0
        assert state.presentation_deadline_at == 210.0
        assert state.response_deadline_at == 215.0
        assert state.remaining("response", now=214.0) == 1.0


def test_provider_timeout_clamps_to_fact_and_presentation_phase(monkeypatch):
    monkeypatch.setattr(request_deadline.time, "monotonic", lambda: 205.0)
    with turn_request_scope(started_at=100.0) as state:
        activate_mvp_deadline()
        # Fact deadline (190) has elapsed; presentation gets its own 110s edge.
        with presentation_deadline_scope():
            assert state.phase == "presentation"
            assert remaining_provider_timeout(30.0) == 5.0
            assert remaining_provider_timeout(None) == 5.0
        assert state.phase == "fact"
        with pytest.raises(RequestDeadlineExceeded) as expired:
            remaining_provider_timeout(30.0)
        assert expired.value.phase == "fact"


def test_presentation_scope_restores_phase_after_exception():
    with turn_request_scope(started_at=1.0) as state:
        activate_mvp_deadline()
        with pytest.raises(RuntimeError):
            with presentation_deadline_scope():
                assert state.phase == "presentation"
                raise RuntimeError("stage failed")
        assert state.phase == "fact"


def test_context_is_copied_for_worker_and_scope_cleanup_is_nested():
    with turn_request_scope(started_at=10.0) as outer:
        activate_mvp_deadline()
        copied = copy_context()
        assert copied.run(current_request_deadline) is outer
        with presentation_deadline_scope():
            presentation_copy = copy_context()
            assert presentation_copy.run(lambda: outer.phase) == "presentation"
        assert outer.phase == "fact"
        assert presentation_copy.run(lambda: outer.phase) == "presentation"
        with turn_request_scope(started_at=20.0) as inner:
            assert current_request_deadline() is inner
        assert current_request_deadline() is outer
    assert current_request_deadline() is None


def test_activation_requires_a_request_scope():
    with pytest.raises(RuntimeError, match="turn_request_scope"):
        activate_mvp_deadline()


@pytest.mark.asyncio
async def test_expired_fact_deadline_rejects_before_provider_dispatch():
    provider = CountingProvider()
    service = LLMService(provider=provider)
    admitted_at = time.monotonic() - 91.0
    with turn_request_scope(started_at=admitted_at):
        activate_mvp_deadline()
        with pytest.raises(RequestDeadlineExceeded):
            await service.generate(messages=[LLMMessage(role="user", content="test")])
    assert provider.call_count == 0


@pytest.mark.asyncio
async def test_provider_await_is_wrapped_by_configured_timeout_without_deadline():
    provider = SlowProvider()
    service = LLMService(provider=provider)
    with pytest.raises(asyncio.TimeoutError):
        await service.generate(messages=[LLMMessage(role="user", content="test")])
    assert provider.call_count == 1
    assert current_request_deadline() is None
