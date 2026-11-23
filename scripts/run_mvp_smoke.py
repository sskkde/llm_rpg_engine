#!/usr/bin/env python3
"""Explicit, controlled single-turn smoke entry for the MVP real-model gate.

This is the R2 deliverable named in the MVP plan ("新增并文档化显式受控冒烟入口")
and the entry R4 must use: at most ONE synthetic player turn, under the same
frozen provider identity and the same shared CNY ledger as the ten-game sample.

Why a separate entry: the ten-game runner (``run_mvp_real_acceptance.py``) cannot
be pointed at a single turn without pretending a whole run happened. This script
has exactly one turn path and no loop; a second turn is a programming error.

Fail-closed contract
--------------------
``--contract`` points at a frozen, credential-free JSON provider contract. Every
field is required by the schema; unknown fields are rejected. ``--dry-run`` only
validates structure, the ledger headroom and the plan. ``--execute`` additionally
requires the dispatch-critical facts (usage field names, thinking switch, rate
limits, idempotency behaviour) that the provider must document; missing facts are
a refusal, never a default. No credential ever appears on the command line or in
the report; it is read from a 0600 file.

Usage
-----
    run_mvp_smoke.py --contract contract.json --ledger ledger.json \
        --budget-yuan 100 [--dry-run]
    run_mvp_smoke.py ... --execute --base-url http://127.0.0.1:8000 \
        --credentials-file /private/smoke-credentials.json \
        --story-package-id qingyun_trial_mvp --version-id <uuid> \
        [--evidence-dir DIR]

Exit codes: 0 ok / 2 preflight refusal / 3 unknown or pending receipt /
4 post-turn verification failure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

# This tool only needs the CNY ledger, but importing `llm_rpg` builds the app
# engine at import time. Default the process to the testing profile unless the
# operator already supplied a real DB, so a dry-run never needs a database or
# network driver and never touches the application database.
os.environ.setdefault("APP_ENV", "testing")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from llm_rpg.core.cost_ledger import CostLedger, CostLedgerError  # noqa: E402

EXIT_OK = 0
EXIT_PREFLIGHT = 2
EXIT_UNRESOLVED = 3
EXIT_VERIFY = 4

MAX_TURNS = 1
_CONTRACT_KEYS = {
    "contract_version",
    "provider",
    "model",
    "rates_yuan_per_million",
    "usage",
    "thinking",
    "limits",
    "evidence",
    "not_documented",
}
_PROVIDER_KEYS = {"id", "display_name", "base_url", "chat_completions_path"}
_NOT_DOCUMENTED_VOCABULARY = {
    "model.context_semantics",
    "model.max_reasoning_tokens",
    "usage.cached_input_field",
    "usage.reasoning_field",
    "usage.cached_tokens_included",
    "usage.reasoning_tokens_included",
    "usage.min_charge_yuan",
    "usage.input_output_field_semantics",
    "thinking.param",
    "limits.requests_per_minute",
    "limits.rate_limit_policy",
    "limits.retry_after_supported",
    "limits.idempotency_key_supported",
}
_MODEL_KEYS = {
    "display_name",
    "api_model_id",
    "response_model_ids",
    "context_window_tokens",
    "max_output_tokens",
    "context_semantics",
    "max_reasoning_tokens",
}
_CONTEXT_SEMANTICS = {"input_plus_output", "input_only", "unknown"}
_RATE_KEYS = {"input", "output", "cached_input", "reasoning"}  # CNY per 1,000,000 tokens
_USAGE_KEYS = {
    "input_field",
    "output_field",
    "cached_input_field",
    "reasoning_field",
    "cached_tokens_included",
    "reasoning_tokens_included",
    "min_charge_yuan",
}
_THINKING_KEYS = {"enabled", "param"}
_LIMIT_KEYS = {
    "requests_per_minute",
    "rate_limit_policy",
    "retry_after_supported",
    "idempotency_key_supported",
}
_RATE_LIMIT_POLICIES = {"fixed_rpm", "backoff_on_429"}
_EVIDENCE_KEYS = {"source_urls", "retrieved_at", "content_sha256"}


class SmokeError(RuntimeError):
    """A fail-closed smoke refusal; ``code`` is stable for the report."""

    def __init__(self, code: str, message: str, *, missing: Optional[list[str]] = None) -> None:
        self.code = code
        self.message = message
        self.missing = list(missing or [])
        detail = message if not self.missing else f"{message}: {', '.join(self.missing)}"
        super().__init__(f"{code}: {detail}")


def _require_keys(body: Any, expected: set[str], path: str) -> dict[str, Any]:
    if not isinstance(body, Mapping):
        raise SmokeError("SMOKE_CONTRACT_SHAPE", f"{path} must be an object")
    unknown = sorted(set(body) - expected)
    if unknown:
        raise SmokeError("SMOKE_CONTRACT_UNKNOWN_FIELD", f"{path} has unknown fields", missing=[f"{path}.{name}" for name in unknown])
    missing = sorted(expected - set(body))
    if missing:
        raise SmokeError("SMOKE_CONTRACT_INCOMPLETE", f"{path} is missing fields", missing=[f"{path}.{name}" for name in missing])
    return dict(body)


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
MAX_BUDGET_YUAN = 100.0


def _require_origin(url: Any, *, path: str, schemes: tuple[str, ...], loopback_only: bool) -> str:
    """Return the normalized origin of an HTTP(S) URL, rejecting every ambiguity.

    Credentials, queries, fragments and paths are rejected: they either leak
    secrets into reports or make the effective destination differ from the text.
    """
    if (
        not isinstance(url, str)
        or not url
        or url != url.strip()
        or any(ch.isspace() or ord(ch) < 0x20 for ch in url)
        or "?" in url
        or "#" in url
    ):
        raise SmokeError("SMOKE_CONTRACT_ENDPOINT", f"{path} must be a bare URL without whitespace or query/fragment")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise SmokeError("SMOKE_CONTRACT_ENDPOINT", f"{path} is not a valid URL") from exc
    if parsed.scheme not in schemes:
        raise SmokeError("SMOKE_CONTRACT_ENDPOINT", f"{path} scheme must be one of {schemes}")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise SmokeError("SMOKE_CONTRACT_ENDPOINT", f"{path} must not carry userinfo")
    if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise SmokeError("SMOKE_CONTRACT_ENDPOINT", f"{path} must be a bare origin")
    host = (parsed.hostname or "").lower()
    if not host:
        raise SmokeError("SMOKE_CONTRACT_ENDPOINT", f"{path} has no host")
    if loopback_only and host not in _LOOPBACK_HOSTS:
        raise SmokeError("SMOKE_CONTRACT_ENDPOINT", f"{path} must target loopback")
    if port is not None and not (1 <= port <= 65535):
        raise SmokeError("SMOKE_CONTRACT_ENDPOINT", f"{path} port is out of range")
    netloc = host if port is None else f"{host}:{port}"
    return f"{parsed.scheme}://{netloc}"


def _flag(value: Any, path: str) -> Optional[bool]:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise SmokeError("SMOKE_CONTRACT_TYPE", f"{path} must be boolean or null")
    return value


def _positive_number(value: Any, path: str, *, allow_zero: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SmokeError("SMOKE_CONTRACT_TYPE", f"{path} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        raise SmokeError("SMOKE_CONTRACT_RANGE", f"{path} is out of range")
    return number


def _positive_int(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SmokeError("SMOKE_CONTRACT_RANGE", f"{path} must be a positive integer")
    return value


@dataclass(frozen=True)
class ProviderContract:
    """One frozen, credential-free provider contract."""

    provider_id: str
    display_name: str
    base_url: str
    chat_path: str
    api_model_id: str
    response_model_ids: tuple[str, ...]
    context_window_tokens: int
    max_output_tokens: int
    rate_input: float
    rate_output: float
    rate_cached_input: float
    rate_reasoning: float
    usage_input_field: str
    usage_output_field: str
    usage_cached_input_field: Optional[str]
    usage_reasoning_field: Optional[str]
    cached_tokens_included: Optional[bool]
    reasoning_tokens_included: Optional[bool]
    min_charge_yuan: Optional[float]
    thinking_enabled: bool
    thinking_param: Optional[str]
    requests_per_minute: Optional[int]
    retry_after_supported: Optional[bool]
    idempotency_key_supported: Optional[bool]
    source_urls: tuple[str, ...]
    retrieved_at: str
    content_sha256: str
    contract_version: int
    # Facts the official material does not state. Any entry blocks --execute;
    # the list is how the contract stays honest instead of carrying guesses.
    not_documented: tuple[str, ...] = ()
    context_semantics: str = "unknown"
    max_reasoning_tokens: Optional[int] = None
    rate_limit_policy: str = "fixed_rpm"
    contract_sha256: str = ""

    def worst_case_yuan(self) -> float:
        """Conservative hard upper bound for one dispatch, rounded up to 0.0001.

        Rates are the provider's published CNY per 1,000,000 tokens, so the
        division is by 1e6. Every input token is charged at the highest of the
        input/cached-input/reasoning rates so the bound cannot under-count a
        cache miss or a thinking-token surcharge.
        """
        raw = (
            self.context_window_tokens / 1_000_000.0
            * max(self.rate_input, self.rate_cached_input, self.rate_reasoning)
            + (
                self.max_output_tokens
                + (
                    self.max_reasoning_tokens
                    if self.reasoning_tokens_included is False and self.max_reasoning_tokens
                    else 0
                )
            ) / 1_000_000.0 * self.rate_output
            + (self.min_charge_yuan or 0.0)
        )
        return math.ceil(raw * 10000.0) / 10000.0

    def dispatch_facts_missing(self) -> list[str]:
        """Facts a paid dispatch needs; absent values block ``--execute`` only."""
        missing: list[str] = list(dict.fromkeys(self.not_documented))
        if not self.usage_input_field:
            missing.append("usage.input_field")
        if not self.usage_output_field:
            missing.append("usage.output_field")
        if self.usage_cached_input_field is None:
            missing.append("usage.cached_input_field")
        if self.usage_reasoning_field is None:
            missing.append("usage.reasoning_field")
        if self.cached_tokens_included is None:
            missing.append("usage.cached_tokens_included")
        if self.reasoning_tokens_included is None:
            missing.append("usage.reasoning_tokens_included")
        if self.context_semantics == "unknown":
            missing.append("model.context_semantics")
        if self.reasoning_tokens_included is False and self.max_reasoning_tokens is None:
            missing.append("model.max_reasoning_tokens")
        if self.min_charge_yuan is None:
            missing.append("usage.min_charge_yuan")
        if self.thinking_enabled and not self.thinking_param:
            missing.append("thinking.param")
        if self.rate_limit_policy == "fixed_rpm" and self.requests_per_minute is None:
            missing.append("limits.requests_per_minute")
        if self.rate_limit_policy != "fixed_rpm" and self.requests_per_minute is not None:
            missing.append("limits.requests_per_minute")
        if self.retry_after_supported is None:
            missing.append("limits.retry_after_supported")
        if self.idempotency_key_supported is None:
            missing.append("limits.idempotency_key_supported")
        return list(dict.fromkeys(missing))


def load_contract(path: str | os.PathLike[str]) -> ProviderContract:
    """Load and strictly validate one frozen provider contract."""
    raw = Path(path).read_bytes()
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SmokeError("SMOKE_CONTRACT_JSON", f"contract is not valid JSON: {exc}") from exc
    body = _require_keys(body, _CONTRACT_KEYS, "contract")
    provider = _require_keys(body["provider"], _PROVIDER_KEYS, "provider")
    model = _require_keys(body["model"], _MODEL_KEYS, "model")
    rates = _require_keys(body["rates_yuan_per_million"], _RATE_KEYS, "rates_yuan_per_million")
    usage = _require_keys(body["usage"], _USAGE_KEYS, "usage")
    thinking = _require_keys(body["thinking"], _THINKING_KEYS, "thinking")
    limits = _require_keys(body["limits"], _LIMIT_KEYS, "limits")
    evidence = _require_keys(body["evidence"], _EVIDENCE_KEYS, "evidence")
    not_documented = body["not_documented"]
    if body["contract_version"] != 1:
        raise SmokeError("SMOKE_CONTRACT_VERSION", "contract_version must be 1")
    for name in ("id", "display_name", "base_url", "chat_completions_path"):
        if not isinstance(provider[name], str) or not provider[name].strip():
            raise SmokeError("SMOKE_CONTRACT_TYPE", f"provider.{name} must be non-empty text")
    base_url = _require_origin(
        provider["base_url"], path="provider.base_url", schemes=("https",), loopback_only=False
    )
    chat_path = provider["chat_completions_path"]
    path_segments = chat_path.split("/") if isinstance(chat_path, str) else []
    if (
        not isinstance(chat_path, str)
        or not chat_path.startswith("/")
        or "//" in chat_path
        or any(token in chat_path for token in ("?", "#", "@", "\\", " ", "%"))
        or any(segment in (".", "..") for segment in path_segments)
        or not chat_path.endswith("/chat/completions")
    ):
        raise SmokeError(
            "SMOKE_CONTRACT_ENDPOINT",
            "provider.chat_completions_path must be a plain absolute path ending in /chat/completions",
        )
    for name in ("display_name", "api_model_id"):
        if not isinstance(model[name], str) or not model[name].strip():
            raise SmokeError("SMOKE_CONTRACT_TYPE", f"model.{name} must be non-empty text")
    response_ids = model["response_model_ids"]
    if (
        not isinstance(response_ids, list)
        or not response_ids
        or any(not isinstance(item, str) or not item for item in response_ids)
    ):
        raise SmokeError("SMOKE_CONTRACT_MODEL", "model.response_model_ids must be a non-empty list of ids")
    if model["api_model_id"] not in response_ids:
        raise SmokeError(
            "SMOKE_CONTRACT_MODEL",
            "model.response_model_ids must contain model.api_model_id",
        )
    context_semantics = model["context_semantics"]
    if not isinstance(context_semantics, str) or context_semantics not in _CONTEXT_SEMANTICS:
        raise SmokeError(
            "SMOKE_CONTRACT_MODEL",
            f"model.context_semantics must be one of {sorted(_CONTEXT_SEMANTICS)}",
        )
    context_tokens = _positive_int(model["context_window_tokens"], "model.context_window_tokens")
    raw_reasoning_cap = model["max_reasoning_tokens"]
    if raw_reasoning_cap is not None:
        _positive_int(raw_reasoning_cap, "model.max_reasoning_tokens")
    output_tokens = _positive_int(model["max_output_tokens"], "model.max_output_tokens")
    if output_tokens >= context_tokens:
        raise SmokeError("SMOKE_CONTRACT_MODEL", "model.max_output_tokens must be smaller than the context window")

    rate_values = {name: _positive_number(rates[name], f"rates_yuan_per_million.{name}", allow_zero=True) for name in rates}
    if not any(value > 0 for value in rate_values.values()):
        raise SmokeError("SMOKE_CONTRACT_RATE", "at least one rate must be positive")
    raw_min_charge = usage["min_charge_yuan"]
    min_charge = (
        None
        if raw_min_charge is None
        else _positive_number(raw_min_charge, "usage.min_charge_yuan", allow_zero=True)
    )

    for name in ("input_field", "output_field"):
        if not isinstance(usage[name], str) or not usage[name].strip():
            raise SmokeError("SMOKE_CONTRACT_USAGE", f"usage.{name} must be non-empty text")
    for name in ("cached_input_field", "reasoning_field"):
        if usage[name] is not None and (not isinstance(usage[name], str) or not usage[name].strip()):
            raise SmokeError("SMOKE_CONTRACT_USAGE", f"usage.{name} must be text or null")
    if not isinstance(thinking["enabled"], bool):
        raise SmokeError("SMOKE_CONTRACT_THINKING", "thinking.enabled must be boolean")
    if thinking["param"] is not None and (not isinstance(thinking["param"], str) or not thinking["param"].strip()):
        raise SmokeError("SMOKE_CONTRACT_THINKING", "thinking.param must be text or null")
    if thinking["enabled"] and not thinking["param"]:
        raise SmokeError("SMOKE_CONTRACT_THINKING", "thinking.param is required when thinking.enabled is true")

    policy = limits["rate_limit_policy"]
    if not isinstance(policy, str) or policy not in _RATE_LIMIT_POLICIES:
        raise SmokeError(
            "SMOKE_CONTRACT_LIMITS",
            f"limits.rate_limit_policy must be one of {sorted(_RATE_LIMIT_POLICIES)}",
        )
    rpm = limits["requests_per_minute"]
    if rpm is not None:
        rpm = _positive_int(rpm, "limits.requests_per_minute")
    for name in ("retry_after_supported", "idempotency_key_supported"):
        if limits[name] is not None and not isinstance(limits[name], bool):
            raise SmokeError("SMOKE_CONTRACT_LIMITS", f"limits.{name} must be boolean or null")

    urls = evidence["source_urls"]
    if (
        not isinstance(urls, list)
        or not urls
        or any(not isinstance(item, str) or not item.startswith("https://") for item in urls)
    ):
        raise SmokeError("SMOKE_CONTRACT_EVIDENCE", "evidence.source_urls must be a non-empty list of URLs")
    if not isinstance(evidence["retrieved_at"], str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", evidence["retrieved_at"]):
        raise SmokeError("SMOKE_CONTRACT_EVIDENCE", "evidence.retrieved_at must be an ISO-8601 UTC timestamp")
    if not isinstance(evidence["content_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", evidence["content_sha256"]):
        raise SmokeError("SMOKE_CONTRACT_EVIDENCE", "evidence.content_sha256 must be 64 lowercase hex characters")

    # A nullable fact that is null but not declared as undocumented is an
    # internally inconsistent contract: refuse it outright.
    nullable_facts = {
        "usage.cached_input_field": usage["cached_input_field"],
        "usage.reasoning_field": usage["reasoning_field"],
        "usage.cached_tokens_included": usage["cached_tokens_included"],
        "usage.reasoning_tokens_included": usage["reasoning_tokens_included"],
        "usage.min_charge_yuan": usage["min_charge_yuan"],
        "limits.retry_after_supported": limits["retry_after_supported"],
        "limits.idempotency_key_supported": limits["idempotency_key_supported"],
    }
    if policy == "fixed_rpm":
        nullable_facts["limits.requests_per_minute"] = limits["requests_per_minute"]
    if thinking["enabled"] is True:
        # A disabled thinking mode legitimately has no parameter; an enabled one
        # needs the documented name.
        nullable_facts["thinking.param"] = thinking["param"]
    undeclared = sorted(name for name, value in nullable_facts.items() if value is None and name not in not_documented)
    if undeclared:
        raise SmokeError(
            "SMOKE_CONTRACT_EVIDENCE",
            "nullable facts that are null must be declared in not_documented",
            missing=undeclared,
        )
    if (
        not isinstance(not_documented, list)
        or any(not isinstance(item, str) or not item.strip() for item in not_documented)
        or len(set(not_documented)) != len(not_documented)
    ):
        raise SmokeError(
            "SMOKE_CONTRACT_EVIDENCE",
            "not_documented must be a list of unique non-empty fact paths",
        )
    unknown_facts = sorted(set(not_documented) - _NOT_DOCUMENTED_VOCABULARY)
    if unknown_facts:
        raise SmokeError(
            "SMOKE_CONTRACT_EVIDENCE",
            "not_documented may only name known billing facts",
            missing=unknown_facts,
        )

    return ProviderContract(
        provider_id=provider["id"],
        display_name=provider["display_name"],
        base_url=base_url,
        chat_path=chat_path,
        api_model_id=model["api_model_id"],
        response_model_ids=tuple(response_ids),
        context_window_tokens=context_tokens,
        max_output_tokens=output_tokens,
        rate_input=rate_values["input"],
        rate_output=rate_values["output"],
        rate_cached_input=rate_values["cached_input"],
        rate_reasoning=rate_values["reasoning"],
        usage_input_field=usage["input_field"],
        usage_output_field=usage["output_field"],
        usage_cached_input_field=usage["cached_input_field"],
        usage_reasoning_field=usage["reasoning_field"],
        cached_tokens_included=_flag(usage["cached_tokens_included"], "usage.cached_tokens_included"),
        reasoning_tokens_included=_flag(usage["reasoning_tokens_included"], "usage.reasoning_tokens_included"),
        min_charge_yuan=min_charge,
        thinking_enabled=thinking["enabled"],
        thinking_param=thinking["param"],
        requests_per_minute=rpm,
        retry_after_supported=limits["retry_after_supported"],
        idempotency_key_supported=limits["idempotency_key_supported"],
        source_urls=tuple(urls),
        retrieved_at=evidence["retrieved_at"],
        content_sha256=evidence["content_sha256"],
        contract_version=1,
        not_documented=tuple(not_documented),
        context_semantics=context_semantics,
        max_reasoning_tokens=raw_reasoning_cap,
        rate_limit_policy=policy,
        contract_sha256=hashlib.sha256(raw).hexdigest(),
    )


@dataclass(frozen=True)
class SmokePlan:
    contract: ProviderContract
    worst_case_yuan: float
    ledger_path: str
    budget_yuan: float
    remaining_yuan: float
    backend_ledger_path: str = ""
    backend_budget_yuan: float = MAX_BUDGET_YUAN
    max_turns: int = MAX_TURNS


@dataclass
class SmokeReport:
    status: str
    plan: dict[str, Any]
    turn_key: str = ""
    session_id: str = ""
    turn_index: Optional[int] = None
    receipt_status: str = ""
    ledger_before: dict[str, Any] = field(default_factory=dict)
    ledger_after: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "plan": self.plan,
            "turn_key": self.turn_key,
            "session_id": self.session_id,
            "turn_index": self.turn_index,
            "receipt_status": self.receipt_status,
            "ledger_before": self.ledger_before,
            "ledger_after": self.ledger_after,
            "problems": self.problems,
        }


def _ledger_state(ledger: CostLedger) -> dict[str, Any]:
    state = ledger.state()
    outstanding = sum(
        float(entry["amount_yuan"])
        for entry in state.entries.values()
        if entry.get("settled_yuan") is None and not entry.get("rolled_back")
    )
    return {
        "budget_yuan": state.budget_yuan,
        "reserved_yuan": state.reserved_yuan,
        "committed_yuan": state.committed_yuan,
        "outstanding_yuan": outstanding,
        "remaining_yuan": state.remaining_yuan(),
    }


def preflight(
    *,
    contract_path: str,
    ledger_path: str,
    budget_yuan: float,
    execute: bool,
    backend_ledger_path: str = "",
    backend_budget_yuan: float = MAX_BUDGET_YUAN,
) -> SmokePlan:
    """Validate the contract, the dispatch facts and the ledger headroom.

    ``--execute`` additionally requires the operator to name the *backend's*
    ledger and the fixed authorization: a private empty ledger at another path
    must never look like available budget.
    """
    contract = load_contract(contract_path)
    if execute:
        missing = contract.dispatch_facts_missing()
        if missing:
            raise SmokeError(
                "SMOKE_PROVIDER_CONTRACT_INCOMPLETE",
                "paid dispatch requires documented usage/thinking/limit facts",
                missing=missing,
            )
        if not backend_ledger_path or not os.path.isabs(backend_ledger_path):
            raise SmokeError(
                "SMOKE_LEDGER_UNBOUND",
                "--execute requires --expected-backend-ledger (absolute path of the backend's shared ledger)",
            )
        if os.path.realpath(ledger_path) != os.path.realpath(backend_ledger_path):
            raise SmokeError(
                "SMOKE_LEDGER_UNBOUND",
                "--ledger must be the same file as the backend's shared ledger",
            )
        if backend_budget_yuan != MAX_BUDGET_YUAN or budget_yuan != MAX_BUDGET_YUAN:
            raise SmokeError(
                "SMOKE_BUDGET_UNAUTHORIZED",
                f"the authorized cumulative budget is {MAX_BUDGET_YUAN} CNY; a different budget is not authorized",
            )
        _verify_backend_authorization(ledger_path, contract)
    try:
        ledger = CostLedger(ledger_path, budget_yuan)
    except CostLedgerError as exc:
        raise SmokeError("SMOKE_LEDGER_INVALID", str(exc)) from exc
    state = _ledger_state(ledger)
    worst_case = contract.worst_case_yuan()
    if state["remaining_yuan"] < worst_case:
        raise SmokeError(
            "SMOKE_BUDGET_INSUFFICIENT",
            f"ledger remaining {state['remaining_yuan']:.4f} CNY is below one-turn worst case {worst_case:.4f} CNY",
        )
    return SmokePlan(
        contract=contract,
        worst_case_yuan=worst_case,
        ledger_path=os.path.abspath(ledger_path),
        budget_yuan=state["budget_yuan"],
        remaining_yuan=state["remaining_yuan"],
        backend_ledger_path=os.path.abspath(backend_ledger_path) if backend_ledger_path else "",
        backend_budget_yuan=float(backend_budget_yuan),
    )


def _verify_backend_authorization(ledger_path: str, contract: ProviderContract) -> None:
    """Refuse unless the shared ledger already carries the contract identity.

    The backend freezes its provider identity in the ledger's ``authorization``
    block. Matching it here means the smoke cannot dispatch under a different
    endpoint/model/rate table than the one this script validated.
    """
    try:
        body = json.loads(Path(ledger_path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        # A ledger that does not exist yet cannot hold prior spend or an
        # identity; the backend writes both on its first reserve, and the
        # post-turn check verifies them then.
        return
    except (OSError, json.JSONDecodeError) as exc:
        raise SmokeError("SMOKE_LEDGER_INVALID", f"backend ledger cannot be read: {exc}") from exc
    authorization = body.get("authorization") if isinstance(body, dict) else None
    entries = body.get("entries") if isinstance(body, dict) else None
    if not isinstance(authorization, dict):
        if isinstance(entries, dict) and not entries:
            # A virgin ledger: the backend writes the v3 identity on its first
            # reserve, and the post-turn check below verifies it then.
            return
        raise SmokeError("SMOKE_LEDGER_UNBOUND", "the backend ledger carries no frozen authorization identity")
    if authorization.get("acceptance_mode") is not True:
        raise SmokeError("SMOKE_LEDGER_UNBOUND", "the backend ledger was not opened in acceptance mode")
    version = authorization.get("authorization_version")
    if version == 3:
        # Version 3 must name the same provider, endpoint and contract file.
        for field, expected in (
            ("provider_id", contract.provider_id),
            ("endpoint", contract.base_url + contract.chat_path),
            ("contract_sha256", contract.contract_sha256),
        ):
            if authorization.get(field) != expected:
                raise SmokeError(
                    "SMOKE_LEDGER_IDENTITY_MISMATCH",
                    f"the backend ledger authorization.{field} differs from the frozen contract",
                )
    elif version != 2:
        raise SmokeError(
            "SMOKE_LEDGER_UNBOUND",
            "the backend ledger authorization version is not one this entry understands",
        )
    problems: list[str] = []
    if authorization.get("model_snapshot") != contract.api_model_id:
        problems.append("model_snapshot")
    if authorization.get("provider_id") != contract.provider_id:
        problems.append("provider_id")
    if authorization.get("endpoint") != contract.base_url + contract.chat_path:
        problems.append("endpoint")
    # The ledger stores CNY per 1,000 tokens; the contract publishes per 1,000,000.
    # A missing, non-finite (NaN/inf) or non-numeric value never matches.
    for field, expected in (
        ("rate_in_yuan_per_1k", contract.rate_input / 1000.0),
        ("rate_out_yuan_per_1k", contract.rate_output / 1000.0),
    ):
        value = authorization.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            problems.append(field)
        elif abs(float(value) - expected) > 1e-9:
            problems.append(field)
    if problems:
        raise SmokeError(
            "SMOKE_LEDGER_IDENTITY_MISMATCH",
            "the backend ledger identity differs from the frozen contract",
            missing=problems,
        )


def plan_payload(plan: SmokePlan, *, execute: bool) -> dict[str, Any]:
    contract = plan.contract
    return {
        "mode": "execute" if execute else "dry-run",
        "provider_id": contract.provider_id,
        "display_name": contract.display_name,
        "endpoint": contract.base_url + contract.chat_path,  # bare origin, no userinfo by validation
        "api_model_id": contract.api_model_id,
        "response_model_ids": list(contract.response_model_ids),
        "context_window_tokens": contract.context_window_tokens,
        "max_output_tokens": contract.max_output_tokens,
        "worst_case_yuan": plan.worst_case_yuan,
        "ledger_path": plan.ledger_path,
        "budget_yuan": plan.budget_yuan,
        "remaining_yuan": plan.remaining_yuan,
        "max_turns": plan.max_turns,
        "contract_version": contract.contract_version,
    }


def _claim_single_turn_key(key_file: Path, idempotency_key: str) -> None:
    """Atomically claim the one smoke turn, scoped to the shared ledger.

    ``O_CREAT|O_EXCL`` makes two concurrent processes unable to both dispatch,
    and the canonical key location (derived from the ledger path in the CLI)
    makes "use another evidence directory" impossible.
    """
    try:
        descriptor = os.open(key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise SmokeError(
            "SMOKE_KEY_EXISTS",
            "a turn key was already claimed for this ledger; query the original key instead",
        ) from exc
    try:
        os.write(descriptor, json.dumps({"idempotency_key": idempotency_key}, ensure_ascii=False).encode("utf-8"))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class TurnTransport(Protocol):
    """Exactly the four backend calls one smoke turn needs."""

    def login(self, username: str, password: str) -> str: ...

    def instantiate(self, token: str, story_package_id: str, version_id: str) -> dict[str, Any]: ...

    def submit_turn(
        self, token: str, session_id: str, idempotency_key: str, player_input: str
    ) -> dict[str, Any]: ...

    def turn_status(self, token: str, session_id: str, idempotency_key: str) -> dict[str, Any]: ...


def run_smoke(
    *,
    plan: SmokePlan,
    transport: TurnTransport,
    username: str,
    password: str,
    story_package_id: str,
    version_id: str,
    player_input: str,
    idempotency_key: str,
    poll_interval_seconds: float = 1.0,
    deadline_seconds: float = 115.0,
    key_path: Optional[str] = None,
    sleep=time.sleep,
) -> SmokeReport:
    """Run at most one turn, then reconcile the receipt and the ledger.

    The single ``submit_turn`` call below is the whole turn loop: there is no
    retry and no second key, so the entry cannot turn into a ten-game run. The
    key is persisted before the POST so a transport failure after acceptance can
    only be reconciled by querying that same key, never by sending again.
    """
    contract = plan.contract
    if not isinstance(contract, ProviderContract):
        raise SmokeError("SMOKE_PLAN_INVALID", "the plan does not carry a validated contract")
    # Re-derive everything from the contract itself: a hand-built plan object is
    # not evidence that preflight actually ran.
    if contract.dispatch_facts_missing():
        raise SmokeError(
            "SMOKE_PROVIDER_CONTRACT_INCOMPLETE",
            "paid dispatch requires documented usage/thinking/limit facts",
            missing=contract.dispatch_facts_missing(),
        )
    if plan.worst_case_yuan != contract.worst_case_yuan():
        raise SmokeError("SMOKE_PLAN_INVALID", "the plan's worst case does not match its contract")
    if not plan.backend_ledger_path or os.path.realpath(plan.ledger_path) != os.path.realpath(plan.backend_ledger_path):
        raise SmokeError("SMOKE_LEDGER_UNBOUND", "the plan is not bound to the backend's shared ledger")
    if plan.budget_yuan != MAX_BUDGET_YUAN:
        raise SmokeError("SMOKE_BUDGET_UNAUTHORIZED", "the plan budget is not the authorized cumulative budget")
    _verify_backend_authorization(plan.ledger_path, contract)
    if not key_path:
        raise SmokeError("SMOKE_KEY_REQUIRED", "the turn key must be persisted before any dispatch")
    key_file = Path(key_path)
    key_file.parent.mkdir(parents=True, exist_ok=True)
    ledger = CostLedger(plan.ledger_path, plan.budget_yuan)
    before = _ledger_state(ledger)
    if before["remaining_yuan"] < plan.worst_case_yuan:
        raise SmokeError("SMOKE_BUDGET_INSUFFICIENT", "the ledger no longer funds one worst-case turn")
    _claim_single_turn_key(key_file, idempotency_key)
    report = SmokeReport(status="running", plan=plan_payload(plan, execute=True), ledger_before=before)

    token = transport.login(username, password)
    created = transport.instantiate(token, story_package_id, version_id)
    session_id = str(created.get("session_id") or "")
    if not session_id:
        raise SmokeError("SMOKE_INSTANTIATE", "instantiate response has no session_id")
    report.session_id = session_id
    report.turn_key = idempotency_key

    submitted = transport.submit_turn(token, session_id, idempotency_key, player_input)
    report.turn_index = submitted.get("turn_index")

    deadline = time.monotonic() + deadline_seconds
    status_body: dict[str, Any] = {}
    while True:
        status_body = transport.turn_status(token, session_id, idempotency_key)
        state = str(status_body.get("status") or "")
        if state in {"committed", "aborted", "unknown"}:
            break
        if time.monotonic() >= deadline:
            break
        sleep(poll_interval_seconds)
    report.receipt_status = str(status_body.get("status") or "")

    after = _ledger_state(ledger)
    report.ledger_after = after
    if report.receipt_status != "committed":
        report.status = "pending-or-unresolved"
        report.problems.append(f"turn receipt status is {report.receipt_status or 'missing'}")
        return report
    # A committed turn must not leave an unsettled reservation behind.
    if after["outstanding_yuan"] > 1e-9:
        report.status = "reservation-outstanding"
        report.problems.append(
            f"{after['outstanding_yuan']:.4f} CNY of reservations are still unsettled after a committed turn"
        )
        return report
    spent = after["committed_yuan"] - before["committed_yuan"]
    if spent > plan.worst_case_yuan + 1e-9:
        report.status = "over-budget"
        report.problems.append(
            f"turn spent {spent:.4f} CNY above the frozen worst case {plan.worst_case_yuan:.4f} CNY"
        )
        return report
    # The provider must have answered with one of the contract's frozen model ids.
    # A receipt that does not name the dispatched model cannot be certified, so a
    # missing identity is a failure rather than a silent pass.
    model = str(status_body.get("model") or "")
    if not model:
        report.status = "identity-unverified"
        report.problems.append("the committed receipt does not report the dispatched model")
        return report
    if model not in contract.response_model_ids:
        report.status = "model-mismatch"
        report.problems.append(f"response model {model!r} is outside the frozen mapping")
        return report
    # The backend freezes its identity on the first reserve; verify it now that
    # the ledger has entries, so a virgin ledger is bound to this contract too.
    _verify_backend_authorization(plan.ledger_path, contract)

    # A certified turn must have cost something: a zero settled delta means the
    # dispatch left no attributable charge (unbounded ledger, bypassed gate, or a
    # provider that answered without billing). Refuse to certify that.
    spent = report.ledger_after["committed_yuan"] - report.ledger_before["committed_yuan"]
    floor = contract.min_charge_yuan or 0.0
    if spent <= 0 or spent + 1e-12 < floor:
        report.status = "unbilled"
        report.problems.append(
            f"the certified turn settled {spent:.4f} CNY, below the contract floor {floor:.4f}"
        )
        return report
    report.status = "ok"
    return report


class HttpTurnTransport:
    """Minimal JSON-over-HTTP transport for the loopback backend."""

    def __init__(self, base_url: str, *, timeout_seconds: float = 30.0) -> None:
        try:
            self.base_url = _require_origin(
                base_url, path="--base-url", schemes=("http", "https"), loopback_only=True
            )
        except SmokeError as exc:
            raise SmokeError("SMOKE_ENDPOINT", exc.message) from exc
        self.timeout_seconds = timeout_seconds

    def _request(self, method: str, path: str, *, body: Optional[dict] = None, token: Optional[str] = None) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.base_url + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            # Never echo the body: it may reflect credentials or user data. The
            # status code is enough to know whether a request was accepted.
            raise SmokeError("SMOKE_HTTP", f"{method} {path} returned HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise SmokeError("SMOKE_HTTP", f"{method} {path} failed: {exc.reason}") from exc

    def login(self, username: str, password: str) -> str:
        body = self._request("POST", "/auth/login", body={"username": username, "password": password})
        token = str(body.get("access_token") or "")
        if not token:
            raise SmokeError("SMOKE_LOGIN", "login response has no access_token")
        return token

    def instantiate(self, token: str, story_package_id: str, version_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/sessions/instantiate",
            body={
                "story_package_id": story_package_id,
                "version_id": version_id,
                "runtime_mode": "content_v1",
            },
            token=token,
        )

    def submit_turn(self, token: str, session_id: str, idempotency_key: str, player_input: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/game/sessions/{session_id}/turn",
            body={"action": player_input, "idempotency_key": idempotency_key},
            token=token,
        )

    def turn_status(self, token: str, session_id: str, idempotency_key: str) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/game/sessions/{session_id}/turn-status?idempotency_key={urllib.parse.quote(idempotency_key)}",
            token=token,
        )


def _read_credentials(path: str) -> tuple[str, str]:
    file_path = Path(path)
    stat = file_path.stat()
    if stat.st_mode & 0o077:
        raise SmokeError("SMOKE_CREDENTIALS", "credentials file must not be group/world accessible")
    body = json.loads(file_path.read_text(encoding="utf-8"))
    if not isinstance(body, Mapping) or set(body) != {"username", "password"}:
        raise SmokeError("SMOKE_CREDENTIALS", "credentials file must contain exactly username and password")
    return str(body["username"]), str(body["password"])


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Controlled single-turn MVP smoke entry")
    parser.add_argument("--contract", required=True, help="frozen provider contract JSON")
    parser.add_argument("--ledger", required=True, help="shared CNY ledger path")
    parser.add_argument("--budget-yuan", type=float, default=100.0)
    parser.add_argument(
        "--expected-backend-ledger",
        default="",
        help="absolute path of the backend's shared ledger; --execute requires it",
    )
    parser.add_argument("--dry-run", action="store_true", help="preflight only; never touches the network")
    parser.add_argument("--execute", action="store_true", help="run exactly one real turn")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--credentials-file")
    parser.add_argument("--story-package-id")
    parser.add_argument("--version-id")
    parser.add_argument("--player-input", default="前往外门广场")
    parser.add_argument("--idempotency-key", default="")
    parser.add_argument("--evidence-dir")
    args = parser.parse_args(argv)
    if args.dry_run == args.execute:
        parser.error("choose exactly one of --dry-run or --execute")
    try:
        plan = preflight(
            contract_path=args.contract,
            ledger_path=args.ledger,
            budget_yuan=args.budget_yuan,
            execute=args.execute,
            backend_ledger_path=args.expected_backend_ledger,
            backend_budget_yuan=MAX_BUDGET_YUAN,
        )
    except SmokeError as exc:
        print(json.dumps({"status": "refused", "code": exc.code, "message": exc.message, "missing": exc.missing}, ensure_ascii=False))
        return EXIT_PREFLIGHT
    if args.dry_run:
        print(json.dumps(
            {
                "status": "dry-run-ok",
                "plan": plan_payload(plan, execute=False),
                "dispatch_gaps": plan.contract.dispatch_facts_missing(),
            },
            ensure_ascii=False,
        ))
        return EXIT_OK

    if not (args.credentials_file and args.story_package_id and args.version_id and args.evidence_dir):
        print(json.dumps({"status": "refused", "code": "SMOKE_ARGS", "message": "--execute requires credentials, story package, version and an evidence directory"}, ensure_ascii=False))
        return EXIT_PREFLIGHT
    # The claim lives next to the shared ledger, not in a caller-chosen
    # directory, so another evidence directory cannot buy a second turn.
    key_path = f"{os.path.realpath(args.ledger)}.smoke-key.json"
    if Path(key_path).exists() and not args.idempotency_key:
        print(json.dumps({
            "status": "refused",
            "code": "SMOKE_KEY_EXISTS",
            "message": "a turn key is already persisted for this evidence directory; re-run with that --idempotency-key to reconcile it, never with a new key",
            "key_path": key_path,
        }, ensure_ascii=False))
        return EXIT_PREFLIGHT
    # Everything after preflight is a possible paid dispatch: an ambiguous
    # outcome there is "unresolved" (3), never a preflight refusal.
    try:
        username, password = _read_credentials(args.credentials_file)
        transport = HttpTurnTransport(args.base_url)
        report = run_smoke(
            plan=plan,
            transport=transport,
            username=username,
            password=password,
            story_package_id=args.story_package_id,
            version_id=args.version_id,
            player_input=args.player_input,
            idempotency_key=args.idempotency_key or f"mvp-smoke-{int(time.time())}",
            key_path=key_path,
        )
    except SmokeError as exc:
        print(json.dumps({
            "status": "unresolved",
            "code": exc.code,
            "message": exc.message,
            "missing": exc.missing,
            "turn_key": args.idempotency_key or "",
            "key_path": key_path,
        }, ensure_ascii=False))
        return EXIT_UNRESOLVED
    payload = report.as_dict()
    if args.evidence_dir:
        target = Path(args.evidence_dir)
        target.mkdir(parents=True, exist_ok=True)
        (target / "smoke-report.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False))
    if report.status == "ok":
        return EXIT_OK
    if report.status == "pending-or-unresolved":
        return EXIT_UNRESOLVED
    return EXIT_VERIFY


if __name__ == "__main__":  # pragma: no cover - CLI entry
    sys.exit(main())
