"""Bound an MVP HTTP wait without guessing or cancelling a durable commit.

The worker owns its Session until execution really ends. A caller that reaches
its response edge reports an unknown receipt with the same idempotency key; it
must not close the worker's Session, re-execute, or claim a rollback occurred.
"""
from __future__ import annotations

import threading
import time
from contextvars import copy_context
from typing import Any, Callable

from .request_deadline import RESPONSE_DEADLINE_SECONDS


class TurnResponsePending(TimeoutError):
    """The response wait ended; the original transaction must be queried."""

    code = "turn_pending"

    def __init__(self, idempotency_key: str) -> None:
        self.idempotency_key = idempotency_key
        super().__init__("Turn receipt is pending; query the original idempotency key")


def is_mvp_world(db, world_id: str | None) -> bool:
    from ..storage.models import WorldModel

    world = db.get(WorldModel, world_id) if world_id else None
    ruleset = getattr(world, "ruleset_json", None)
    profile = ruleset.get("content_profile") if isinstance(ruleset, dict) else None
    version = profile.get("engine_rules_version") if isinstance(profile, dict) else None
    return (
        isinstance(profile, dict)
        and profile.get("id") == "content_v1"
        and isinstance(version, int)
        and not isinstance(version, bool)
        and version >= 2
    )


def execute_with_response_deadline(
    execute: Callable[..., Any],
    session_factory: Callable[[], Any],
    *,
    started_at: float,
    idempotency_key: str,
    response_seconds: float = RESPONSE_DEADLINE_SECONDS,
    **kwargs: Any,
) -> Any:
    """Wait only until the request edge; facts still use the normal service UoW."""
    remaining = started_at + response_seconds - time.monotonic()
    if remaining <= 0:
        raise TurnResponsePending(idempotency_key)
    finished = threading.Event()
    outcome: dict[str, Any] = {}
    context = copy_context()

    def run() -> None:
        worker_db = None
        try:
            worker_db = session_factory()
            outcome["result"] = execute(
                db=worker_db,
                idempotency_key=idempotency_key,
                request_started_at=started_at,
                **kwargs,
            )
        except BaseException as error:
            outcome["error"] = error
        finally:
            try:
                if worker_db is not None:
                    worker_db.close()
            finally:
                finished.set()

    thread = threading.Thread(
        target=lambda: context.run(run), name="mvp-turn-response", daemon=True
    )
    thread.start()
    if not finished.wait(max(0.0, started_at + response_seconds - time.monotonic())):
        raise TurnResponsePending(idempotency_key)
    if "error" in outcome:
        raise outcome["error"]
    return outcome["result"]
