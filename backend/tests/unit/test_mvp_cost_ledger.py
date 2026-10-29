"""Focused static contract tests for MVP dispatch accounting.

These tests intentionally use temporary local files and fake providers only. They
must never call a paid endpoint.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_rpg.core.cost_ledger import (
    CostLedger,
    CostLedgerError,
    acceptance_mode_enabled,
    actual_cost_yuan,
    chat_input_admission_estimate,
    frozen_dispatch_rates,
    ledger_from_env,
    reset_ledger_singleton_for_tests,
    verified_model_context,
)
from llm_rpg.llm.service import LLMMessage, LLMResponse, LLMService, OpenAIProvider


class CountingProvider:
    model = "test-model"
    timeout = 1.0
    base_url = None

    def __init__(self, response=None):
        self.call_count = 0
        self.response = response or LLMResponse(
            content="ok",
            model=self.model,
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        )

    async def generate(self, **kwargs):
        self.call_count += 1
        return self.response

    async def generate_stream(self, **kwargs):
        self.call_count += 1
        yield "ok"

    async def stream_generate(self, **kwargs):
        self.call_count += 1
        yield "ok"


def _fake_openai_provider(model, response, before_generate=None):
    async def _generate(self, **kwargs):
        self.call_count += 1
        if self.before_generate is not None:
            self.before_generate()
        return self.response

    provider_type = type(
        "OpenAIProvider",
        (),
        {
            "model": model,
            "base_url": None,
            "timeout": 1.0,
            "call_count": 0,
            "response": response,
            "generate": _generate,
        },
    )
    provider = provider_type()
    provider.before_generate = before_generate
    return provider


def _reserve_in_child(path: str, budget: float, start_gate, ready_queue, result_queue) -> None:
    worker_pid = os.getpid()
    ready_queue.put(worker_pid)
    if not start_gate.wait(timeout=20):
        result_queue.put((worker_pid, "gate-timeout", None))
        return
    try:
        CostLedger(path, budget).reserve(1.0, "multiprocess-test")
    except CostLedgerError as exc:
        result_queue.put((worker_pid, "rejected", exc.code))
    else:
        result_queue.put((worker_pid, "reserved", None))


@pytest.fixture(autouse=True)
def _clean_cost_env(monkeypatch):
    for name in (
        "COST_LEDGER_ACCEPTANCE_MODE",
        "COST_LEDGER_PATH",
        "COST_LEDGER_BUDGET_YUAN",
        "COST_LEDGER_INPUT_TOKEN_CAP",
        "COST_LEDGER_RATE_IN_YUAN_PER_1K",
        "COST_LEDGER_RATE_OUT_YUAN_PER_1K",
        "COST_LEDGER_MODEL",
        "COST_LEDGER_BATCH_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    reset_ledger_singleton_for_tests()
    yield
    reset_ledger_singleton_for_tests()


def test_nonempty_ledger_reads_bytes_and_survives_restart(tmp_path):
    path = tmp_path / "budget.json"
    first = CostLedger(str(path), 10)
    first.reserve(2.0, "first")

    # A fresh object models process restart; reading a nonempty ledger must not
    # call str.decode or create a new authorization.
    restarted = CostLedger(str(path), 10)
    assert restarted.state().reserved_yuan == pytest.approx(2.0)


def test_deleted_payload_cannot_reset_authorization_while_lock_marker_remains(tmp_path):
    path = tmp_path / "deleted.json"
    ledger = CostLedger(str(path), 10)
    ledger.reserve(2.0, "persisted")
    path.unlink()

    with pytest.raises(CostLedgerError) as missing:
        CostLedger(str(path), 10).state()
    assert missing.value.code == "COST_LEDGER_MISSING"


def test_missing_lock_file_is_not_recreated_for_an_existing_payload(tmp_path):
    path = tmp_path / "missing-lock.json"
    ledger = CostLedger(str(path), 10)
    ledger.reserve(1.0, "first")
    Path(ledger.lock_path).unlink()

    with pytest.raises(CostLedgerError):
        CostLedger(str(path), 10).state()
    assert not Path(ledger.lock_path).exists()


def test_corrupt_empty_invalid_json_and_nonfinite_ledgers_fail_closed(tmp_path):
    path = tmp_path / "budget.json"
    ledger = CostLedger(str(path), 10)
    ledger.state()
    path.write_bytes(b"")
    with pytest.raises(CostLedgerError, match="empty"):
        ledger.state()

    path.write_text("not-json", encoding="utf-8")
    with pytest.raises(CostLedgerError):
        ledger.state()

    path.write_text(
        '{"schema_version":1,"budget_yuan":NaN,"entries":{},"blocked":false}',
        encoding="utf-8",
    )
    with pytest.raises(CostLedgerError):
        CostLedger(str(path), 10).state()


def test_budget_and_authorization_cannot_reset_on_restart_or_batch_change(tmp_path, monkeypatch):
    path = tmp_path / "budget.json"
    ledger = CostLedger(str(path), 5)
    monkeypatch.setenv("COST_LEDGER_BATCH_ID", "batch-a")
    ledger.reserve(4.0, "batch-a")

    monkeypatch.setenv("COST_LEDGER_BATCH_ID", "batch-b")
    restarted = CostLedger(str(path), 5)
    with pytest.raises(CostLedgerError) as exhausted:
        restarted.reserve(2.0, "batch-b")
    assert exhausted.value.code == "COST_LEDGER_EXHAUSTED"

    # A new batch or process cannot silently increase the persisted budget.
    with pytest.raises(CostLedgerError) as changed_budget:
        CostLedger(str(path), 50).state()
    assert changed_budget.value.code == "COST_LEDGER_BUDGET_CONFLICT"


def test_lock_inode_is_stable_while_payload_is_replaced(tmp_path):
    path = tmp_path / "budget.json"
    ledger = CostLedger(str(path), 5)
    ledger.reserve(1.0, "before-replace")
    lock_inode = Path(ledger.lock_path).stat().st_ino
    payload_inode = path.stat().st_ino
    ledger.reserve(1.0, "after-replace")

    assert Path(ledger.lock_path).stat().st_ino == lock_inode
    assert path.stat().st_ino != payload_inode


def test_multiprocess_reservations_share_one_stable_lock(tmp_path):
    path = str(tmp_path / "shared.json")
    # The implementation relies on Linux fcntl; fork avoids re-importing the
    # whole FastAPI test app eight times while retaining real independent PIDs.
    context = multiprocessing.get_context("fork")
    start_gate = context.Event()
    ready_queue = context.Queue()
    result_queue = context.Queue()
    workers = [
        context.Process(
            target=_reserve_in_child,
            args=(path, 3.0, start_gate, ready_queue, result_queue),
        )
        for _ in range(8)
    ]
    results = []
    ready_pids = []
    try:
        for worker in workers:
            worker.start()

        ready_deadline = time.monotonic() + 20
        for _ in workers:
            timeout = max(0.0, ready_deadline - time.monotonic())
            ready_pids.append(ready_queue.get(timeout=timeout))
        expected_pids = {worker.pid for worker in workers}
        assert len(expected_pids) == len(workers)
        assert set(ready_pids) == expected_pids

        # Do not release any reserving process until every distinct PID is at the
        # gate; this makes the budget race a cross-process contention test.
        start_gate.set()
        result_deadline = time.monotonic() + 20
        for _ in workers:
            timeout = max(0.0, result_deadline - time.monotonic())
            results.append(result_queue.get(timeout=timeout))

        for worker in workers:
            timeout = max(0.0, result_deadline - time.monotonic())
            worker.join(timeout=timeout)
            assert not worker.is_alive(), "reservation worker did not finish"
            assert worker.exitcode == 0
    finally:
        # Keep synchronization objects alive until all children have exited; on
        # assertion/timeout, open the gate before joining or terminating workers.
        start_gate.set()
        for worker in workers:
            if worker.pid is None:
                continue
            worker.join(timeout=2)
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
        for queue in (ready_queue, result_queue):
            queue.close()
            queue.join_thread()

    assert {pid for pid, _, _ in results} == expected_pids
    assert sum(status == "reserved" for _, status, _ in results) == 3
    assert sum(
        status == "rejected" and code == "COST_LEDGER_EXHAUSTED"
        for _, status, code in results
    ) == 5
    assert CostLedger(path, 3).state().reserved_yuan == pytest.approx(3.0)


def test_unknown_usage_keeps_full_reservation_and_known_usage_uses_frozen_cny_rates(tmp_path):
    unknown_path = tmp_path / "unknown.json"
    ledger = CostLedger(str(unknown_path), 10)
    unknown = ledger.reserve(2.0, "unknown-usage")
    assert ledger.settle(unknown, None) == pytest.approx(2.0)
    assert CostLedger(str(unknown_path), 10).state().reserved_yuan == pytest.approx(2.0)

    actual = actual_cost_yuan(
        {"prompt_tokens": 500, "completion_tokens": 250},
        rate_in_yuan_per_1k=2.0,
        rate_out_yuan_per_1k=4.0,
    )
    assert actual == pytest.approx(2.0)
    assert actual_cost_yuan(
        {}, rate_in_yuan_per_1k=2.0, rate_out_yuan_per_1k=4.0
    ) is None


def test_actual_overage_is_fully_recorded_and_blocks_future_dispatch(tmp_path):
    path = tmp_path / "overage.json"
    ledger = CostLedger(str(path), 10)
    reservation_id = ledger.reserve(1.0, "under-reserved")
    with pytest.raises(CostLedgerError) as overage:
        ledger.settle(reservation_id, 2.5)
    assert overage.value.code == "COST_LEDGER_UNDER_RESERVED"
    assert CostLedger(str(path), 10).state().reserved_yuan == pytest.approx(2.5)
    with pytest.raises(CostLedgerError) as blocked:
        CostLedger(str(path), 10).reserve(0.1, "must-not-dispatch")
    assert blocked.value.code == "COST_LEDGER_UNDER_RESERVED"


def test_ledger_authorization_binds_rates_cap_and_acceptance_model(tmp_path):
    ledger = CostLedger(str(tmp_path / "authorization.json"), 100)
    authorization = {
        "acceptance_mode": True,
        "input_admission_estimate_cap": 16000,
        "rate_in_yuan_per_1k": 2.0,
        "rate_out_yuan_per_1k": 4.0,
        "model_snapshot": "gpt-4o-2024-08-06",
        "verified_model_context": {
            "snapshot_id": "gpt-4o-2024-08-06",
            "context_window_tokens": 128000,
            "source_version": "OpenAI API docs exact snapshot row",
        },
    }
    ledger.reserve(1.0, "first", authorization=authorization)
    with pytest.raises(CostLedgerError) as mismatch:
        ledger.reserve(
            1.0,
            "different-model",
            authorization={**authorization, "model_snapshot": "gpt-4o"},
        )
    assert mismatch.value.code == "COST_LEDGER_AUTHORIZATION_CONFLICT"


def test_acceptance_mode_requires_real_paid_gate_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("COST_LEDGER_ACCEPTANCE_MODE", "1")
    with pytest.raises(CostLedgerError) as missing:
        ledger_from_env()
    assert missing.value.code == "COST_LEDGER_PATH"

    monkeypatch.setenv("COST_LEDGER_PATH", str(tmp_path / "acceptance.json"))
    monkeypatch.setenv("COST_LEDGER_BUDGET_YUAN", "100")
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "2")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "4")
    snapshot = "gpt-4o-2024-08-06"
    monkeypatch.setenv("COST_LEDGER_MODEL", snapshot)
    ledger = ledger_from_env()
    assert ledger is not None
    assert acceptance_mode_enabled()
    config = frozen_dispatch_rates(
        snapshot, provider_type="OpenAIProvider", provider_base_url=None
    )
    assert config == (16000, 2.0, 4.0)
    assert verified_model_context(snapshot) == {
        "snapshot_id": snapshot,
        "context_window_tokens": 128000,
        "max_output_tokens": 16384,
        "source_urls": [
            "https://developers.openai.com/api/docs/guides/fine-tuning-best-practices",
            "https://developers.openai.com/api/docs/models/gpt-4o",
        ],
        "source_version": (
            "OpenAI API docs: token-limits row for gpt-4o-2024-08-06; "
            "GPT-4o model page lists a 128,000 context window and 16,384 max output"
        ),
    }
    with pytest.raises(CostLedgerError) as mismatch:
        frozen_dispatch_rates(
            "gpt-4o", provider_type="OpenAIProvider", provider_base_url=None
        )
    assert mismatch.value.code == "COST_LEDGER_MODEL_MISMATCH"

    monkeypatch.setenv("COST_LEDGER_MODEL", "gpt-4o")
    with pytest.raises(CostLedgerError) as alias:
        frozen_dispatch_rates(
            "gpt-4o", provider_type="OpenAIProvider", provider_base_url=None
        )
    assert alias.value.code == "COST_LEDGER_MODEL_UNSUPPORTED"
    unknown_snapshot = "gpt-4o-2025-02-01"
    monkeypatch.setenv("COST_LEDGER_MODEL", unknown_snapshot)
    with pytest.raises(CostLedgerError) as unverified:
        frozen_dispatch_rates(
            unknown_snapshot, provider_type="OpenAIProvider", provider_base_url=None
        )
    assert unverified.value.code == "COST_LEDGER_MODEL_UNSUPPORTED"

    monkeypatch.setenv("COST_LEDGER_MODEL", snapshot)
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "16001")
    with pytest.raises(CostLedgerError) as excessive_cap:
        frozen_dispatch_rates(
            snapshot, provider_type="OpenAIProvider", provider_base_url=None
        )
    assert excessive_cap.value.code == "COST_LEDGER_INPUT_CAP"


def test_input_admission_estimate_counts_utf8_bytes_without_claiming_a_token_bound():
    messages = [LLMMessage(role="user", content="中文和English")]
    expected = len("user".encode("utf-8")) + len("中文和English".encode("utf-8")) + 16 + 32
    assert chat_input_admission_estimate(messages) == expected


@pytest.mark.asyncio
async def test_over_cap_or_missing_acceptance_ledger_never_calls_provider(tmp_path, monkeypatch):
    provider = CountingProvider()
    service = LLMService(provider=provider)
    monkeypatch.setenv("COST_LEDGER_PATH", str(tmp_path / "small-cap.json"))
    monkeypatch.setenv("COST_LEDGER_BUDGET_YUAN", "100")
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "64")
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "2")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "4")
    with pytest.raises(CostLedgerError) as too_large:
        await service.generate(messages=[LLMMessage(role="user", content="x" * 40)])
    assert too_large.value.code == "COST_LEDGER_INPUT_TOO_LARGE"
    assert provider.call_count == 0

    reset_ledger_singleton_for_tests()
    monkeypatch.delenv("COST_LEDGER_PATH")
    monkeypatch.setenv("COST_LEDGER_ACCEPTANCE_MODE", "1")
    with pytest.raises(CostLedgerError):
        await service.generate(messages=[LLMMessage(role="user", content="short")])
    assert provider.call_count == 0


@pytest.mark.asyncio
async def test_acceptance_reserves_verified_full_context_and_retains_unknown_usage(tmp_path, monkeypatch):
    reset_ledger_singleton_for_tests()
    path = tmp_path / "full-context.json"
    snapshot = "gpt-4o-2024-08-06"
    monkeypatch.setenv("COST_LEDGER_ACCEPTANCE_MODE", "1")
    monkeypatch.setenv("COST_LEDGER_PATH", str(path))
    monkeypatch.setenv("COST_LEDGER_BUDGET_YUAN", "100")
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "16000")
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "0.01")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "0.03")
    monkeypatch.setenv("COST_LEDGER_MODEL", snapshot)
    observed = {}

    def capture_pre_dispatch_reservation():
        payload = json.loads(path.read_text(encoding="utf-8"))
        entry = next(iter(payload["entries"].values()))
        observed["amount_yuan"] = entry["amount_yuan"]
        observed["authorization"] = payload["authorization"]

    provider = _fake_openai_provider(
        snapshot,
        LLMResponse(content="response", model=snapshot, usage={}),
        before_generate=capture_pre_dispatch_reservation,
    )
    await LLMService(provider=provider).generate(
        messages=[LLMMessage(role="user", content="short")], max_tokens=1000
    )

    expected_reservation = 128000 / 1000 * 0.01 + 1000 / 1000 * 0.03
    assert provider.call_count == 1
    assert observed["amount_yuan"] == pytest.approx(expected_reservation)
    authorization = observed["authorization"]
    assert authorization["model_snapshot"] == snapshot
    assert authorization["input_admission_estimate_cap"] == 16000
    assert authorization["input_admission_estimator"] == "utf8-bytes-plus-heuristic-framing-v1"
    assert authorization["verified_model_context"]["context_window_tokens"] == 128000
    assert authorization["verified_model_context"]["source_version"]
    assert authorization["verified_model_context"]["source_urls"]

    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["authorization"] == authorization
    entry = next(iter(persisted["entries"].values()))
    assert entry["usage_unknown"] is True
    assert entry["settled_yuan"] == pytest.approx(expected_reservation)
    assert entry["amount_yuan"] == pytest.approx(expected_reservation)


@pytest.mark.asyncio
async def test_acceptance_worst_case_over_budget_refuses_before_provider_dispatch(tmp_path, monkeypatch):
    reset_ledger_singleton_for_tests()
    path = tmp_path / "insufficient-budget.json"
    snapshot = "gpt-4o-2024-08-06"
    monkeypatch.setenv("COST_LEDGER_ACCEPTANCE_MODE", "1")
    monkeypatch.setenv("COST_LEDGER_PATH", str(path))
    monkeypatch.setenv("COST_LEDGER_BUDGET_YUAN", "100")
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "16000")
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "1")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "1")
    monkeypatch.setenv("COST_LEDGER_MODEL", snapshot)
    provider = _fake_openai_provider(
        snapshot,
        LLMResponse(
            content="must not dispatch",
            model=snapshot,
            usage={"prompt_tokens": 1, "completion_tokens": 1},
        ),
    )

    with pytest.raises(CostLedgerError) as exhausted:
        await LLMService(provider=provider).generate(
            messages=[LLMMessage(role="user", content="short")], max_tokens=1000
        )

    assert exhausted.value.code == "COST_LEDGER_EXHAUSTED"
    assert provider.call_count == 0
    assert CostLedger(str(path), 100).state().reserved_yuan == 0


@pytest.mark.asyncio
async def test_acceptance_response_model_mismatch_holds_reservation_and_blocks(tmp_path, monkeypatch):
    reset_ledger_singleton_for_tests()
    path = tmp_path / "model-mismatch.json"
    monkeypatch.setenv("COST_LEDGER_ACCEPTANCE_MODE", "1")
    monkeypatch.setenv("COST_LEDGER_PATH", str(path))
    monkeypatch.setenv("COST_LEDGER_BUDGET_YUAN", "100")
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "16000")
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "0.01")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "0.04")
    snapshot = "gpt-4o-2024-08-06"
    monkeypatch.setenv("COST_LEDGER_MODEL", snapshot)

    provider = _fake_openai_provider(
        snapshot,
        LLMResponse(
            content="response",
            model="gpt-4.1",
            usage={"prompt_tokens": 20, "completion_tokens": 10},
        ),
    )
    with pytest.raises(CostLedgerError) as mismatch:
        await LLMService(provider=provider).generate(
            messages=[LLMMessage(role="user", content="short")]
        )
    assert mismatch.value.code == "COST_LEDGER_MODEL_MISMATCH"
    state = CostLedger(str(path), 100).state()
    assert state.entries[next(iter(state.entries))]["usage_unknown"] is True
    assert state.reserved_yuan > 0
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["blocked"] is True
    assert persisted["block_reason"] == "provider_response_model_mismatch"


@pytest.mark.asyncio
async def test_service_settles_actual_with_frozen_rates_not_legacy_price_table(tmp_path, monkeypatch):
    reset_ledger_singleton_for_tests()
    path = tmp_path / "service.json"
    monkeypatch.setenv("COST_LEDGER_PATH", str(path))
    monkeypatch.setenv("COST_LEDGER_BUDGET_YUAN", "100")
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "256")
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "1")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "1")
    provider = CountingProvider(
        LLMResponse(
            content="ok",
            model="test-model",
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        )
    )
    response = await LLMService(provider=provider).generate(
        messages=[LLMMessage(role="user", content="short")], max_tokens=100
    )
    assert response.content == "ok"
    assert CostLedger(str(path), 100).state().settled_yuan == pytest.approx(0.015)


def test_openai_client_disables_implicit_retries(monkeypatch):
    captured = {}

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    provider = OpenAIProvider(api_key="not-a-real-key")
    provider._get_client()
    assert captured["max_retries"] == 0
