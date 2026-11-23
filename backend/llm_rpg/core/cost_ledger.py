"""Durable, cross-process reservation ledger for provider dispatch.

A configured ledger is shared by all runners on the authorized test host. A
separate, stable ``<ledger>.lock`` inode serializes read/modify/write operations;
the JSON payload itself is atomically replaced and both the payload and parent
directory are fsynced. Unknown usage consumes the full reservation. Known usage
is settled from that dispatch's frozen CNY rates (never from the legacy audit
price table); an observed under-reservation is recorded in full and blocks every
subsequent dispatch.

The UTF-8 byte/framing calculation is only an input-admission estimate, not a
provider-token upper bound. Acceptance mode instead requires an exact verified
model snapshot and reserves its documented full context window plus the request's
maximum output tokens; source/version metadata is frozen in the durable ledger
authorization. Unknown snapshots fail closed.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from typing import Any, Mapping, Optional


class CostLedgerError(Exception):
    """The ledger cannot guarantee a reservation: refuse the paid call."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class LedgerState:
    budget_yuan: float
    reserved_yuan: float
    settled_yuan: float
    entries: Mapping[str, Mapping[str, Any]]

    @property
    def committed_yuan(self) -> float:
        return self.reserved_yuan

    def remaining_yuan(self) -> float:
        return max(0.0, self.budget_yuan - self.reserved_yuan)


_SCHEMA_VERSION = 1
_ACCEPTANCE_BUDGET_YUAN = 100.0
_ACCEPTANCE_INPUT_ADMISSION_ESTIMATE_CAP = 16000
_ADMISSION_FRAMING_ESTIMATE_PER_MESSAGE = 16
_ADMISSION_FRAMING_ESTIMATE_PER_REQUEST = 32
from .provider_contract import ProviderContractError, contract_from_env

_VERIFIED_ACCEPTANCE_MODEL_CONTEXTS = {
    "gpt-4o-2024-08-06": {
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
    },
}


def acceptance_mode_enabled() -> bool:
    """Whether the explicitly opted-in MVP paid-acceptance gate is active."""
    raw = os.getenv("COST_LEDGER_ACCEPTANCE_MODE", "").strip().lower()
    if raw in {"", "0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    raise CostLedgerError(
        "COST_LEDGER_ACCEPTANCE_MODE",
        "COST_LEDGER_ACCEPTANCE_MODE must be a boolean value",
    )


def _finite_number(value: Any, field: str, *, allow_zero: bool = True) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CostLedgerError("COST_LEDGER_CORRUPT", f"{field} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, ValueError) as exc:
        raise CostLedgerError("COST_LEDGER_CORRUPT", f"{field} is outside the finite number range") from exc
    if not math.isfinite(number) or number < 0 or (not allow_zero and number == 0):
        raise CostLedgerError("COST_LEDGER_CORRUPT", f"{field} must be a finite positive number")
    return number


def _reject_json_constant(value: str):
    raise ValueError(f"non-finite JSON number {value} is not permitted")


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r} is not permitted")
        result[key] = value
    return result


def _validate_finite_json(value: Any) -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CostLedgerError("COST_LEDGER_CORRUPT", "ledger contains a non-finite JSON number")
        return
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise CostLedgerError("COST_LEDGER_CORRUPT", "ledger JSON object keys must be strings")
            _validate_finite_json(child)
        return
    if isinstance(value, list):
        for child in value:
            _validate_finite_json(child)
        return
    raise CostLedgerError("COST_LEDGER_CORRUPT", f"ledger value {type(value).__name__} is not JSON-compatible")


def _round_yuan_up(value: Decimal) -> float:
    if not value.is_finite() or value < 0:
        raise CostLedgerError("COST_LEDGER_AMOUNT", "computed CNY amount is not finite and non-negative")
    try:
        rounded = value.quantize(Decimal("0.0001"), rounding=ROUND_CEILING)
        result = float(rounded)
    except (InvalidOperation, OverflowError) as exc:
        raise CostLedgerError("COST_LEDGER_AMOUNT", "computed CNY amount is invalid") from exc
    if not math.isfinite(result):
        raise CostLedgerError("COST_LEDGER_AMOUNT", "computed CNY amount is outside the finite range")
    return result


def chat_input_admission_estimate(messages) -> int:
    """Estimate text-message load from UTF-8 bytes and heuristic framing.

    This is an admission heuristic only: provider tokenization and request
    framing are not bounded by this calculation. Paid acceptance reservations
    use an exact snapshot's full documented context window independently.
    """
    try:
        message_list = list(messages)
        text_bytes = 0
        for message in message_list:
            role = message.role
            content = message.content
            if not isinstance(role, str) or not isinstance(content, str):
                raise TypeError("chat role/content must be strings")
            text_bytes += len(role.encode("utf-8")) + len(content.encode("utf-8"))
    except (AttributeError, TypeError, UnicodeEncodeError) as exc:
        raise CostLedgerError("COST_LEDGER_INPUT_BOUND", "cannot compute the UTF-8 input-admission estimate") from exc
    return (
        text_bytes
        + len(message_list) * _ADMISSION_FRAMING_ESTIMATE_PER_MESSAGE
        + _ADMISSION_FRAMING_ESTIMATE_PER_REQUEST
    )


def conservative_chat_input_token_upper(messages) -> int:
    """Deprecated compatibility alias; this is not a strict token upper bound."""
    return chat_input_admission_estimate(messages)


class CostLedger:
    """One durable CNY reservation ledger; one authorization per file path."""

    def __init__(self, path: str, budget_yuan: float) -> None:
        if isinstance(path, os.PathLike):
            path = os.fspath(path)
        if not isinstance(path, str) or not path.strip():
            raise CostLedgerError("COST_LEDGER_PATH", "a ledger path is required")
        budget = _finite_number(budget_yuan, "budget_yuan", allow_zero=False)
        self.path = os.path.abspath(path)
        # The lock inode is never replaced. Locking the JSON inode itself would
        # split synchronization when atomic rename swaps that inode.
        self.lock_path = self.path + ".lock"
        self.budget_yuan = budget

    def _new_body(self) -> dict[str, Any]:
        return {
            "schema_version": _SCHEMA_VERSION,
            "ledger_id": uuid.uuid4().hex,
            "budget_yuan": self.budget_yuan,
            "entries": {},
            "authorization": None,
            "blocked": False,
        }

    def _validate_body(self, body: Any) -> dict[str, Any]:
        if (
            not isinstance(body, dict)
            or isinstance(body.get("schema_version"), bool)
            or not isinstance(body.get("schema_version"), int)
            or body.get("schema_version") != _SCHEMA_VERSION
            or not isinstance(body.get("ledger_id"), str)
            or not body.get("ledger_id")
            or not isinstance(body.get("entries"), dict)
            or not isinstance(body.get("blocked", False), bool)
        ):
            raise CostLedgerError("COST_LEDGER_CORRUPT", "ledger body has an unsupported shape")
        _validate_finite_json(body)

        stored_budget = _finite_number(body.get("budget_yuan"), "budget_yuan", allow_zero=False)
        if stored_budget != self.budget_yuan:
            raise CostLedgerError(
                "COST_LEDGER_BUDGET_CONFLICT",
                "ledger budget differs from the requested authorization; refusing reset",
            )
        authorization = body.get("authorization")
        if authorization is not None and not isinstance(authorization, dict):
            raise CostLedgerError("COST_LEDGER_CORRUPT", "ledger authorization has an unsupported shape")
        if "block_reason" in body:
            if not isinstance(body["block_reason"], str) or not body.get("blocked", False):
                raise CostLedgerError("COST_LEDGER_CORRUPT", "ledger block_reason requires a blocked ledger")

        under_reserved_seen = False
        for reservation_id, entry in body["entries"].items():
            if not isinstance(reservation_id, str) or not isinstance(entry, dict):
                raise CostLedgerError("COST_LEDGER_CORRUPT", "ledger entry has an unsupported shape")
            amount = _finite_number(entry.get("amount_yuan"), "entry.amount_yuan")
            settled = entry.get("settled_yuan")
            settled_number = None if settled is None else _finite_number(settled, "entry.settled_yuan")
            for flag in ("usage_unknown", "under_reserved", "rolled_back"):
                if flag in entry and not isinstance(entry[flag], bool):
                    raise CostLedgerError("COST_LEDGER_CORRUPT", f"entry.{flag} must be boolean")
            rolled_back = entry.get("rolled_back", False)
            usage_unknown = entry.get("usage_unknown", False)
            under_reserved = entry.get("under_reserved", False)
            if rolled_back and (amount != 0 or settled is not None or usage_unknown):
                raise CostLedgerError("COST_LEDGER_CORRUPT", "rolled-back entries cannot have a settlement")
            if usage_unknown and (settled_number is None or settled_number != amount):
                raise CostLedgerError("COST_LEDGER_CORRUPT", "unknown usage must retain the full reservation")
            if settled_number is not None and under_reserved != (settled_number > amount):
                raise CostLedgerError("COST_LEDGER_CORRUPT", "under-reservation marker disagrees with actual settlement")
            under_reserved_seen = under_reserved_seen or under_reserved
        if under_reserved_seen and not body.get("blocked", False):
            raise CostLedgerError("COST_LEDGER_CORRUPT", "under-reserved ledger is not blocked")
        return body

    def _read_lock_metadata(self, lock_fd: int) -> Optional[dict[str, Any]]:
        try:
            if os.fstat(lock_fd).st_size > 4096:
                raise CostLedgerError("COST_LEDGER_LOCK_CORRUPT", "lock metadata is unexpectedly large")
            os.lseek(lock_fd, 0, os.SEEK_SET)
            raw = os.read(lock_fd, 4096)
        except OSError as exc:
            raise CostLedgerError("COST_LEDGER_UNAVAILABLE", f"cannot read ledger lock metadata: {exc}") from exc
        if not raw:
            return None
        try:
            metadata = json.loads(
                raw.decode("utf-8"),
                parse_constant=_reject_json_constant,
                object_pairs_hook=_strict_object,
            )
            _validate_finite_json(metadata)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise CostLedgerError("COST_LEDGER_LOCK_CORRUPT", f"lock metadata is invalid: {exc}") from exc
        if (
            not isinstance(metadata, dict)
            or isinstance(metadata.get("lock_schema_version"), bool)
            or not isinstance(metadata.get("lock_schema_version"), int)
            or metadata.get("lock_schema_version") != 1
            or not isinstance(metadata.get("ledger_id"), str)
            or not metadata.get("ledger_id")
        ):
            raise CostLedgerError("COST_LEDGER_LOCK_CORRUPT", "lock metadata has an unsupported shape")
        budget = _finite_number(metadata.get("budget_yuan"), "lock.budget_yuan", allow_zero=False)
        if budget != self.budget_yuan:
            raise CostLedgerError(
                "COST_LEDGER_BUDGET_CONFLICT",
                "lock authorization budget differs; refusing to reset the ledger",
            )
        return metadata

    def _write_lock_metadata(self, lock_fd: int, body: Mapping[str, Any]) -> None:
        metadata = {
            "lock_schema_version": 1,
            "ledger_id": body["ledger_id"],
            "budget_yuan": body["budget_yuan"],
        }
        try:
            payload = json.dumps(metadata, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
            os.ftruncate(lock_fd, 0)
            os.lseek(lock_fd, 0, os.SEEK_SET)
            written = 0
            while written < len(payload):
                count = os.write(lock_fd, payload[written:])
                if count <= 0:
                    raise OSError("short write while persisting lock authorization")
                written += count
            os.fsync(lock_fd)
        except (OSError, TypeError, ValueError) as exc:
            raise CostLedgerError("COST_LEDGER_UNAVAILABLE", f"cannot persist lock authorization: {exc}") from exc

    def _read_body(self, lock_metadata: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        try:
            with open(self.path, "rb") as handle:
                raw = handle.read()
        except FileNotFoundError:
            if lock_metadata is not None:
                raise CostLedgerError(
                    "COST_LEDGER_MISSING",
                    "ledger payload disappeared after its lock authorization was recorded",
                )
            return self._new_body()
        except OSError as exc:
            raise CostLedgerError("COST_LEDGER_UNAVAILABLE", f"cannot read ledger: {exc}") from exc

        # A present empty file may be a truncation/crash artifact and must never
        # reset the authorization. The missing-file case is only fresh if the
        # stable sidecar has no committed ledger identity.
        if not raw:
            raise CostLedgerError("COST_LEDGER_CORRUPT", "ledger file exists but is empty")
        try:
            body = json.loads(
                raw.decode("utf-8"),
                parse_constant=_reject_json_constant,
                object_pairs_hook=_strict_object,
            )
            _validate_finite_json(body)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise CostLedgerError("COST_LEDGER_CORRUPT", f"ledger file is not valid strict JSON: {exc}") from exc

        # Upgrade earlier schema-1 payloads in-place without dropping entries.
        if isinstance(body, dict) and body.get("schema_version") == _SCHEMA_VERSION and not body.get("ledger_id"):
            body["ledger_id"] = (
                lock_metadata["ledger_id"] if lock_metadata is not None else uuid.uuid4().hex
            )
        if lock_metadata is not None and isinstance(body, dict):
            if body.get("ledger_id") != lock_metadata["ledger_id"]:
                raise CostLedgerError("COST_LEDGER_LOCK_CONFLICT", "lock and payload ledger identities differ")
        return self._validate_body(body)

    def _write_body(self, body: dict[str, Any], directory: str) -> None:
        self._validate_body(body)
        payload = json.dumps(
            body,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        fd, temp_path = tempfile.mkstemp(prefix=".cost-ledger-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            dir_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except BaseException:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise

    def _mutate(self, mutate) -> dict[str, Any]:
        """Lock a stable sibling inode, mutate strictly, replace and fsync."""
        directory = os.path.dirname(self.path) or "."
        lock_fd: Optional[int] = None
        try:
            os.makedirs(directory, exist_ok=True)
            payload_exists = os.path.exists(self.path)
            if payload_exists:
                # Never create a replacement lock inode for an existing ledger:
                # that would split synchronization from a process holding the old one.
                lock_fd = os.open(self.lock_path, os.O_RDWR, 0o600)
                lock_created = False
            else:
                try:
                    lock_fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
                    lock_created = True
                except FileExistsError:
                    lock_fd = os.open(self.lock_path, os.O_RDWR, 0o600)
                    lock_created = False
            if lock_created:
                dir_fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except OSError as exc:
            if lock_fd is not None:
                os.close(lock_fd)
            raise CostLedgerError("COST_LEDGER_UNAVAILABLE", f"cannot open ledger lock: {exc}") from exc

        locked = False
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            locked = True
            lock_metadata = self._read_lock_metadata(lock_fd)
            body = self._read_body(lock_metadata)
            updated = mutate(body)
            updated = self._validate_body(updated)
            if lock_metadata is not None and updated["ledger_id"] != lock_metadata["ledger_id"]:
                raise CostLedgerError("COST_LEDGER_LOCK_CONFLICT", "ledger identity cannot change")
            if lock_metadata is None:
                self._write_lock_metadata(lock_fd, updated)
            self._write_body(updated, directory)
            return updated
        except CostLedgerError:
            raise
        except OSError as exc:
            raise CostLedgerError("COST_LEDGER_UNAVAILABLE", f"ledger I/O failed: {exc}") from exc
        finally:
            try:
                if locked:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)

    @staticmethod
    def _exposure(entry: Mapping[str, Any]) -> float:
        if entry.get("settled_yuan") is None:
            return float(entry["amount_yuan"])
        return float(entry["settled_yuan"])

    @staticmethod
    def _aggregate(values) -> float:
        total = 0.0
        for value in values:
            total += float(value)
            if not math.isfinite(total):
                raise CostLedgerError("COST_LEDGER_CORRUPT", "ledger aggregate is not finite")
        return total

    def state(self) -> LedgerState:
        body = self._mutate(lambda current: current)
        reserved = self._aggregate(self._exposure(entry) for entry in body["entries"].values())
        settled = self._aggregate(
            float(entry["settled_yuan"])
            for entry in body["entries"].values()
            if entry.get("settled_yuan") is not None
        )
        return LedgerState(
            budget_yuan=float(body["budget_yuan"]),
            reserved_yuan=reserved,
            settled_yuan=settled,
            entries=dict(body["entries"]),
        )

    def reserve(
        self,
        amount_yuan: float,
        purpose: str,
        *,
        authorization: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Reserve a supplied CNY amount; reject auth changes and observed under-runs."""
        amount = _finite_number(amount_yuan, "reservation amount", allow_zero=False)
        reservation_id = uuid.uuid4().hex
        normalized_authorization = dict(authorization) if authorization is not None else None

        def _reserve(body: dict[str, Any]) -> dict[str, Any]:
            stored_authorization = body.get("authorization")
            if stored_authorization is None:
                if body["entries"] and normalized_authorization is not None:
                    raise CostLedgerError(
                        "COST_LEDGER_AUTHORIZATION_CONFLICT",
                        "existing reservations have no matching frozen authorization",
                    )
                if normalized_authorization is not None:
                    body["authorization"] = normalized_authorization
            elif normalized_authorization != stored_authorization:
                raise CostLedgerError(
                    "COST_LEDGER_AUTHORIZATION_CONFLICT",
                    "model, context provenance, rate, cap, or acceptance authorization changed for this ledger",
                )

            if body.get("blocked") or any(entry.get("under_reserved") for entry in body["entries"].values()):
                raise CostLedgerError(
                    "COST_LEDGER_UNDER_RESERVED",
                    "ledger is blocked after an observed under-reserved provider attempt",
                )
            exposure_decimal = sum(
                (Decimal(str(self._exposure(entry))) for entry in body["entries"].values()),
                start=Decimal(0),
            )
            if exposure_decimal + Decimal(str(amount)) > Decimal(str(self.budget_yuan)):
                exposure = float(exposure_decimal)
                raise CostLedgerError(
                    "COST_LEDGER_EXHAUSTED",
                    f"budget {self.budget_yuan} exhausted (exposure {exposure}; needs {amount})",
                )
            body["entries"][reservation_id] = {
                "amount_yuan": amount,
                "purpose": str(purpose)[:120],
                "created_at": datetime.now().isoformat(),
                "settled_yuan": None,
            }
            return body

        self._mutate(_reserve)
        return reservation_id

    def settle(
        self,
        reservation_id: str,
        actual_yuan: Optional[float],
        *,
        block_reason: Optional[str] = None,
    ) -> float:
        """Settle with frozen-rate actual CNY; unknown usage retains reservation.

        If actual cost exceeds its reservation, the complete actual is persisted,
        the ledger is blocked, and an error is raised only after durable write.
        """
        actual = None if actual_yuan is None else _finite_number(actual_yuan, "actual_yuan")
        under_reserved = False

        def _settle(body: dict[str, Any]) -> dict[str, Any]:
            nonlocal under_reserved
            entry = body["entries"].get(reservation_id)
            if entry is None:
                raise CostLedgerError("COST_LEDGER_UNKNOWN_RESERVATION", f"reservation {reservation_id!r} does not exist")
            if entry.get("settled_yuan") is not None or entry.get("rolled_back"):
                raise CostLedgerError("COST_LEDGER_ALREADY_SETTLED", f"reservation {reservation_id!r} is already settled or released")
            if actual is None:
                entry["settled_yuan"] = float(entry["amount_yuan"])
                entry["usage_unknown"] = True
            else:
                # Never clamp a real provider overage to the reservation amount.
                entry["settled_yuan"] = actual
                if actual > float(entry["amount_yuan"]):
                    entry["under_reserved"] = True
                    body["blocked"] = True
                    under_reserved = True
            if block_reason is not None:
                body["blocked"] = True
                body["block_reason"] = str(block_reason)[:120]
            return body

        body = self._mutate(_settle)
        settled = float(body["entries"][reservation_id]["settled_yuan"])
        if under_reserved:
            raise CostLedgerError(
                "COST_LEDGER_UNDER_RESERVED",
                f"actual CNY {settled} exceeded reservation; full overage recorded and ledger blocked",
            )
        return settled

    def rollback(self, reservation_id: str, *, reason: str = "cancelled") -> None:
        """Release a reservation only when no provider dispatch occurred."""

        def _rollback(body: dict[str, Any]) -> dict[str, Any]:
            entry = body["entries"].get(reservation_id)
            if entry is None:
                raise CostLedgerError("COST_LEDGER_UNKNOWN_RESERVATION", f"reservation {reservation_id!r} does not exist")
            if entry.get("settled_yuan") is not None:
                raise CostLedgerError("COST_LEDGER_ALREADY_SETTLED", f"reservation {reservation_id!r} is already settled")
            entry["rolled_back"] = True
            entry["rollback_reason"] = str(reason)[:120]
            entry["amount_yuan"] = 0.0
            return body

        self._mutate(_rollback)


def reserve_for_dispatch(
    ledger: CostLedger,
    *,
    input_tokens_upper: int,
    max_output_tokens: int,
    rate_in_yuan_per_1k: float,
    rate_out_yuan_per_1k: float,
    purpose: str = "provider_dispatch",
    authorization: Optional[Mapping[str, Any]] = None,
    min_charge_yuan: float = 0.0,
) -> str:
    """Reserve from supplied input/output budgets under frozen CNY rates.

    In acceptance mode ``input_tokens_upper`` must be the verified full context
    cap. Outside that mode it may be the documented admission estimate only.
    """
    for field, value in (("input_tokens_upper", input_tokens_upper), ("max_output_tokens", max_output_tokens)):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise CostLedgerError("COST_LEDGER_AMOUNT", f"{field} must be a positive integer")
    rate_in = _finite_number(rate_in_yuan_per_1k, "rate_in_yuan_per_1k")
    rate_out = _finite_number(rate_out_yuan_per_1k, "rate_out_yuan_per_1k")
    try:
        estimated_decimal = (
            Decimal(input_tokens_upper) / Decimal(1000) * Decimal(str(rate_in))
            + Decimal(max_output_tokens) / Decimal(1000) * Decimal(str(rate_out))
        )
    except (InvalidOperation, OverflowError) as exc:
        raise CostLedgerError("COST_LEDGER_AMOUNT", "reservation calculation is invalid") from exc
    floor = _finite_number(min_charge_yuan, "min_charge_yuan")
    if floor < 0:
        raise CostLedgerError("COST_LEDGER_AMOUNT", "min_charge_yuan must be non-negative")
    if floor:
        # The provider bills at least the minimum charge per request, so the
        # reservation must cover whichever is larger.
        estimated_decimal = max(estimated_decimal, Decimal(str(floor)))
    estimated = _round_yuan_up(estimated_decimal)
    if estimated <= 0:
        estimated = 0.0001
    return ledger.reserve(estimated, purpose=purpose, authorization=authorization)


def actual_cost_yuan_from_contract(usage: Optional[Mapping[str, Any]], *, contract) -> Optional[float]:
    """Exact CNY from normalized usage under the contract's declared accounting.

    ``cached_tokens_included`` / ``reasoning_tokens_included`` say whether those
    tokens are already counted inside prompt/completion; when they are not, they
    are billed as their own lines at the contract's rates. The minimum charge is
    a floor on the whole request.
    """
    if usage is None:
        return None
    def read(name: str) -> int:
        value = usage.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise CostLedgerError("COST_LEDGER_AMOUNT", f"usage.{name} must be a non-negative integer")
        return value

    prompt = read("prompt_tokens")
    completion = read("completion_tokens")
    cached = 0 if contract.cached_tokens_included else read("cached_tokens")
    reasoning = 0 if contract.reasoning_tokens_included else read("reasoning_tokens")
    if prompt == 0 and completion == 0 and cached == 0 and reasoning == 0:
        # A provider that reports no tokens at all did not report usable usage;
        # the reservation must stay held rather than be released as free.
        return None
    try:
        amount = (
            Decimal(prompt) / Decimal(1000) * Decimal(str(contract.rate_input_per_million / 1000.0))
            + Decimal(cached) / Decimal(1000) * Decimal(str(contract.rate_cached_input_per_million / 1000.0))
            + Decimal(completion) / Decimal(1000) * Decimal(str(contract.rate_output_per_million / 1000.0))
            + Decimal(reasoning) / Decimal(1000) * Decimal(str(contract.rate_reasoning_per_million / 1000.0))
        )
    except (InvalidOperation, OverflowError) as exc:
        raise CostLedgerError("COST_LEDGER_AMOUNT", "actual cost calculation is invalid") from exc
    if contract.min_charge_yuan is not None and Decimal(str(contract.min_charge_yuan)) > amount:
        amount = Decimal(str(contract.min_charge_yuan))
    return _round_yuan_up(amount)


def actual_cost_yuan(
    usage: Optional[Mapping[str, Any]],
    *,
    rate_in_yuan_per_1k: float,
    rate_out_yuan_per_1k: float,
    min_charge_yuan: float = 0.0,
) -> Optional[float]:
    """Calculate actual CNY only from complete, valid provider token usage.

    Missing or malformed usage is unknown and returns ``None`` so the full
    reservation remains charged. The legacy ``LLMService._estimate_cost`` table
    is not used for ledger settlement.
    """
    if not isinstance(usage, Mapping):
        return None
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    if (
        isinstance(prompt_tokens, bool)
        or not isinstance(prompt_tokens, int)
        or prompt_tokens < 0
        or isinstance(completion_tokens, bool)
        or not isinstance(completion_tokens, int)
        or completion_tokens < 0
    ):
        return None
    # Zero/zero usage on a paid dispatch is not reliable evidence of zero cost.
    if prompt_tokens == 0 and completion_tokens == 0:
        return None
    rate_in = _finite_number(rate_in_yuan_per_1k, "rate_in_yuan_per_1k")
    rate_out = _finite_number(rate_out_yuan_per_1k, "rate_out_yuan_per_1k")
    try:
        amount = (
            Decimal(prompt_tokens) / Decimal(1000) * Decimal(str(rate_in))
            + Decimal(completion_tokens) / Decimal(1000) * Decimal(str(rate_out))
        )
    except (InvalidOperation, OverflowError) as exc:
        raise CostLedgerError("COST_LEDGER_AMOUNT", "actual cost calculation is invalid") from exc
    floor = _finite_number(min_charge_yuan, "min_charge_yuan")
    if floor < 0:
        raise CostLedgerError("COST_LEDGER_AMOUNT", "min_charge_yuan must be non-negative")
    if floor > amount:
        amount = Decimal(str(floor))
    return _round_yuan_up(amount)


def _acceptance_contract():
    """The frozen provider contract when one is configured, else None."""
    try:
        return contract_from_env()
    except ProviderContractError as exc:
        raise CostLedgerError(exc.code, exc.message) from exc


def verified_model_context(provider_model: Optional[str], *, contract=None) -> dict[str, Any]:
    """Return a JSON-safe, versioned context profile for one exact snapshot."""
    if contract is None:
        contract = _acceptance_contract()
    if contract is not None:
        if provider_model != contract.api_model_id:
            raise CostLedgerError(
                "COST_LEDGER_MODEL_MISMATCH",
                "provider model does not exactly match the frozen contract model",
            )
        return contract.model_context()
    profile = _VERIFIED_ACCEPTANCE_MODEL_CONTEXTS.get(provider_model)
    if profile is None:
        raise CostLedgerError(
            "COST_LEDGER_MODEL_UNSUPPORTED",
            "acceptance requires an exact model snapshot with a verified context limit",
        )
    context = dict(profile)
    context["source_urls"] = list(profile["source_urls"])
    context["snapshot_id"] = provider_model
    return context


def frozen_dispatch_rates(
    provider_model: Optional[str] = None,
    *,
    provider_type: Optional[str] = None,
    provider_base_url: Optional[str] = None,
    contract=None,
) -> tuple[int, float, float]:
    """Read the input-admission cap and frozen CNY rates; validate acceptance identity.

    Acceptance mode is explicit via ``COST_LEDGER_ACCEPTANCE_MODE=1``. It
    requires one exact, documented OpenAI snapshot, the official Chat Completions
    endpoint, a ledger, a 100-CNY authorization, and explicit rates. Actual paid
    attempt evidence still belongs to the acceptance runner.
    """
    try:
        cap = int(os.getenv("COST_LEDGER_INPUT_TOKEN_CAP", "16000"))
        rate_in = float(os.getenv("COST_LEDGER_RATE_IN_YUAN_PER_1K", ""))
        rate_out = float(os.getenv("COST_LEDGER_RATE_OUT_YUAN_PER_1K", ""))
    except (TypeError, ValueError) as exc:
        raise CostLedgerError("COST_LEDGER_RATE", "input cap and both frozen rates must be configured") from exc
    if cap <= 0:
        raise CostLedgerError("COST_LEDGER_INPUT_CAP", "COST_LEDGER_INPUT_TOKEN_CAP must be positive")
    if not math.isfinite(rate_in) or not math.isfinite(rate_out) or rate_in < 0 or rate_out < 0:
        raise CostLedgerError("COST_LEDGER_RATE", "frozen CNY rates must be finite and non-negative")
    if rate_in == 0 and rate_out == 0:
        raise CostLedgerError("COST_LEDGER_RATE", "at least one frozen CNY rate must be positive")

    contract = contract if contract is not None else _acceptance_contract()
    if contract is not None:
        # A configured contract governs identity and billing in every mode: an
        # incomplete one must never authorize a dispatch just because the
        # acceptance flag is off.
        gaps = contract.dispatch_gaps()
        if gaps:
            raise CostLedgerError(
                "COST_LEDGER_PROVIDER_CONTRACT_INCOMPLETE",
                "the frozen provider contract does not document: " + ", ".join(gaps),
            )
        if provider_model != contract.api_model_id:
            raise CostLedgerError(
                "COST_LEDGER_MODEL_MISMATCH",
                "provider model does not exactly match the frozen contract model",
            )
        if provider_type != "OpenAIProvider":
            raise CostLedgerError(
                "COST_LEDGER_PROVIDER_UNSUPPORTED",
                "the frozen contract requires an OpenAI-compatible chat completions provider",
            )
        if not provider_base_url or provider_base_url.rstrip("/") != contract.sdk_base_url:
            raise CostLedgerError(
                "COST_LEDGER_PROVIDER_UNSUPPORTED",
                "provider base URL must equal the frozen contract's SDK base URL",
            )
        if cap > contract.context_window_tokens:
            raise CostLedgerError(
                "COST_LEDGER_INPUT_CAP",
                "input-admission cap exceeds the contract context window",
            )
        contract_in, contract_out = contract.rates_per_1k()
        if abs(rate_in - contract_in) > 1e-12 or abs(rate_out - contract_out) > 1e-12:
            raise CostLedgerError(
                "COST_LEDGER_RATE",
                "configured rates differ from the frozen contract rates",
            )

    if acceptance_mode_enabled():
        if cap > _ACCEPTANCE_INPUT_ADMISSION_ESTIMATE_CAP:
            raise CostLedgerError(
                "COST_LEDGER_INPUT_CAP",
                "acceptance input-admission estimate cap cannot exceed "
                f"{_ACCEPTANCE_INPUT_ADMISSION_ESTIMATE_CAP}",
            )
        expected_model = os.getenv("COST_LEDGER_MODEL", "").strip()
        if not expected_model:
            raise CostLedgerError("COST_LEDGER_MODEL", "COST_LEDGER_MODEL is required in acceptance mode")
        if not provider_model or provider_model != expected_model:
            raise CostLedgerError(
                "COST_LEDGER_MODEL_MISMATCH",
                "provider model does not exactly match COST_LEDGER_MODEL",
            )
        if contract is None:
            contract = _acceptance_contract()
        if contract is None:
            if provider_type != "OpenAIProvider" or provider_base_url:
                raise CostLedgerError(
                    "COST_LEDGER_PROVIDER_UNSUPPORTED",
                    "acceptance supports only the official OpenAI Chat Completions endpoint",
                )
        verified_model_context(provider_model, contract=contract)
    return cap, rate_in, rate_out


_LEDGER_SINGLETON: Optional[CostLedger] = None
_LEDGER_SINGLETON_CONFIG: Optional[tuple[str, float]] = None


def ledger_from_env() -> Optional[CostLedger]:
    """Build the process-wide ledger or fail closed in paid acceptance mode."""
    global _LEDGER_SINGLETON, _LEDGER_SINGLETON_CONFIG
    acceptance = acceptance_mode_enabled()
    path = os.getenv("COST_LEDGER_PATH", "").strip()
    if not path:
        if acceptance:
            raise CostLedgerError("COST_LEDGER_PATH", "acceptance mode requires COST_LEDGER_PATH")
        if _LEDGER_SINGLETON is not None:
            raise CostLedgerError("COST_LEDGER_CONFIG_CONFLICT", "ledger path was removed after initialization")
        return None
    if not os.path.isabs(path):
        raise CostLedgerError("COST_LEDGER_PATH", "COST_LEDGER_PATH must be absolute and stable across processes")

    budget_raw = os.getenv("COST_LEDGER_BUDGET_YUAN", "").strip()
    if not budget_raw:
        raise CostLedgerError("COST_LEDGER_BUDGET", "COST_LEDGER_BUDGET_YUAN is required with COST_LEDGER_PATH")
    try:
        budget = float(budget_raw)
    except ValueError as exc:
        raise CostLedgerError("COST_LEDGER_BUDGET", "COST_LEDGER_BUDGET_YUAN must be finite") from exc
    if not math.isfinite(budget) or budget <= 0:
        raise CostLedgerError("COST_LEDGER_BUDGET", "COST_LEDGER_BUDGET_YUAN must be finite and positive")
    if acceptance and budget != _ACCEPTANCE_BUDGET_YUAN:
        raise CostLedgerError("COST_LEDGER_BUDGET", "MVP acceptance authorization must be exactly 100 CNY")

    normalized_path = os.path.abspath(path)
    config = (normalized_path, budget)
    if _LEDGER_SINGLETON is not None:
        if _LEDGER_SINGLETON_CONFIG != config:
            raise CostLedgerError(
                "COST_LEDGER_CONFIG_CONFLICT",
                "ledger path/budget changed in this process; refusing a new authorization",
            )
        return _LEDGER_SINGLETON

    _LEDGER_SINGLETON = CostLedger(normalized_path, budget)
    _LEDGER_SINGLETON_CONFIG = config
    return _LEDGER_SINGLETON


def reset_ledger_singleton_for_tests() -> None:
    global _LEDGER_SINGLETON, _LEDGER_SINGLETON_CONFIG
    _LEDGER_SINGLETON = None
    _LEDGER_SINGLETON_CONFIG = None


__all__ = [
    "CostLedger",
    "CostLedgerError",
    "LedgerState",
    "acceptance_mode_enabled",
    "actual_cost_yuan",
    "chat_input_admission_estimate",
    "conservative_chat_input_token_upper",
    "frozen_dispatch_rates",
    "ledger_from_env",
    "reserve_for_dispatch",
    "reset_ledger_singleton_for_tests",
    "verified_model_context",
]
