"""Offline gates for the controlled single-turn smoke entry (R2 deliverable).

No network and no provider: a frozen contract, a real on-disk CNY ledger and a
fake transport prove that the entry refuses an incomplete contract, refuses an
unbound or under-funded ledger, runs exactly one turn, stops at the budget, and
never turns into a multi-game run. Rates are the provider's published CNY per
1,000,000 tokens.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from llm_rpg.core.cost_ledger import CostLedger

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "run_mvp_smoke.py"
_spec = importlib.util.spec_from_file_location("run_mvp_smoke", _SCRIPT)
smoke = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
# dataclasses resolves the defining module through sys.modules, so a
# file-location import must be registered before the module body runs.
sys.modules["run_mvp_smoke"] = smoke
_spec.loader.exec_module(smoke)


def _contract_body() -> dict:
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
            "context_window_tokens": 1000,
            "max_output_tokens": 100,
            "context_semantics": "input_plus_output",
            "max_reasoning_tokens": None,
        },
        "rates_yuan_per_million": {"input": 1.0, "output": 4.0, "cached_input": 1.0, "reasoning": 1.0},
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
            "content_sha256": "a" * 64,
        },
        "not_documented": [],
    }


def _write_contract(tmp_path: Path, body: dict | None = None) -> Path:
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(body if body is not None else _contract_body(), ensure_ascii=False), encoding="utf-8")
    return path


def _authorization(contract_body: dict | None = None, *, contract_path: Path | None = None, version: int = 3) -> dict:
    body = contract_body or _contract_body()
    rates = body["rates_yuan_per_million"]
    digest = (
        hashlib.sha256(contract_path.read_bytes()).hexdigest()
        if contract_path is not None
        else "0" * 64
    )
    return {
        "acceptance_mode": True,
        "authorization_version": version,
        "contract_sha256": digest,
        "model_snapshot": body["model"]["api_model_id"],
        "provider_id": body["provider"]["id"],
        "endpoint": body["provider"]["base_url"] + body["provider"]["chat_completions_path"],
        "rate_in_yuan_per_1k": rates["input"] / 1000.0,
        "rate_out_yuan_per_1k": rates["output"] / 1000.0,
    }


def _seed_ledger(tmp_path: Path, *, authorization: dict | None = None, budget: float = 100.0, settled: float = 0.0):
    """Create a backend-style ledger: existing authorization, optional spend."""
    path = str(tmp_path / "ledger.json")
    ledger = CostLedger(path, budget)
    if authorization is not None:
        reservation = ledger.reserve(0.001, purpose="provider_dispatch", authorization=authorization)
        ledger.rollback(reservation)
        if settled:
            spent = ledger.reserve(settled, purpose="provider_dispatch", authorization=authorization)
            ledger.settle(spent, settled)
    return path, ledger


def _transport(authorization: dict | None = None):
    class FakeTransport:
        def __init__(self) -> None:
            self.logins = 0
            self.instantiate_calls = 0
            self.submits: list[str] = []
            self.status_calls = 0
            self.receipt_status = "committed"
            self.model = "example-1"
            self.settle_yuan: float | None = 0.0014
            self.leave_unsettled = False
            self.ledger: CostLedger | None = None
            self.authorization = authorization

        def login(self, username: str, password: str) -> str:
            self.logins += 1
            return "token"

        def instantiate(self, token: str, story_package_id: str, version_id: str) -> dict:
            self.instantiate_calls += 1
            return {"session_id": "session-1"}

        def submit_turn(self, token: str, session_id: str, idempotency_key: str, player_input: str) -> dict:
            if self.submits:
                raise AssertionError("the smoke entry submitted more than one turn")
            self.submits.append(idempotency_key)
            if self.ledger is not None:
                reservation = self.ledger.reserve(
                    0.0014, purpose="provider_dispatch", authorization=self.authorization
                )
                if not self.leave_unsettled and self.settle_yuan is not None:
                    self.ledger.settle(reservation, self.settle_yuan)
            return {"turn_index": 1}

        def turn_status(self, token: str, session_id: str, idempotency_key: str) -> dict:
            self.status_calls += 1
            return {"status": self.receipt_status, "model": self.model}

    return FakeTransport()


def _execute_plan(tmp_path: Path, *, body: dict | None = None, authorization: dict | None = None):
    contract_body = body or _contract_body()
    contract_path = _write_contract(tmp_path, contract_body)
    auth = authorization if authorization is not None else _authorization(contract_body, contract_path=contract_path)
    ledger_path, ledger = _seed_ledger(tmp_path, authorization=auth)
    plan = smoke.preflight(
        contract_path=str(contract_path),
        ledger_path=ledger_path,
        budget_yuan=100.0,
        execute=True,
        backend_ledger_path=ledger_path,
    )
    return plan, ledger_path, ledger, auth


# ---------------------------------------------------------------------------
# Contract validation
# ---------------------------------------------------------------------------


def test_contract_loads_and_computes_a_per_million_worst_case(tmp_path):
    contract = smoke.load_contract(_write_contract(tmp_path))
    assert contract.api_model_id == "example-1"
    # 1000 prompt / 1e6 * 1.0 + 100 output / 1e6 * 4.0 = 0.0014 CNY
    assert contract.worst_case_yuan() == pytest.approx(0.0014, abs=1e-9)
    assert contract.dispatch_facts_missing() == []


@pytest.mark.parametrize(
    "mutate, missing_path",
    [
        (lambda body: body.pop("usage"), "contract.usage"),
        (lambda body: body["provider"].pop("base_url"), "provider.base_url"),
        (lambda body: body["model"].pop("max_output_tokens"), "model.max_output_tokens"),
        (lambda body: body["limits"].pop("requests_per_minute"), "limits.requests_per_minute"),
        (lambda body: body.pop("evidence"), "contract.evidence"),
        (lambda body: body.pop("not_documented"), "contract.not_documented"),
    ],
)
def test_contract_rejects_missing_fields_and_names_them(tmp_path, mutate, missing_path):
    body = copy.deepcopy(_contract_body())
    mutate(body)
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.load_contract(_write_contract(tmp_path, body))
    assert excinfo.value.code == "SMOKE_CONTRACT_INCOMPLETE"
    assert any(path.startswith(missing_path) for path in excinfo.value.missing)


def test_a_null_fact_must_be_declared_as_not_documented(tmp_path):
    body = copy.deepcopy(_contract_body())
    body["usage"]["cached_input_field"] = None
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.load_contract(_write_contract(tmp_path, body))
    assert excinfo.value.code == "SMOKE_CONTRACT_EVIDENCE"
    assert excinfo.value.missing == ["usage.cached_input_field"]


def test_contract_rejects_unknown_fields(tmp_path):
    body = copy.deepcopy(_contract_body())
    body["provider"]["api_key"] = "must-never-be-here"
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.load_contract(_write_contract(tmp_path, body))
    assert excinfo.value.code == "SMOKE_CONTRACT_UNKNOWN_FIELD"
    assert excinfo.value.missing == ["provider.api_key"]


@pytest.mark.parametrize(
    "mutate, code",
    [
        (lambda body: body["provider"].__setitem__("base_url", "http://api.example.test"), "SMOKE_CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("base_url", "https://user:pw@api.example.test"), "SMOKE_CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("base_url", "https://api.example.test/?token=1"), "SMOKE_CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("chat_completions_path", "/v1/../admin"), "SMOKE_CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("chat_completions_path", "/v1/chat?debug=1"), "SMOKE_CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("chat_completions_path", "/v1/%2e%2e/admin"), "SMOKE_CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("base_url", "https://api.example.test?"), "SMOKE_CONTRACT_ENDPOINT"),
        (lambda body: body["provider"].__setitem__("base_url", " https://api.example.test"), "SMOKE_CONTRACT_ENDPOINT"),
        (lambda body: body["model"].__setitem__("response_model_ids", ["other-model"]), "SMOKE_CONTRACT_MODEL"),
        (lambda body: body["model"].__setitem__("max_output_tokens", 1000), "SMOKE_CONTRACT_MODEL"),
        (lambda body: body["rates_yuan_per_million"].__setitem__("input", "1.0"), "SMOKE_CONTRACT_TYPE"),
        (lambda body: body["thinking"].__setitem__("enabled", True), "SMOKE_CONTRACT_THINKING"),
        (lambda body: body["evidence"].__setitem__("content_sha256", "not-a-hash"), "SMOKE_CONTRACT_EVIDENCE"),
    ],
)
def test_contract_rejects_unusable_identities(tmp_path, mutate, code):
    body = copy.deepcopy(_contract_body())
    mutate(body)
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.load_contract(_write_contract(tmp_path, body))
    assert excinfo.value.code == code


# ---------------------------------------------------------------------------
# Backend URL and ledger binding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "base_url",
    [
        "http://127.0.0.1:8000@evil.example",
        "http://evil.example:8000",
        "http://169.254.169.254:8000",
        "http://127.0.0.1:8000/../admin",
    ],
)
def test_transport_rejects_non_loopback_or_ambiguous_origins(base_url):
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.HttpTurnTransport(base_url)
    assert excinfo.value.code in {"SMOKE_ENDPOINT", "SMOKE_CONTRACT_ENDPOINT"}


def test_transport_accepts_a_plain_loopback_origin():
    transport = smoke.HttpTurnTransport("http://127.0.0.1:8000")
    assert transport.base_url == "http://127.0.0.1:8000"


def test_execute_requires_the_backend_ledger_binding(tmp_path):
    contract_path = _write_contract(tmp_path)
    ledger_path, _ = _seed_ledger(tmp_path, authorization=_authorization(contract_path=contract_path))
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path), ledger_path=ledger_path, budget_yuan=100.0, execute=True
        )
    assert excinfo.value.code == "SMOKE_LEDGER_UNBOUND"

    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other = str(other_dir / "ledger.json")
    CostLedger(other, 100.0)
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=other,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_LEDGER_UNBOUND"


def test_execute_refuses_an_unauthorized_budget(tmp_path):
    contract_path = _write_contract(tmp_path)
    ledger_path, _ = _seed_ledger(tmp_path, authorization=_authorization(contract_path=contract_path))
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=1000.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_BUDGET_UNAUTHORIZED"


def test_execute_refuses_a_ledger_without_the_contract_identity(tmp_path):
    contract_path = _write_contract(tmp_path)
    # A ledger with spend but no frozen identity must be refused; a virgin
    # ledger (no entries, no identity) is allowed because the backend writes
    # the identity on its first reserve.
    ledger_path, ledger = _seed_ledger(tmp_path, authorization=None)
    spent = ledger.reserve(0.5, purpose="provider_dispatch")
    ledger.settle(spent, 0.5)
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_LEDGER_UNBOUND"

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    wrong_model = _authorization(contract_path=contract_path)
    wrong_model["model_snapshot"] = "another-model"
    ledger_path, _ = _seed_ledger(model_dir, authorization=wrong_model)
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_LEDGER_IDENTITY_MISMATCH"


def test_an_explicit_not_documented_fact_blocks_execute(tmp_path):
    body = copy.deepcopy(_contract_body())
    body["not_documented"] = ["usage.cached_input_field", "thinking.param"]
    contract_path = _write_contract(tmp_path, body)
    ledger_path, _ = _seed_ledger(tmp_path, authorization=_authorization(body, contract_path=contract_path))
    plan = smoke.preflight(
        contract_path=str(contract_path), ledger_path=ledger_path, budget_yuan=100.0, execute=False
    )
    assert plan.worst_case_yuan > 0
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_PROVIDER_CONTRACT_INCOMPLETE"
    assert "usage.cached_input_field" in excinfo.value.missing


def test_execute_refuses_undocumented_dispatch_facts_while_dry_run_only_warns(tmp_path):
    body = copy.deepcopy(_contract_body())
    body["usage"]["cached_input_field"] = None
    body["limits"]["requests_per_minute"] = None
    body["not_documented"] = ["usage.cached_input_field", "limits.requests_per_minute"]
    contract_path = _write_contract(tmp_path, body)
    ledger_path, _ = _seed_ledger(tmp_path, authorization=_authorization(body, contract_path=contract_path))

    plan = smoke.preflight(
        contract_path=str(contract_path), ledger_path=ledger_path, budget_yuan=100.0, execute=False
    )
    assert plan.worst_case_yuan > 0

    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_PROVIDER_CONTRACT_INCOMPLETE"
    assert "usage.cached_input_field" in excinfo.value.missing
    assert "limits.requests_per_minute" in excinfo.value.missing


def test_execute_refuses_when_the_ledger_no_longer_funds_one_worst_case_turn(tmp_path):
    contract_path = _write_contract(tmp_path)
    ledger_path, _ = _seed_ledger(
        tmp_path, authorization=_authorization(contract_path=contract_path), settled=99.9995
    )
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_BUDGET_INSUFFICIENT"


def test_dry_run_cli_never_touches_the_network(tmp_path, capsys, monkeypatch):
    contract_path = _write_contract(tmp_path)
    ledger_path, _ = _seed_ledger(tmp_path, authorization=_authorization())
    monkeypatch.setattr(smoke.urllib.request, "urlopen", lambda *a, **k: pytest.fail("dry-run must not open sockets"))
    rc = smoke.main([
        "--contract", str(contract_path), "--ledger", ledger_path, "--budget-yuan", "100", "--dry-run",
    ])
    assert rc == smoke.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "dry-run-ok"
    assert payload["plan"]["max_turns"] == 1
    assert payload["plan"]["worst_case_yuan"] == pytest.approx(0.0014, abs=1e-9)


# ---------------------------------------------------------------------------
# One turn, then stop
# ---------------------------------------------------------------------------


def test_smoke_runs_exactly_one_turn_and_reconciles_the_ledger(tmp_path):
    plan, ledger_path, ledger, authorization = _execute_plan(tmp_path)
    transport = _transport(authorization)
    transport.ledger = ledger
    key_path = str(tmp_path / "evidence" / "smoke-key.json")

    report = smoke.run_smoke(
        plan=plan,
        transport=transport,
        username="user",
        password="secret",
        story_package_id="pkg",
        version_id="version",
        player_input="前往外门广场",
        idempotency_key="smoke-1",
        key_path=key_path,
    )
    assert report.status == "ok", report.problems
    assert transport.submits == ["smoke-1"]
    assert transport.logins == 1
    assert transport.instantiate_calls == 1
    assert report.ledger_after["committed_yuan"] == pytest.approx(0.0014, abs=1e-9)
    assert report.ledger_after["outstanding_yuan"] == pytest.approx(0.0, abs=1e-9)
    assert json.loads(Path(key_path).read_text(encoding="utf-8")) == {"idempotency_key": "smoke-1"}


def test_a_second_turn_is_refused_once_the_budget_only_funds_one(tmp_path):
    """到额即停：one worst-case turn is affordable, the next preflight refuses."""
    contract_path = _write_contract(tmp_path)
    authorization = _authorization(contract_path=contract_path)
    ledger_path, ledger = _seed_ledger(tmp_path, authorization=authorization, budget=100.0)
    spent = ledger.reserve(99.9986, purpose="provider_dispatch", authorization=authorization)
    ledger.settle(spent, 99.9986)
    plan = smoke.preflight(
        contract_path=str(contract_path),
        ledger_path=ledger_path,
        budget_yuan=100.0,
        execute=True,
        backend_ledger_path=ledger_path,
    )
    assert plan.remaining_yuan == pytest.approx(0.0014, abs=1e-9)
    transport = _transport(authorization)
    transport.ledger = ledger
    report = smoke.run_smoke(
        plan=plan,
        transport=transport,
        username="user",
        password="secret",
        story_package_id="pkg",
        version_id="version",
        player_input="前往外门广场",
        idempotency_key="smoke-only-turn",
        key_path=str(tmp_path / "smoke-key.json"),
    )
    assert report.status == "ok", report.problems
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_BUDGET_INSUFFICIENT"
    assert transport.submits == ["smoke-only-turn"]


def test_unknown_receipt_keeps_the_reservation_and_reports_unresolved(tmp_path):
    plan, _, ledger, authorization = _execute_plan(tmp_path)
    transport = _transport(authorization)
    transport.ledger = ledger
    transport.receipt_status = "unknown"
    key_path = str(tmp_path / "evidence" / "smoke-key.json")
    report = smoke.run_smoke(
        plan=plan,
        transport=transport,
        username="user",
        password="secret",
        story_package_id="pkg",
        version_id="version",
        player_input="前往外门广场",
        idempotency_key="smoke-unknown",
        poll_interval_seconds=0,
        deadline_seconds=0,
        key_path=key_path,
    )
    assert report.status == "pending-or-unresolved"
    assert report.receipt_status == "unknown"
    assert transport.submits == ["smoke-unknown"]
    assert Path(key_path).exists()


def test_a_missing_model_identity_fails_closed(tmp_path):
    plan, _, ledger, authorization = _execute_plan(tmp_path)
    transport = _transport(authorization)
    transport.ledger = ledger
    transport.model = ""
    report = smoke.run_smoke(
        plan=plan,
        transport=transport,
        username="user",
        password="secret",
        story_package_id="pkg",
        version_id="version",
        player_input="前往外门广场",
        idempotency_key="smoke-no-model",
        key_path=str(tmp_path / "smoke-key.json"),
    )
    assert report.status == "identity-unverified"


def test_response_model_outside_the_frozen_mapping_stops_the_smoke(tmp_path):
    plan, _, ledger, authorization = _execute_plan(tmp_path)
    transport = _transport(authorization)
    transport.ledger = ledger
    transport.model = "unexpected-model"
    report = smoke.run_smoke(
        plan=plan,
        transport=transport,
        username="user",
        password="secret",
        story_package_id="pkg",
        version_id="version",
        player_input="前往外门广场",
        idempotency_key="smoke-model",
        key_path=str(tmp_path / "smoke-key.json"),
    )
    assert report.status == "model-mismatch"


def test_a_committed_turn_with_an_unsettled_reservation_fails_verification(tmp_path):
    plan, _, ledger, authorization = _execute_plan(tmp_path)
    transport = _transport(authorization)
    transport.ledger = ledger
    transport.leave_unsettled = True
    report = smoke.run_smoke(
        plan=plan,
        transport=transport,
        username="user",
        password="secret",
        story_package_id="pkg",
        version_id="version",
        player_input="前往外门广场",
        idempotency_key="smoke-outstanding",
        key_path=str(tmp_path / "smoke-key.json"),
    )
    assert report.status == "reservation-outstanding"
    assert report.ledger_after["outstanding_yuan"] == pytest.approx(0.0014, abs=1e-9)


def test_a_forged_plan_is_refused_before_any_backend_call(tmp_path):
    plan, _, ledger, authorization = _execute_plan(tmp_path)
    forged = smoke.SmokePlan(
        contract=plan.contract,
        worst_case_yuan=0.0001,
        ledger_path=plan.ledger_path,
        budget_yuan=plan.budget_yuan,
        remaining_yuan=plan.remaining_yuan,
        backend_ledger_path=plan.backend_ledger_path,
    )
    transport = _transport(authorization)
    transport.ledger = ledger
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.run_smoke(
            plan=forged,
            transport=transport,
            username="user",
            password="secret",
            story_package_id="pkg",
            version_id="version",
            player_input="前往外门广场",
            idempotency_key="smoke-forged",
        )
    assert excinfo.value.code == "SMOKE_PLAN_INVALID"
    assert transport.logins == 0


def test_a_claimed_key_blocks_a_second_dispatch(tmp_path):
    plan, ledger_path, ledger, authorization = _execute_plan(tmp_path)
    (tmp_path / "smoke-key.json").write_text(json.dumps({"idempotency_key": "original"}), encoding="utf-8")
    transport = _transport(authorization)
    transport.ledger = ledger
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.run_smoke(
            plan=plan,
            transport=transport,
            username="user",
            password="secret",
            story_package_id="pkg",
            version_id="version",
            player_input="前往外门广场",
            idempotency_key="second-key",
            key_path=str(tmp_path / "smoke-key.json"),
        )
    assert excinfo.value.code == "SMOKE_KEY_EXISTS"
    assert transport.logins == 0


def test_a_second_evidence_directory_cannot_claim_a_new_turn(tmp_path, capsys, monkeypatch):
    plan, ledger_path, ledger, authorization = _execute_plan(tmp_path)
    # The canonical claim lives next to the ledger, so a fresh --evidence-dir
    # does not buy a second turn.
    Path(f"{ledger_path}.smoke-key.json").write_text(json.dumps({"idempotency_key": "original"}), encoding="utf-8")
    monkeypatch.setattr(smoke, "HttpTurnTransport", lambda *a, **k: pytest.fail("must not build a transport"))
    credentials = tmp_path / "credentials.json"
    credentials.write_text(json.dumps({"username": "u", "password": "p"}), encoding="utf-8")
    credentials.chmod(0o600)
    rc = smoke.main([
        "--contract", str(tmp_path / "contract.json"),
        "--ledger", ledger_path,
        "--budget-yuan", "100",
        "--expected-backend-ledger", ledger_path,
        "--execute",
        "--credentials-file", str(credentials),
        "--story-package-id", "pkg",
        "--version-id", "version",
        "--evidence-dir", str(tmp_path / "fresh-evidence"),
    ])
    assert rc == smoke.EXIT_PREFLIGHT
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "SMOKE_KEY_EXISTS"


def test_an_execution_error_after_preflight_is_unresolved_not_preflight(tmp_path, capsys, monkeypatch):
    contract_path = _write_contract(tmp_path)
    ledger_path, _ = _seed_ledger(tmp_path, authorization=_authorization(contract_path=contract_path))
    credentials = tmp_path / "credentials.json"
    credentials.write_text(json.dumps({"username": "u", "password": "p"}), encoding="utf-8")
    credentials.chmod(0o600)

    def explode(**kwargs):
        raise smoke.SmokeError("SMOKE_HTTP", "connection reset after submit")

    monkeypatch.setattr(smoke, "HttpTurnTransport", lambda *a, **k: object())
    monkeypatch.setattr(smoke, "run_smoke", explode)
    rc = smoke.main([
        "--contract", str(tmp_path / "contract.json"),
        "--ledger", ledger_path,
        "--budget-yuan", "100",
        "--expected-backend-ledger", ledger_path,
        "--execute",
        "--credentials-file", str(credentials),
        "--story-package-id", "pkg",
        "--version-id", "version",
        "--evidence-dir", str(tmp_path / "evidence"),
        "--idempotency-key", "ambiguous-key",
    ])
    assert rc == smoke.EXIT_UNRESOLVED
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "unresolved"
    assert payload["turn_key"] == "ambiguous-key"


def test_authorization_version_3_must_match_the_contract_digest(tmp_path):
    contract_path = _write_contract(tmp_path)
    authorization = _authorization(contract_path=contract_path)
    authorization["contract_sha256"] = "f" * 64
    ledger_path, _ = _seed_ledger(tmp_path, authorization=authorization)
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_LEDGER_IDENTITY_MISMATCH"


def test_an_unknown_authorization_version_is_refused(tmp_path):
    contract_path = _write_contract(tmp_path)
    ledger_path, _ = _seed_ledger(
        tmp_path, authorization=_authorization(contract_path=contract_path, version=9)
    )
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.preflight(
            contract_path=str(contract_path),
            ledger_path=ledger_path,
            budget_yuan=100.0,
            execute=True,
            backend_ledger_path=ledger_path,
        )
    assert excinfo.value.code == "SMOKE_LEDGER_UNBOUND"


def test_a_version_2_authorization_still_passes_the_legacy_check(tmp_path):
    contract_path = _write_contract(tmp_path)
    ledger_path, _ = _seed_ledger(
        tmp_path, authorization=_authorization(contract_path=contract_path, version=2)
    )
    plan = smoke.preflight(
        contract_path=str(contract_path),
        ledger_path=ledger_path,
        budget_yuan=100.0,
        execute=True,
        backend_ledger_path=ledger_path,
    )
    assert plan.worst_case_yuan > 0


def test_dry_run_reports_the_dispatch_gaps(tmp_path, capsys):
    body = copy.deepcopy(_contract_body())
    body["usage"]["cached_input_field"] = None
    body["not_documented"] = ["usage.cached_input_field"]
    contract_path = _write_contract(tmp_path, body)
    ledger_path, _ = _seed_ledger(tmp_path, authorization=_authorization(body, contract_path=contract_path))
    rc = smoke.main([
        "--contract", str(contract_path), "--ledger", ledger_path, "--budget-yuan", "100", "--dry-run",
    ])
    assert rc == smoke.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert "usage.cached_input_field" in payload["dispatch_gaps"]


def test_an_unknown_not_documented_fact_is_rejected(tmp_path):
    body = copy.deepcopy(_contract_body())
    body["not_documented"] = ["usage.invented_fact"]
    with pytest.raises(smoke.SmokeError) as excinfo:
        smoke.load_contract(_write_contract(tmp_path, body))
    assert excinfo.value.code == "SMOKE_CONTRACT_EVIDENCE"
    assert excinfo.value.missing == ["usage.invented_fact"]


def test_a_zero_cost_turn_is_not_certified(tmp_path):
    plan, _, ledger, authorization = _execute_plan(tmp_path)
    transport = _transport(authorization)
    transport.ledger = ledger
    transport.settle_yuan = 0.0
    report = smoke.run_smoke(
        plan=plan,
        transport=transport,
        username="user",
        password="secret",
        story_package_id="pkg",
        version_id="version",
        player_input="前往外门广场",
        idempotency_key="smoke-unbilled",
        key_path=str(tmp_path / "smoke-key.json"),
    )
    assert report.status == "unbilled"
    assert transport.submits == ["smoke-unbilled"]
