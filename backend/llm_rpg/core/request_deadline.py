"""Request-scoped deadlines for MVP provider waits.

The module is deliberately independent of the turn service. The caller owns the
request scope and should propagate its ContextVar with ``contextvars.copy_context``
when submitting work to another thread. Activation is opt-in, so legacy requests
without ``activate_mvp_deadline()`` keep their configured provider timeouts.

The UTF-8/input-token reservation logic is separate: these deadlines only bound
provider waits and expose the fact, presentation, and response wall-clock edges.
"""

from __future__ import annotations

import math
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator, Literal, Optional


FACT_DEADLINE_SECONDS = 90.0
PRESENTATION_DEADLINE_SECONDS = 110.0
RESPONSE_DEADLINE_SECONDS = 115.0

DeadlinePhase = Literal["fact", "presentation", "response"]


class RequestDeadlineExceeded(TimeoutError):
    """The active request phase has no provider-wait budget remaining."""

    def __init__(self, phase: str, deadline_at: float, now: float) -> None:
        self.phase = phase
        self.deadline_at = deadline_at
        self.now = now
        super().__init__(
            f"request {phase} deadline exceeded "
            f"(deadline={deadline_at:.6f}, now={now:.6f})"
        )


@dataclass
class TurnRequestDeadline:
    """Mutable state yielded by :func:`turn_request_scope`.

    ``started_at`` is captured at request admission (or supplied by the caller)
    and never reset by activation. Fact/presentation/response deadlines therefore
    share one origin even if MVP mode is activated after preparation begins.
    """

    started_at: float
    enabled: bool = False
    fact_deadline_at: Optional[float] = None
    presentation_deadline_at: Optional[float] = None
    response_deadline_at: Optional[float] = None

    @property
    def phase(self) -> DeadlinePhase:
        return _CURRENT_PHASE.get() or "fact"

    def activate(self) -> "TurnRequestDeadline":
        if not self.enabled:
            self.fact_deadline_at = self.started_at + FACT_DEADLINE_SECONDS
            self.presentation_deadline_at = self.started_at + PRESENTATION_DEADLINE_SECONDS
            self.response_deadline_at = self.started_at + RESPONSE_DEADLINE_SECONDS
            self.enabled = True
        return self

    def deadline_for(self, phase: Optional[str] = None) -> Optional[float]:
        selected = phase or self.phase
        if selected == "fact":
            return self.fact_deadline_at
        if selected == "presentation":
            return self.presentation_deadline_at
        if selected == "response":
            return self.response_deadline_at
        raise ValueError(f"unknown request deadline phase: {selected!r}")

    def remaining(self, phase: Optional[str] = None, *, now: Optional[float] = None) -> Optional[float]:
        deadline = self.deadline_for(phase)
        if not self.enabled or deadline is None:
            return None
        return max(0.0, deadline - (time.monotonic() if now is None else now))


_CURRENT_REQUEST: ContextVar[Optional[TurnRequestDeadline]] = ContextVar(
    "llm_rpg_current_request_deadline", default=None
)
_CURRENT_PHASE: ContextVar[Optional[DeadlinePhase]] = ContextVar(
    "llm_rpg_current_deadline_phase", default=None
)


@contextmanager
def turn_request_scope(started_at: Optional[float] = None) -> Iterator[TurnRequestDeadline]:
    """Create an opt-in request deadline context and always restore its parent.

    The yielded state starts disabled. Call :func:`activate_mvp_deadline` only
    after the owning turn has been identified as the new MVP profile.
    """
    start = time.monotonic() if started_at is None else float(started_at)
    if not math.isfinite(start):
        raise ValueError("started_at must be finite")
    state = TurnRequestDeadline(started_at=start)
    token = _CURRENT_REQUEST.set(state)
    phase_token = _CURRENT_PHASE.set("fact")
    try:
        yield state
    finally:
        _CURRENT_REQUEST.reset(token)
        _CURRENT_PHASE.reset(phase_token)


def current_request_deadline() -> Optional[TurnRequestDeadline]:
    """Return the current context's state, if one is installed."""
    return _CURRENT_REQUEST.get()


def activate_mvp_deadline() -> TurnRequestDeadline:
    """Enable the 90/110/115 second deadlines from the original request start."""
    state = _CURRENT_REQUEST.get()
    if state is None:
        raise RuntimeError("activate_mvp_deadline() requires turn_request_scope()")
    return state.activate()


@contextmanager
def presentation_deadline_scope() -> Iterator[Optional[TurnRequestDeadline]]:
    """Temporarily clamp provider waits to the 110-second presentation edge."""
    state = _CURRENT_REQUEST.get()
    if state is None or not state.enabled:
        yield state
        return
    phase_token = _CURRENT_PHASE.set("presentation")
    try:
        yield state
    finally:
        _CURRENT_PHASE.reset(phase_token)


@contextmanager
def response_deadline_scope() -> Iterator[Optional[TurnRequestDeadline]]:
    """Use the 115s edge for receipt/audit/presentation DB work, never models."""
    state = _CURRENT_REQUEST.get()
    if state is None or not state.enabled:
        yield state
        return
    token = _CURRENT_PHASE.set("response")
    try:
        yield state
    finally:
        _CURRENT_PHASE.reset(token)


def remaining_provider_timeout(configured_timeout: Optional[float]) -> Optional[float]:
    """Clamp a configured provider timeout to the active request phase.

    With no activated MVP deadline, the caller receives the original configured
    timeout unchanged. On expiry this raises before the caller can dispatch.
    ``None`` means the legacy provider had no timeout; with MVP mode active it
    becomes the full remaining phase budget.
    """
    state = _CURRENT_REQUEST.get()
    if state is None or not state.enabled:
        return configured_timeout

    if state.phase == "response":
        raise RuntimeError("provider dispatch is forbidden during response-only finalization")
    deadline = state.deadline_for()
    if deadline is None:
        return configured_timeout
    now = time.monotonic()
    remaining = deadline - now
    if remaining <= 0:
        raise RequestDeadlineExceeded(state.phase, deadline, now)

    if configured_timeout is None:
        return remaining
    configured = float(configured_timeout)
    if not math.isfinite(configured):
        raise ValueError("configured_timeout must be finite or None")
    if configured < 0:
        raise ValueError("configured_timeout cannot be negative")
    return min(configured, remaining)


__all__ = [
    "FACT_DEADLINE_SECONDS",
    "PRESENTATION_DEADLINE_SECONDS",
    "RESPONSE_DEADLINE_SECONDS",
    "RequestDeadlineExceeded",
    "TurnRequestDeadline",
    "activate_mvp_deadline",
    "current_request_deadline",
    "presentation_deadline_scope",
    "response_deadline_scope",
    "remaining_provider_timeout",
    "turn_request_scope",
]
