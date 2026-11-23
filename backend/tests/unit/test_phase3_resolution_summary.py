"""The public resolution summary must stay diagnosable for real sampling runs."""
from __future__ import annotations

from types import SimpleNamespace

from llm_rpg.core.turn_service import _phase3_resolution_summary
from llm_rpg.core.time_simulation import PlayerActionStatus


def _result(status, *, detail_code=None, detail_message=None):
    return SimpleNamespace(
        player_result=SimpleNamespace(
            status=status,
            detail_code=detail_code,
            detail_message=detail_message,
        )
    )


def test_interrupted_action_reports_its_reason():
    summary = _phase3_resolution_summary(
        action_type="wait",
        result=_result(PlayerActionStatus.INTERRUPTED),
        fallback_used=False,
    )
    assert summary["status"] == "rejected"
    assert summary["reason_code"] == "target_unavailable"
    assert summary["detail_message"]


def test_refused_action_reports_the_engine_text():
    summary = _phase3_resolution_summary(
        action_type="use",
        result=_result(
            PlayerActionStatus.REFUSED,
            detail_code="domain_rule_blocked",
            detail_message="the token cannot be used here",
        ),
        fallback_used=False,
    )
    assert summary["status"] == "rejected"
    assert summary["detail_message"] == "the token cannot be used here"


def test_a_completed_action_has_no_override():
    assert (
        _phase3_resolution_summary(
            action_type="move",
            result=_result(PlayerActionStatus.COMPLETED),
            fallback_used=False,
        )
        is None
    )
