"""Frozen provider contract: the acceptance gate must accept only evidenced facts."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_rpg.core.cost_ledger import (
    CostLedger,
    CostLedgerError,
    actual_cost_yuan,
    frozen_dispatch_rates,
    reserve_for_dispatch,
    reset_ledger_singleton_for_tests,
    verified_model_context,
)
from llm_rpg.llm.service import LLMMessage, LLMResponse, LLMService, OpenAIProvider
from llm_rpg.core.provider_contract import (
    ENV_CONTRACT_PATH,
    ProviderContractError,
    contract_from_env,
    load_provider_contract,
    normalize_usage,
)

_EVIDENCE_PATH = (
    Path(__file__).resolve().parents[3]
    / ".omo/evidence/mvp/mvp-r1-20261029T121050Z/R0B/tokenrhythm-contract.documented.json"
)


@pytest.fixture(autouse=True)
def _isolate_ledger_singleton():
    """Never leak a process-wide ledger into later tests.

    ``ledger_from_env`` refuses to dispatch when a singleton exists while
    ``COST_LEDGER_PATH`` is absent, so a service test that builds one must clear
    it again for every other module sharing the process.
    """
    reset_ledger_singleton_for_tests()
    try:
        yield
    finally:
        reset_ledger_singleton_for_tests()


def _body() -> dict:
    return {
        "contract_version": 1,
        "provider": {
            "id": "example-provider",
            "display_name": "示例提供商",
            "base_url": "https://api.example.test",
            "chat_completions_path": "/v1/chat/completions",
        },
        "model": {
            "display_name": "示例模型 1",
            "api_model_id": "example-1",
            "response_model_ids": ["example-1"],
            "context_window_tokens": 131072,
            "max_output_tokens": 16384,
            "context_semantics": "input_plus_output",
            "max_reasoning_tokens": None,
        },
        "rates_yuan_per_million": {"input": 1.0, "output": 4.0, "cached_input": 0.5, "reasoning": 4.0},
        "usage": {
            "input_field": "prompt_tokens",
            "output_field": "completion_tokens",
            "cached_input_field": "cached_tokens",
            "reasoning_field": "reasoning_tokens",
            "cached_tokens_included": True,
            "reasoning_tokens_included": True,
            "min_charge_yuan": 0.0,
        },
        "thinking": {"enabled": False, "param": None},
        "limits": {
            "requests_per_minute": 60,
            "rate_limit_policy": "fixed_rpm",
            "retry_after_supported": False,
            "idempotency_key_supported": False,
        },
        "evidence": {
            "source_urls": ["https://docs.example.test/"],
            "retrieved_at": "2026-10-29T12:00:00Z",
            "content_sha256": "b" * 64,
        },
        "not_documented": [],
    }


def _write(tmp_path: Path, body: dict) -> Path:
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return path


def test_a_fully_documented_contract_loads_and_has_no_gaps(tmp_path):
    contract = load_provider_contract(_write(tmp_path, _body()))
    assert contract.endpoint == "https://api.example.test/v1/chat/completions"
    assert contract.dispatch_gaps() == []
    # 1.0 and 4.0 CNY per million become 0.001 and 0.004 per thousand.
    assert contract.rates_per_1k() == pytest.approx((0.001, 0.004))
    assert contract.contract_sha256


@pytest.mark.parametrize(
    "mutate, code",
    [
        (lambda body: body.pop("usage"), "CONTRACT_KEYS"),
        (lambda body: body["provider"].__setitem__("api_key", "sk-x"), "CONTRACT_KEYS"),
        (lambda body: body.__setitem__("contract_version", 2), "CONTRACT_VERSION"),
        (lambda body: body["model"].__setitem__("response_model_ids", ["other"]), "CONTRACT_MODEL"),
        (lambda body: body["model"].__setitem__("max_output_tokens", 999999), "CONTRACT_MODEL"),
        (lambda body: body["model"].__setitem__("context_window_tokens", True), "CONTRACT_TYPE"),
        (lambda body: body["rates_yuan_per_million"].__setitem__("input", "1"), "CONTRACT_TYPE"),
        (lambda body: body["provider"].__setitem__("base_url", "http://api.example.test"), "CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("base_url", "https://user:pw@api.example.test"), "CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("chat_completions_path", "/v1/%2e%2e/admin"), "CONTRACT_ENDPOINT"),
        (lambda body: body["thinking"].__setitem__("enabled", True), "CONTRACT_THINKING"),
        (lambda body: body["evidence"].__setitem__("content_sha256", "nope"), "CONTRACT_EVIDENCE"),
        (lambda body: body["usage"].__setitem__("cached_input_field", None), "CONTRACT_EVIDENCE"),
        (lambda body: body.__setitem__("not_documented", ["a", "a"]), "CONTRACT_EVIDENCE"),
    ],
)
def test_contract_rejections_are_closed(tmp_path, mutate, code):
    body = _body()
    mutate(body)
    with pytest.raises(ProviderContractError) as excinfo:
        load_provider_contract(_write(tmp_path, body))
    assert excinfo.value.code == code


def test_declared_unknowns_become_dispatch_gaps(tmp_path):
    body = _body()
    body["usage"]["cached_input_field"] = None
    body["limits"]["requests_per_minute"] = None
    body["model"]["context_semantics"] = "unknown"
    body["not_documented"] = [
        "usage.cached_input_field",
        "limits.requests_per_minute",
        "model.context_semantics",
    ]
    contract = load_provider_contract(_write(tmp_path, body))
    gaps = contract.dispatch_gaps()
    assert "usage.cached_input_field" in gaps
    assert "limits.requests_per_minute" in gaps
    assert "model.context_semantics" in gaps


def test_cached_and_reasoning_rates_are_not_assumed_cheaper(tmp_path):
    body = _body()
    body["rates_yuan_per_million"] = {"input": 1.0, "output": 2.0, "cached_input": 3.0, "reasoning": 5.0}
    contract = load_provider_contract(_write(tmp_path, body))
    assert contract.rates_per_1k() == pytest.approx((0.003, 0.005))


@pytest.mark.skipif(not _EVIDENCE_PATH.exists(), reason="documented evidence contract is not present")
def test_the_documented_tokenrhythm_contract_is_complete_after_the_owner_confirmation():
    """The owner supplied the missing billing facts on 2026-10-30."""
    contract = load_provider_contract(_EVIDENCE_PATH)
    assert contract.provider_id == "tokenrhythm"
    assert contract.api_model_id == "deepseek-v4.1-flash-1017"
    assert contract.dispatch_gaps() == []
    assert contract.rate_limit_policy == "backoff_on_429"
    assert contract.requests_per_minute is None
    assert contract.cached_tokens_included is True
    assert contract.reasoning_tokens_included is True
    assert contract.min_charge_yuan == 0.0


def _acceptance_env(monkeypatch, tmp_path: Path, body: dict) -> Path:
    path = _write(tmp_path, body)
    monkeypatch.setenv("COST_LEDGER_ACCEPTANCE_MODE", "1")
    monkeypatch.setenv(ENV_CONTRACT_PATH, str(path))
    monkeypatch.setenv("COST_LEDGER_MODEL", body["model"]["api_model_id"])
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "16000")
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "0.001")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "0.004")
    return path


def test_acceptance_with_a_complete_contract_derives_the_dispatch_config(monkeypatch, tmp_path):
    _acceptance_env(monkeypatch, tmp_path, _body())
    assert frozen_dispatch_rates(
        "example-1", provider_type="OpenAIProvider", provider_base_url="https://api.example.test/v1"
    ) == (16000, 0.001, 0.004)
    context = verified_model_context("example-1")
    assert context["snapshot_id"] == "example-1"
    assert context["context_window_tokens"] == 131072
    assert context["provider_id"] == "example-provider"
    assert context["endpoint"].endswith("/v1/chat/completions")


def test_acceptance_refuses_a_contract_with_undocumented_facts(monkeypatch, tmp_path):
    body = _body()
    body["usage"]["cached_input_field"] = None
    body["not_documented"] = ["usage.cached_input_field"]
    _acceptance_env(monkeypatch, tmp_path, body)
    with pytest.raises(CostLedgerError) as excinfo:
        frozen_dispatch_rates("example-1", provider_type="OpenAIProvider", provider_base_url="https://api.example.test/v1")
    assert excinfo.value.code == "COST_LEDGER_PROVIDER_CONTRACT_INCOMPLETE"
    assert "usage.cached_input_field" in str(excinfo.value)


def test_acceptance_refuses_a_model_or_endpoint_outside_the_contract(monkeypatch, tmp_path):
    _acceptance_env(monkeypatch, tmp_path, _body())
    with pytest.raises(CostLedgerError) as missing_base:
        frozen_dispatch_rates("example-1", provider_type="OpenAIProvider", provider_base_url=None)
    assert missing_base.value.code == "COST_LEDGER_PROVIDER_UNSUPPORTED"
    with pytest.raises(CostLedgerError) as model:
        frozen_dispatch_rates("gpt-4o", provider_type="OpenAIProvider", provider_base_url="https://api.example.test/v1")
    assert model.value.code == "COST_LEDGER_MODEL_MISMATCH"
    with pytest.raises(CostLedgerError) as endpoint:
        frozen_dispatch_rates("example-1", provider_type="OpenAIProvider", provider_base_url="https://evil.example")
    assert endpoint.value.code == "COST_LEDGER_PROVIDER_UNSUPPORTED"


def test_acceptance_refuses_rates_that_disagree_with_the_contract(monkeypatch, tmp_path):
    _acceptance_env(monkeypatch, tmp_path, _body())
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "0.002")
    with pytest.raises(CostLedgerError) as excinfo:
        frozen_dispatch_rates("example-1", provider_type="OpenAIProvider", provider_base_url="https://api.example.test/v1")
    assert excinfo.value.code == "COST_LEDGER_RATE"


def test_acceptance_refuses_an_admission_cap_above_the_contract_context(monkeypatch, tmp_path):
    body = _body()
    body["model"]["context_window_tokens"] = 8000
    body["model"]["max_output_tokens"] = 4000
    _acceptance_env(monkeypatch, tmp_path, body)
    with pytest.raises(CostLedgerError) as excinfo:
        frozen_dispatch_rates("example-1", provider_type="OpenAIProvider", provider_base_url="https://api.example.test/v1")
    assert excinfo.value.code == "COST_LEDGER_INPUT_CAP"


def test_a_relative_contract_path_is_refused(monkeypatch):
    monkeypatch.setenv(ENV_CONTRACT_PATH, "relative.json")
    with pytest.raises(ProviderContractError) as excinfo:
        contract_from_env()
    assert excinfo.value.code == "CONTRACT_PATH"


def test_usage_is_normalized_from_the_declared_field_names(tmp_path):
    contract = load_provider_contract(_write(tmp_path, _body()))
    normalized = normalize_usage(
        {"prompt_tokens": 12, "completion_tokens": 34, "cached_tokens": 5, "reasoning_tokens": 0},
        contract,
    )
    assert normalized == {
        "prompt_tokens": 12,
        "completion_tokens": 34,
        "cached_tokens": 5,
        "reasoning_tokens": 0,
    }


def test_usage_without_a_declared_field_is_refused_not_billed_as_zero(tmp_path):
    contract = load_provider_contract(_write(tmp_path, _body()))
    with pytest.raises(ProviderContractError) as missing:
        normalize_usage({"prompt_tokens": 12}, contract)
    assert missing.value.code == "CONTRACT_USAGE_MISSING"
    with pytest.raises(ProviderContractError) as invalid:
        normalize_usage({"prompt_tokens": 12, "completion_tokens": "34"}, contract)
    assert invalid.value.code == "CONTRACT_USAGE_INVALID"
    with pytest.raises(ProviderContractError) as negative:
        normalize_usage({"prompt_tokens": -1, "completion_tokens": 34}, contract)
    assert negative.value.code == "CONTRACT_USAGE_INVALID"


def test_usage_normalization_uses_the_contract_names_not_openai_defaults(tmp_path):
    body = _body()
    body["usage"]["input_field"] = "input_tokens"
    body["usage"]["output_field"] = "output_tokens"
    contract = load_provider_contract(_write(tmp_path, body))
    normalized = normalize_usage(
        {"input_tokens": 7, "output_tokens": 9, "cached_tokens": 0, "reasoning_tokens": 1}, contract
    )
    assert normalized == {
        "prompt_tokens": 7,
        "completion_tokens": 9,
        "cached_tokens": 0,
        "reasoning_tokens": 1,
    }
    with pytest.raises(ProviderContractError):
        normalize_usage({"prompt_tokens": 7, "completion_tokens": 9}, contract)


def _service_env(monkeypatch, tmp_path: Path, body: dict) -> str:
    path = _write(tmp_path, body)
    monkeypatch.setenv("COST_LEDGER_ACCEPTANCE_MODE", "1")
    monkeypatch.setenv("COST_LEDGER_PATH", str(tmp_path / "service-ledger.json"))
    monkeypatch.setenv("COST_LEDGER_BUDGET_YUAN", "100")
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "16000")
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "0.001")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "0.004")
    monkeypatch.setenv("COST_LEDGER_MODEL", body["model"]["api_model_id"])
    monkeypatch.setenv(ENV_CONTRACT_PATH, str(path))
    reset_ledger_singleton_for_tests()
    return str(tmp_path / "service-ledger.json")


@pytest.mark.asyncio
async def test_service_bills_with_the_contract_usage_mapping(monkeypatch, tmp_path):
    body = _body()
    body["usage"]["input_field"] = "input_tokens"
    body["usage"]["output_field"] = "output_tokens"
    _service_env(monkeypatch, tmp_path, body)

    async def _generate(self, **kwargs):
        return LLMResponse(
            content="ok",
            model="example-1",
            usage={"input_tokens": 1000, "output_tokens": 500, "cached_tokens": 0, "reasoning_tokens": 0},
        )

    monkeypatch.setattr(OpenAIProvider, "generate", _generate)
    provider = OpenAIProvider(api_key="not-a-real-key", model="example-1", base_url="https://api.example.test/v1")
    response = await LLMService(provider=provider).generate(
        messages=[LLMMessage(role="user", content="short")], max_tokens=100
    )
    assert response.content == "ok"
    state = CostLedger(str(tmp_path / "service-ledger.json"), 100).state()
    # 1000/1000*0.001 + 500/1000*0.004 = 0.003
    assert state.settled_yuan == pytest.approx(0.003)


@pytest.mark.asyncio
async def test_service_blocks_a_response_model_outside_the_contract(monkeypatch, tmp_path):
    body = _body()
    _service_env(monkeypatch, tmp_path, body)

    async def _generate(self, **kwargs):
        return LLMResponse(
            content="ok",
            model="unexpected-model",
            usage={"prompt_tokens": 1000, "completion_tokens": 500},
        )

    monkeypatch.setattr(OpenAIProvider, "generate", _generate)
    provider = OpenAIProvider(api_key="not-a-real-key", model="example-1", base_url="https://api.example.test/v1")
    with pytest.raises(CostLedgerError) as excinfo:
        await LLMService(provider=provider).generate(
            messages=[LLMMessage(role="user", content="short")], max_tokens=100
        )
    assert excinfo.value.code == "COST_LEDGER_MODEL_MISMATCH"
    persisted = json.loads((tmp_path / "service-ledger.json").read_text(encoding="utf-8"))
    assert persisted["blocked"] is True
    assert persisted["block_reason"] == "provider_response_model_mismatch"


@pytest.mark.asyncio
async def test_service_holds_the_reservation_when_contract_usage_is_missing(monkeypatch, tmp_path):
    body = _body()
    body["usage"]["input_field"] = "input_tokens"
    body["usage"]["output_field"] = "output_tokens"
    _service_env(monkeypatch, tmp_path, body)

    async def _generate(self, **kwargs):
        return LLMResponse(content="ok", model="example-1", usage={"prompt_tokens": 10, "completion_tokens": 5})

    monkeypatch.setattr(OpenAIProvider, "generate", _generate)
    provider = OpenAIProvider(api_key="not-a-real-key", model="example-1", base_url="https://api.example.test/v1")
    with pytest.raises(CostLedgerError) as excinfo:
        await LLMService(provider=provider).generate(
            messages=[LLMMessage(role="user", content="short")], max_tokens=100
        )
    assert excinfo.value.code == "CONTRACT_USAGE_MISSING"
    persisted = json.loads((tmp_path / "service-ledger.json").read_text(encoding="utf-8"))
    assert persisted["blocked"] is True
    assert persisted["block_reason"] == "provider_usage_unknown"


def test_a_minimum_charge_floors_the_settlement_and_the_reservation(tmp_path):
    assert actual_cost_yuan(
        {"prompt_tokens": 1, "completion_tokens": 1},
        rate_in_yuan_per_1k=0.001,
        rate_out_yuan_per_1k=0.004,
        min_charge_yuan=0.5,
    ) == pytest.approx(0.5)
    ledger = CostLedger(str(tmp_path / "floor.json"), 100)
    reserve_for_dispatch(
        ledger,
        input_tokens_upper=100,
        max_output_tokens=100,
        rate_in_yuan_per_1k=0.001,
        rate_out_yuan_per_1k=0.004,
        min_charge_yuan=0.5,
    )
    assert ledger.state().reserved_yuan == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_service_settles_at_the_contract_minimum_charge(monkeypatch, tmp_path):
    body = _body()
    body["usage"]["min_charge_yuan"] = 0.5
    _service_env(monkeypatch, tmp_path, body)

    async def _generate(self, **kwargs):
        return LLMResponse(
            content="ok",
            model="example-1",
            usage={"prompt_tokens": 1, "completion_tokens": 1, "cached_tokens": 0, "reasoning_tokens": 0},
        )

    monkeypatch.setattr(OpenAIProvider, "generate", _generate)
    provider = OpenAIProvider(api_key="not-a-real-key", model="example-1", base_url="https://api.example.test/v1")
    await LLMService(provider=provider).generate(
        messages=[LLMMessage(role="user", content="short")], max_tokens=100
    )
    state = CostLedger(str(tmp_path / "service-ledger.json"), 100).state()
    assert state.settled_yuan == pytest.approx(0.5)


def test_unknown_context_semantics_alone_blocks_dispatch(tmp_path):
    body = _body()
    body["model"]["context_semantics"] = "unknown"
    body["not_documented"] = ["model.context_semantics"]
    contract = load_provider_contract(_write(tmp_path, body))
    assert contract.dispatch_gaps() == ["model.context_semantics"]


def test_inclusion_flags_must_be_declared(tmp_path):
    body = _body()
    body["usage"]["cached_tokens_included"] = None
    with pytest.raises(ProviderContractError) as excinfo:
        load_provider_contract(_write(tmp_path, body))
    assert excinfo.value.code == "CONTRACT_EVIDENCE"
    assert excinfo.value.missing == ["usage.cached_tokens_included"]


def test_separate_cache_and_reasoning_lines_are_billed(tmp_path):
    from llm_rpg.core.cost_ledger import actual_cost_yuan_from_contract

    body = _body()
    body["usage"]["cached_tokens_included"] = False
    body["usage"]["reasoning_tokens_included"] = False
    contract = load_provider_contract(_write(tmp_path, body))
    cost = actual_cost_yuan_from_contract(
        {"prompt_tokens": 1000, "completion_tokens": 1000, "cached_tokens": 1000, "reasoning_tokens": 1000},
        contract=contract,
    )
    # 1000/1e6*1.0 + 1000/1e6*0.5 + 1000/1e6*4.0 + 1000/1e6*4.0 = 0.0095
    assert cost == pytest.approx(0.0095)


def test_included_cache_and_reasoning_are_not_billed_twice(tmp_path):
    from llm_rpg.core.cost_ledger import actual_cost_yuan_from_contract

    contract = load_provider_contract(_write(tmp_path, _body()))
    cost = actual_cost_yuan_from_contract(
        {"prompt_tokens": 1000, "completion_tokens": 1000, "cached_tokens": 1000, "reasoning_tokens": 1000},
        contract=contract,
    )
    assert cost == pytest.approx(0.005)


@pytest.mark.asyncio
async def test_the_ledger_authorization_binds_the_frozen_contract(monkeypatch, tmp_path):
    body = _body()
    ledger_path = _service_env(monkeypatch, tmp_path, body)

    async def _generate(self, **kwargs):
        return LLMResponse(
            content="ok",
            model="example-1",
            usage={"prompt_tokens": 10, "completion_tokens": 5, "cached_tokens": 0, "reasoning_tokens": 0},
        )

    monkeypatch.setattr(OpenAIProvider, "generate", _generate)
    provider = OpenAIProvider(api_key="not-a-real-key", model="example-1", base_url="https://api.example.test/v1")
    await LLMService(provider=provider).generate(
        messages=[LLMMessage(role="user", content="short")], max_tokens=100
    )
    persisted = json.loads(Path(ledger_path).read_text(encoding="utf-8"))
    authorization = persisted["authorization"]
    assert authorization["authorization_version"] == 3
    assert authorization["provider_id"] == "example-provider"
    assert authorization["endpoint"] == "https://api.example.test/v1/chat/completions"
    assert authorization["contract_sha256"]
    assert authorization["model_snapshot"] == "example-1"


def test_zero_usage_is_unknown_not_free(tmp_path):
    from llm_rpg.core.cost_ledger import actual_cost_yuan_from_contract

    contract = load_provider_contract(_write(tmp_path, _body()))
    assert actual_cost_yuan_from_contract(
        {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "reasoning_tokens": 0},
        contract=contract,
    ) is None


def test_a_configured_contract_is_validated_without_acceptance_mode(monkeypatch, tmp_path):
    body = _body()
    body["usage"]["cached_input_field"] = None
    body["not_documented"] = ["usage.cached_input_field"]
    path = _write(tmp_path, body)
    monkeypatch.delenv("COST_LEDGER_ACCEPTANCE_MODE", raising=False)
    monkeypatch.setenv(ENV_CONTRACT_PATH, str(path))
    monkeypatch.setenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", "0.001")
    monkeypatch.setenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", "0.004")
    monkeypatch.setenv("COST_LEDGER_INPUT_TOKEN_CAP", "16000")
    with pytest.raises(CostLedgerError) as excinfo:
        frozen_dispatch_rates(
            "example-1", provider_type="OpenAIProvider", provider_base_url="https://api.example.test/v1"
        )
    assert excinfo.value.code == "COST_LEDGER_PROVIDER_CONTRACT_INCOMPLETE"


def test_the_adapter_flattens_cache_and_reasoning_usage():
    from llm_rpg.llm.service import _flatten_openai_usage

    usage = SimpleNamespace(
        prompt_tokens=100,
        completion_tokens=50,
        total_tokens=150,
        prompt_tokens_details=SimpleNamespace(cached_tokens=40),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=30),
    )
    assert _flatten_openai_usage(usage) == {
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
        "cached_tokens": 40,
        "reasoning_tokens": 30,
    }
    assert _flatten_openai_usage(None) == {}


def test_separate_reasoning_without_a_cap_is_a_gap(tmp_path):
    body = _body()
    body["usage"]["reasoning_tokens_included"] = False
    body["model"]["max_reasoning_tokens"] = None
    contract = load_provider_contract(_write(tmp_path, body))
    assert "model.max_reasoning_tokens" in contract.dispatch_gaps()

    body["model"]["max_reasoning_tokens"] = 4096
    contract = load_provider_contract(_write(tmp_path, body))
    assert "model.max_reasoning_tokens" not in contract.dispatch_gaps()


@pytest.mark.asyncio
async def test_a_contract_without_a_ledger_refuses_to_dispatch(monkeypatch, tmp_path):
    body = _body()
    _service_env(monkeypatch, tmp_path, body)
    monkeypatch.delenv("COST_LEDGER_PATH", raising=False)
    monkeypatch.delenv("COST_LEDGER_ACCEPTANCE_MODE", raising=False)
    reset_ledger_singleton_for_tests()

    class _P:
        model = "example-1"
        timeout = 1.0
        base_url = "https://api.example.test/v1"

        async def generate(self, **kwargs):
            raise AssertionError("must not dispatch without a ledger")

    with pytest.raises(CostLedgerError) as excinfo:
        await LLMService(provider=_P()).generate(
            messages=[LLMMessage(role="user", content="short")], max_tokens=10
        )
    assert excinfo.value.code == "COST_LEDGER_REQUIRED"


@pytest.mark.asyncio
async def test_cancellation_settles_the_reservation_as_unknown(monkeypatch, tmp_path):
    """CancelledError is not an Exception; the reservation must not leak."""
    import asyncio

    body = _body()
    ledger_path = _service_env(monkeypatch, tmp_path, body)

    async def _cancel(self, **kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(OpenAIProvider, "generate", _cancel)
    provider = OpenAIProvider(api_key="not-a-real-key", model="example-1", base_url="https://api.example.test/v1")
    with pytest.raises(asyncio.CancelledError):
        await LLMService(provider=provider).generate(
            messages=[LLMMessage(role="user", content="short")], max_tokens=10
        )
    persisted = json.loads(Path(ledger_path).read_text(encoding="utf-8"))
    entries = persisted["entries"]
    assert entries
    assert all(entry.get("usage_unknown") is True for entry in entries.values())
    assert all(entry.get("settled_yuan") == entry.get("amount_yuan") for entry in entries.values())


def test_absent_detail_fields_mean_zero_when_included(tmp_path):
    contract = load_provider_contract(_write(tmp_path, _body()))
    normalized = normalize_usage({"prompt_tokens": 10, "completion_tokens": 5}, contract)
    assert normalized == {"prompt_tokens": 10, "completion_tokens": 5, "cached_tokens": 0, "reasoning_tokens": 0}


def test_absent_detail_fields_are_required_when_billed_separately(tmp_path):
    body = _body()
    body["usage"]["cached_tokens_included"] = False
    body["model"]["max_reasoning_tokens"] = None
    contract = load_provider_contract(_write(tmp_path, body))
    with pytest.raises(ProviderContractError) as excinfo:
        normalize_usage({"prompt_tokens": 10, "completion_tokens": 5}, contract)
    assert excinfo.value.code == "CONTRACT_USAGE_MISSING"
