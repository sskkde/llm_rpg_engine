"""Frozen provider contract for paid dispatch.

The MVP acceptance gate used to accept only one hardcoded official OpenAI
snapshot. This module replaces that fixed condition with an evidenced,
credential-free contract file while staying fail-closed: a contract that does
not document every billing-relevant fact cannot authorize a dispatch.

The file is the same shape the controlled smoke entry validates
(``scripts/run_mvp_smoke.py``), so one frozen document drives both the offline
gate and the backend dispatch gate.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

ENV_CONTRACT_PATH = "COST_LEDGER_PROVIDER_CONTRACT_PATH"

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
_MODEL_KEYS = {
    "display_name",
    "api_model_id",
    "response_model_ids",
    "context_window_tokens",
    "max_output_tokens",
    "context_semantics",
    "max_reasoning_tokens",
}
_RATE_KEYS = {"input", "output", "cached_input", "reasoning"}
_USAGE_KEYS = {
    "input_field",
    "output_field",
    "cached_input_field",
    "reasoning_field",
    "cached_tokens_included",
    "reasoning_tokens_included",
    "min_charge_yuan",
}
_CONTEXT_SEMANTICS = {"input_plus_output", "input_only", "unknown"}
_NOT_DOCUMENTED_VOCABULARY = {
    "input_or_output_semantics",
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
    "limits.retry_after_supported",
    "limits.idempotency_key_supported",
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


class ProviderContractError(ValueError):
    """A contract is missing, malformed, or does not document a billing fact."""

    def __init__(self, code: str, message: str, *, missing: Optional[list[str]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.missing = missing or []


@dataclass(frozen=True)
class ProviderContract:
    contract_version: int
    provider_id: str
    display_name: str
    base_url: str
    chat_path: str
    api_model_id: str
    response_model_ids: tuple[str, ...]
    context_window_tokens: int
    max_output_tokens: int
    rate_input_per_million: float
    rate_output_per_million: float
    rate_cached_input_per_million: float
    rate_reasoning_per_million: float
    usage_input_field: Optional[str]
    usage_output_field: Optional[str]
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
    not_documented: tuple[str, ...] = ()
    contract_sha256: str = ""
    context_semantics: str = "unknown"
    max_reasoning_tokens: Optional[int] = None
    rate_limit_policy: str = "fixed_rpm"

    @property
    def endpoint(self) -> str:
        return self.base_url + self.chat_path

    @property
    def sdk_base_url(self) -> str:
        """The base URL an OpenAI-compatible SDK must be configured with.

        The SDK appends ``/chat/completions`` itself, so this is the contract
        endpoint minus that suffix. Binding it means the process cannot point a
        paid dispatch at a different URL than the frozen one.
        """
        return self.base_url + self.chat_path[: -len("/chat/completions")]

    def dispatch_gaps(self) -> list[str]:
        """Billing facts a paid dispatch needs; any entry blocks dispatch."""
        gaps: list[str] = list(dict.fromkeys(self.not_documented))
        if self.usage_input_field is None:
            gaps.append("usage.input_field")
        if self.usage_output_field is None:
            gaps.append("usage.output_field")
        if self.usage_cached_input_field is None:
            gaps.append("usage.cached_input_field")
        if self.usage_reasoning_field is None:
            gaps.append("usage.reasoning_field")
        if self.cached_tokens_included is None:
            gaps.append("usage.cached_tokens_included")
        if self.reasoning_tokens_included is None:
            gaps.append("usage.reasoning_tokens_included")
        if self.context_semantics == "unknown":
            gaps.append("model.context_semantics")
        if self.reasoning_tokens_included is False and self.max_reasoning_tokens is None:
            # Separate reasoning tokens are billed on top of the visible output,
            # so the reservation cannot be bounded without their documented cap.
            gaps.append("model.max_reasoning_tokens")
        if self.min_charge_yuan is None:
            gaps.append("usage.min_charge_yuan")
        if self.thinking_enabled and self.thinking_param is None:
            gaps.append("thinking.param")
        if self.rate_limit_policy == "fixed_rpm" and self.requests_per_minute is None:
            gaps.append("limits.requests_per_minute")
        if self.rate_limit_policy != "fixed_rpm" and self.requests_per_minute is not None:
            gaps.append("limits.requests_per_minute")
        if self.retry_after_supported is None:
            gaps.append("limits.retry_after_supported")
        if self.idempotency_key_supported is None:
            gaps.append("limits.idempotency_key_supported")
        return list(dict.fromkeys(gaps))

    def rates_per_1k(self) -> tuple[float, float]:
        """Conservative CNY per 1,000 tokens for reservation and settlement.

        Cached hits can only be cheaper, so the full input rate is used for
        every prompt token; reasoning tokens are charged at the higher of the
        reasoning and output rates.
        """
        rate_in = max(self.rate_input_per_million, self.rate_cached_input_per_million) / 1000.0
        rate_out = max(self.rate_output_per_million, self.rate_reasoning_per_million) / 1000.0
        return rate_in, rate_out

    def model_context(self) -> dict[str, Any]:
        """Versioned context evidence stored in the ledger authorization."""
        return {
            "snapshot_id": self.api_model_id,
            "context_window_tokens": self.context_window_tokens,
            "max_output_tokens": self.max_output_tokens,
            "source_urls": list(self.source_urls),
            "source_version": (
                f"{self.display_name} frozen provider contract v{self.contract_version} "
                f"retrieved {self.retrieved_at} (evidence sha256 {self.content_sha256})"
            ),
            "contract_sha256": self.contract_sha256,
            "provider_id": self.provider_id,
            "endpoint": self.endpoint,
        }


def _require_keys(value: Any, keys: set[str], path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ProviderContractError("CONTRACT_TYPE", f"{path} must be an object")
    missing = sorted(keys - set(value))
    unknown = sorted(set(value) - keys)
    if missing or unknown:
        raise ProviderContractError(
            "CONTRACT_KEYS",
            f"{path} must contain exactly {sorted(keys)}",
            missing=[f"{path}.{name}" for name in missing + unknown],
        )
    return value


def _text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProviderContractError("CONTRACT_TYPE", f"{path} must be a non-empty string")
    return value.strip()


def _optional_text(value: Any, path: str) -> Optional[str]:
    if value is None:
        return None
    return _text(value, path)


def _count(value: Any, path: str) -> int:
    if type(value) is not int or value <= 0:
        raise ProviderContractError("CONTRACT_TYPE", f"{path} must be a positive integer")
    return value


def _money(value: Any, path: str, *, allow_zero: bool = False) -> float:
    if type(value) is bool or not isinstance(value, (int, float)):
        raise ProviderContractError("CONTRACT_TYPE", f"{path} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        raise ProviderContractError("CONTRACT_TYPE", f"{path} must be a finite {'non-negative' if allow_zero else 'positive'} number")
    return number


def _flag(value: Any, path: str) -> Optional[bool]:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ProviderContractError("CONTRACT_TYPE", f"{path} must be boolean or null")
    return value


def _origin(value: Any, path: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(ch.isspace() or ord(ch) < 0x20 for ch in value)
        or "?" in value
        or "#" in value
    ):
        raise ProviderContractError("CONTRACT_ENDPOINT", f"{path} must be a bare URL")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.username or parsed.password or "@" in parsed.netloc:
        raise ProviderContractError("CONTRACT_ENDPOINT", f"{path} must be a credential-free HTTPS origin")
    if parsed.query or parsed.fragment or parsed.path not in ("", "/") or not parsed.hostname:
        raise ProviderContractError("CONTRACT_ENDPOINT", f"{path} must be a bare origin")
    port = parsed.port
    return f"https://{parsed.hostname}" + (f":{port}" if port else "")


def load_provider_contract(path: str | Path) -> ProviderContract:
    """Load and strictly validate one frozen contract file."""
    raw = Path(path)
    try:
        payload = raw.read_bytes()
    except OSError as exc:
        raise ProviderContractError("CONTRACT_UNREADABLE", f"cannot read the provider contract: {exc}") from exc
    try:
        body = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProviderContractError("CONTRACT_UNREADABLE", "the provider contract is not valid JSON") from exc
    body = _require_keys(body, _CONTRACT_KEYS, "contract")
    if body["contract_version"] != 1:
        raise ProviderContractError("CONTRACT_VERSION", "unsupported contract_version")

    provider = _require_keys(body["provider"], _PROVIDER_KEYS, "provider")
    model = _require_keys(body["model"], _MODEL_KEYS, "model")
    rates = _require_keys(body["rates_yuan_per_million"], _RATE_KEYS, "rates_yuan_per_million")
    usage = _require_keys(body["usage"], _USAGE_KEYS, "usage")
    thinking = _require_keys(body["thinking"], _THINKING_KEYS, "thinking")
    limits = _require_keys(body["limits"], _LIMIT_KEYS, "limits")
    evidence = _require_keys(body["evidence"], _EVIDENCE_KEYS, "evidence")

    api_model_id = _text(model["api_model_id"], "model.api_model_id")
    response_ids = model["response_model_ids"]
    if not isinstance(response_ids, list) or not response_ids or api_model_id not in response_ids:
        raise ProviderContractError(
            "CONTRACT_MODEL", "model.response_model_ids must list the API model id"
        )
    context_semantics = model["context_semantics"]
    if not isinstance(context_semantics, str) or context_semantics not in _CONTEXT_SEMANTICS:
        raise ProviderContractError(
            "CONTRACT_MODEL",
            f"model.context_semantics must be one of {sorted(_CONTEXT_SEMANTICS)}",
        )
    context_tokens = _count(model["context_window_tokens"], "model.context_window_tokens")
    raw_reasoning_cap = model["max_reasoning_tokens"]
    if raw_reasoning_cap is not None and _count(raw_reasoning_cap, "model.max_reasoning_tokens") <= 0:
        raise ProviderContractError("CONTRACT_MODEL", "max_reasoning_tokens must be positive")
    output_tokens = _count(model["max_output_tokens"], "model.max_output_tokens")
    if output_tokens > context_tokens:
        raise ProviderContractError("CONTRACT_MODEL", "max_output_tokens cannot exceed the context window")

    policy = limits["rate_limit_policy"]
    if not isinstance(policy, str) or policy not in _RATE_LIMIT_POLICIES:
        raise ProviderContractError(
            "CONTRACT_LIMITS", f"limits.rate_limit_policy must be one of {sorted(_RATE_LIMIT_POLICIES)}"
        )
    thinking_enabled = thinking["enabled"]
    if not isinstance(thinking_enabled, bool):
        raise ProviderContractError("CONTRACT_THINKING", "thinking.enabled must be boolean")
    thinking_param = _optional_text(thinking["param"], "thinking.param")
    if thinking_enabled and thinking_param is None:
        raise ProviderContractError("CONTRACT_THINKING", "an enabled thinking mode needs its documented parameter")

    urls = evidence["source_urls"]
    if not isinstance(urls, list) or not urls or any(not isinstance(item, str) or not item.startswith("https://") for item in urls):
        raise ProviderContractError("CONTRACT_EVIDENCE", "evidence.source_urls must be HTTPS URLs")
    content_sha = evidence["content_sha256"]
    if not isinstance(content_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", content_sha):
        raise ProviderContractError("CONTRACT_EVIDENCE", "evidence.content_sha256 must be a sha256 hex digest")

    not_documented = body["not_documented"]
    if (
        not isinstance(not_documented, list)
        or any(not isinstance(item, str) or not item.strip() for item in not_documented)
        or len(set(not_documented)) != len(not_documented)
    ):
        raise ProviderContractError(
            "CONTRACT_EVIDENCE", "not_documented must be a list of unique non-empty fact paths"
        )

    nullable = {
        "usage.cached_input_field": usage["cached_input_field"],
        "usage.reasoning_field": usage["reasoning_field"],
        "usage.cached_tokens_included": usage["cached_tokens_included"],
        "usage.reasoning_tokens_included": usage["reasoning_tokens_included"],
        "usage.min_charge_yuan": usage["min_charge_yuan"],
        "limits.retry_after_supported": limits["retry_after_supported"],
        "limits.idempotency_key_supported": limits["idempotency_key_supported"],
    }
    unknown_facts = sorted(set(not_documented) - _NOT_DOCUMENTED_VOCABULARY)
    if unknown_facts:
        raise ProviderContractError(
            "CONTRACT_EVIDENCE",
            "not_documented may only name known billing facts",
            missing=unknown_facts,
        )
    undeclared = sorted(name for name, value in nullable.items() if value is None and name not in not_documented)
    if undeclared:
        raise ProviderContractError(
            "CONTRACT_EVIDENCE",
            "nullable facts that are null must be declared in not_documented",
            missing=undeclared,
        )

    chat_path = provider["chat_completions_path"]
    segments = chat_path.split("/") if isinstance(chat_path, str) else []
    if (
        not isinstance(chat_path, str)
        or not chat_path.startswith("/")
        or "//" in chat_path
        or any(token in chat_path for token in ("?", "#", "@", "\\", " ", "%"))
        or any(segment in (".", "..") for segment in segments)
        or not chat_path.endswith("/chat/completions")
    ):
        raise ProviderContractError(
            "CONTRACT_ENDPOINT",
            "provider.chat_completions_path must be a plain absolute path ending in /chat/completions",
        )

    return ProviderContract(
        contract_version=1,
        provider_id=_text(provider["id"], "provider.id"),
        display_name=_text(provider["display_name"], "provider.display_name"),
        base_url=_origin(provider["base_url"], "provider.base_url"),
        chat_path=chat_path,
        api_model_id=api_model_id,
        response_model_ids=tuple(_text(item, "model.response_model_ids[]") for item in response_ids),
        context_window_tokens=context_tokens,
        max_output_tokens=output_tokens,
        rate_input_per_million=_money(rates["input"], "rates_yuan_per_million.input"),
        rate_output_per_million=_money(rates["output"], "rates_yuan_per_million.output"),
        rate_cached_input_per_million=_money(rates["cached_input"], "rates_yuan_per_million.cached_input", allow_zero=True),
        rate_reasoning_per_million=_money(rates["reasoning"], "rates_yuan_per_million.reasoning", allow_zero=True),
        usage_input_field=_optional_text(usage["input_field"], "usage.input_field"),
        usage_output_field=_optional_text(usage["output_field"], "usage.output_field"),
        usage_cached_input_field=_optional_text(usage["cached_input_field"], "usage.cached_input_field"),
        usage_reasoning_field=_optional_text(usage["reasoning_field"], "usage.reasoning_field"),
        cached_tokens_included=_flag(usage["cached_tokens_included"], "usage.cached_tokens_included"),
        reasoning_tokens_included=_flag(usage["reasoning_tokens_included"], "usage.reasoning_tokens_included"),
        context_semantics=context_semantics,
        max_reasoning_tokens=raw_reasoning_cap,
        rate_limit_policy=policy,
        min_charge_yuan=(
            None
            if usage["min_charge_yuan"] is None
            else _money(usage["min_charge_yuan"], "usage.min_charge_yuan", allow_zero=True)
        ),
        thinking_enabled=thinking_enabled,
        thinking_param=thinking_param,
        requests_per_minute=(
            None
            if limits["requests_per_minute"] is None
            else _count(limits["requests_per_minute"], "limits.requests_per_minute")
        ),
        retry_after_supported=_flag(limits["retry_after_supported"], "limits.retry_after_supported"),
        idempotency_key_supported=_flag(limits["idempotency_key_supported"], "limits.idempotency_key_supported"),
        source_urls=tuple(urls),
        retrieved_at=_text(evidence["retrieved_at"], "evidence.retrieved_at"),
        content_sha256=content_sha,
        not_documented=tuple(not_documented),
        contract_sha256=hashlib.sha256(payload).hexdigest(),
    )


def normalize_usage(usage: Mapping[str, Any], contract: ProviderContract) -> dict[str, int]:
    """Map the provider's declared usage fields onto the canonical names.

    The canonical names feed the ledger's ``actual_cost_yuan``. A usage object
    that does not carry every declared field is refused instead of being billed
    as zero, and non-integer or negative counts are refused too.
    """
    input_field = contract.usage_input_field
    output_field = contract.usage_output_field
    if input_field is None or output_field is None:
        raise ProviderContractError("CONTRACT_INCOMPLETE", "usage field names are not documented")

    def read(field: Optional[str], path: str, *, required: bool = True) -> Optional[int]:
        if field is None:
            return None
        if field not in usage:
            if required:
                raise ProviderContractError("CONTRACT_USAGE_MISSING", f"usage is missing {path} ({field!r})")
            # A detail field the provider simply did not report means zero extra
            # tokens when the contract says those tokens are included in the
            # totals; only a separately billed line must be present.
            return 0
        value = usage[field]
        if type(value) is not int or value < 0:
            raise ProviderContractError("CONTRACT_USAGE_INVALID", f"usage.{path} must be a non-negative integer")
        return value

    normalized = {
        "prompt_tokens": read(input_field, "input"),
        "completion_tokens": read(output_field, "output"),
        "cached_tokens": read(
            contract.usage_cached_input_field,
            "cached_input",
            required=contract.cached_tokens_included is False,
        ),
        "reasoning_tokens": read(
            contract.usage_reasoning_field,
            "reasoning",
            required=contract.reasoning_tokens_included is False,
        ),
    }
    return {name: value for name, value in normalized.items() if value is not None}


def contract_from_env() -> Optional[ProviderContract]:
    """The configured frozen contract, or None when this deployment keeps the default gate."""
    import os

    path = os.getenv(ENV_CONTRACT_PATH, "").strip()
    if not path:
        return None
    if not os.path.isabs(path):
        raise ProviderContractError("CONTRACT_PATH", f"{ENV_CONTRACT_PATH} must be an absolute path")
    return load_provider_contract(path)
