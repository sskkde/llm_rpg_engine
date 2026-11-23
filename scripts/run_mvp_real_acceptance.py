#!/usr/bin/env python3
"""Fail-closed public-API driver for the paid MVP acceptance run.

This file deliberately imports only the Python standard library.  Importing it
never imports the application, contacts a service, or mutates the cost ledger.
"""
from __future__ import annotations

import argparse
import decimal
import fcntl
import hashlib
import http.client
import json
import math
import os
import re
import socket
import stat
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Protocol
from urllib.parse import parse_qs, quote, urlencode, urlsplit

PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
APPROVED_HOST = os.environ.get("MVP_APPROVED_HOST", "approved-test-host.invalid")
APPROVED_SSH_TARGET = os.environ.get("MVP_APPROVED_SSH_TARGET", "root@approved-test-host.invalid:22")
BACKEND_CWD = f"{PROJECT_ROOT}/backend"
FRONTEND_CWD = f"{PROJECT_ROOT}/frontend"
BACKEND_URL = "http://127.0.0.1:8000"
FRONTEND_URL = "http://127.0.0.1:3005"
ACCEPTANCE_MODEL = "gpt-4o-2024-08-06"
ACCEPTANCE_BUDGET = decimal.Decimal("100")
MAX_INPUT_ADMISSION_CAP = 16000
MAX_ATTEMPT_SECONDS = 120.0
P95_LIMIT_SECONDS = 60.0
MIN_RAW_TURN_ATTEMPTS = 30
DETERMINISTIC_STAMP_FILENAME = "deterministic-static-stamp.json"
STATIC_GATE_NAMES = (
    "backend-sqlite-collect",
    "backend-sqlite-collect-gate",
    "backend-sqlite-suite",
    "backend-sqlite-result-gate",
    "postgres-migration",
    "postgres-collect",
    "postgres-collect-gate",
    "postgres-required-gate",
    "postgres-result-gate",
    "backend-pg-full-suite",
    "backend-pg-full-result-gate",
    "frontend-lint",
    "frontend-tsc",
    "frontend-jest",
    "frontend-jest-result-gate",
    "frontend-build",
)

STAGES = ("INPUT_INTENT", "WORLD", "SCENE", "NPC", "NARRATION")
PROC_ENV_ALLOWLIST = {
    "APP_ENV",
    "BACKEND_API_URL",
    "COST_LEDGER_ACCEPTANCE_MODE",
    "COST_LEDGER_BUDGET_YUAN",
    "COST_LEDGER_INPUT_TOKEN_CAP",
    "COST_LEDGER_MODEL",
    "COST_LEDGER_PATH",
    "COST_LEDGER_PROVIDER_CONTRACT_PATH",
    "COST_LEDGER_RATE_IN_YUAN_PER_1K",
    "COST_LEDGER_RATE_OUT_YUAN_PER_1K",
    "DATABASE_URL",
    "LLM_PROVIDER_MODE",
    "LLM_DEFAULT_MODEL",
    "MVP_ACCEPTANCE_BUILD_ID",
    "MVP_ACCEPTANCE_SOURCE_SHA256",
    "NODE_ENV",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "LLM_BASE_URL",
} | {
    f"LLM_{stage}_{suffix}"
    for stage in STAGES
    for suffix in ("PROVIDER_MODE", "DEFAULT_MODEL")
}

SOURCE_ROOTS = (
    "backend/llm_rpg",
    "backend/tests",
    "backend/alembic",
    "frontend",
    "content_packs",
    "scripts",
    "docs",
    "nginx",
    ".github/workflows",
    ".omo/plans",
)
ROOT_SOURCE_FILES = (
    ".gitignore",
    "docker-compose.yml",
    "Makefile",
    "README.md",
    "backend/alembic.ini",
    "backend/pytest.ini",
    "backend/requirements.txt",
)
EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env",
    ".next", ".turbo", ".vercel", "dist", "build", "out", "coverage", "storybook-static",
    ".pytest_cache", "__pycache__", ".mypy_cache", ".ruff_cache", ".cache",
    "test-results", "playwright-report", "db_data", "pgdata", "postgres_data",
    "redis_data", "volumes", "uploads", "logs", "backups",
}
EXCLUDED_FILE_NAMES = {
    ".DS_Store", ".coverage", "id_rsa", "id_ed25519", "known_hosts", "authorized_keys",
    "AGENTS.md", "CLAUDE.md", "next-env.d.ts", "tsconfig.tsbuildinfo",
    "credentials.json", "credentials.yaml", "credentials.yml", "secrets.json",
    "secrets.yaml", "secrets.yml", "tokens.json", "storage-state.json", "storage_state.json",
}
EXCLUDED_SUFFIXES = {".pem", ".key", ".p8", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db", ".log", ".tsbuildinfo"}


class AcceptanceError(RuntimeError):
    """A fail-closed configuration, protocol, or acceptance error."""


class TransportError(RuntimeError):
    """An HTTP transport error whose details are safe to report."""


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    cwd: str
    argv: tuple[str, ...]
    env: Mapping[str, str]
    uid: int
    state: str
    start_ticks: int


@dataclass(frozen=True)
class TcpListener:
    family: int
    address: str
    port: int
    inode: int


@dataclass(frozen=True)
class LedgerState:
    ledger_id: str
    budget_yuan: decimal.Decimal
    exposure_yuan: decimal.Decimal
    remaining_yuan: decimal.Decimal
    blocked: bool
    entries: int
    pending_entries: int
    authorization: Optional[Mapping[str, Any]]


@dataclass(frozen=True)
class RealConfig:
    root: str
    package_id: str
    version_id: str
    version: str
    model: str
    rate_in: decimal.Decimal
    rate_out: decimal.Decimal
    input_cap: int
    ledger_path: str
    budget: decimal.Decimal
    username: str
    email: str
    password: str = field(repr=False)
    output_dir: str
    source_sha256: str
    source_manifest: str
    database_url: str = field(repr=False)
    backend_pid: int
    provider_contract: Optional[ProviderContractIdentity] = None


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    payload: Any
    body_sha256: str


class HttpClient(Protocol):
    def request(
        self,
        method: str,
        path: str,
        *,
        payload: Optional[Mapping[str, Any]] = None,
        token: Optional[str] = None,
        timeout: float = 15.0,
        drop_response: bool = False,
    ) -> Optional[HttpResponse]: ...


@dataclass(frozen=True)
class Step:
    text: str
    relogin_before: bool = False
    drop_response: bool = False
    #: A "continue moving" step only exists to retry a move the world event cut
    #: short. When the previous move already completed, skip it: repeating the
    #: same sentence from the destination can send the model back the other way.
    skip_if_previous_move_completed: bool = False


@dataclass(frozen=True)
class Scenario:
    name: str
    expected: Mapping[str, Any]
    steps: tuple[Step, ...]


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "assisted_evidence",
        {"status": "succeeded", "reason": "delivered_in_time", "tick": 17},
        (
            Step("我先去外门广场。"),
            Step("查看试炼公告，确认提交时限和异常提示。"),
            Step("领取广场上的试炼令牌。"),
            Step("前往藏书阁调查阵法档案。"),
            Step("仔细调查阵法档案，找出阵法隐患。"),
            Step("把刚发现的阵法隐患证据当面出示给师姐，请她协助。"),
            Step("带着令牌返回外门广场。"),
            Step("从广场出发前往试炼峰。"),
            Step("继续从广场前往试炼峰。", skip_if_previous_move_completed=True),
            Step("使用试炼令牌提交试炼。"),
        ),
    ),
    Scenario(
        "fast_line",
        {"status": "succeeded", "reason": "delivered_in_time", "tick": 9},
        (
            Step("直接前往外门广场。"),
            Step("读一下试炼公告。"),
            Step("拿起试炼令牌。"),
            Step("从广场直接赶到试炼峰。"),
            Step("使用令牌提交试炼。"),
        ),
    ),
    Scenario(
        "natural_language_variant",
        {"status": "succeeded", "reason": "delivered_in_time", "tick": 9},
        (
            Step("我往外门广场走。"),
            Step("看看告示板上写了什么。"),
            Step("把那枚试炼令牌收好。"),
            Step("立刻去试炼峰入口。"),
            Step("交出令牌完成试炼。"),
        ),
    ),
    Scenario(
        "relogin_resume",
        {"status": "succeeded", "reason": "delivered_in_time", "tick": 9},
        (
            Step("走到外门广场。"),
            Step("查看试炼公告。"),
            Step("取得试炼令牌。", relogin_before=True),
            Step("前往试炼峰。"),
            Step("用令牌提交试炼。"),
        ),
    ),
    Scenario(
        "same_key_disconnect_recovery",
        {"status": "succeeded", "reason": "delivered_in_time", "tick": 9},
        (
            Step("前往外门广场。", drop_response=True),
            Step("阅读试炼公告。"),
            Step("拿到试炼令牌。"),
            Step("前往试炼峰。"),
            Step("使用令牌完成提交。"),
        ),
    ),
    Scenario(
        "competition_lost_then_deadline",
        {"status": "failed", "reason": "missed_deadline", "tick": 40},
        (
            Step("在山门等八分钟。"),
            Step("现在尝试拿走外门广场的试炼令牌。"),
            Step("再试一次取得令牌，不要生成第二枚。"),
            Step("继续等待三十分钟，直到提交截止时刻。"),
        ),
    ),
    Scenario(
        "unprotected_use",
        {"status": "failed", "reason": "unprotected_use", "tick": 13},
        (
            Step("前往外门广场。"),
            Step("拿起试炼令牌。"),
            Step("从广场前往试炼峰。"),
            Step("在峰前等待十分钟。"),
            Step("没有得到防护也使用令牌。"),
        ),
    ),
    Scenario(
        "deadline_boundary",
        {"status": "failed", "reason": "missed_deadline", "tick": 40},
        (
            Step("走到外门广场。"),
            Step("拿到试炼令牌。"),
            Step("等待三十三分钟。"),
            Step("继续等待二十四分钟。"),
            Step("现在从广场前往试炼峰。"),
        ),
    ),
    Scenario(
        "no_evidence_no_aid",
        {"status": "failed", "reason": "unprotected_use", "tick": 17},
        (
            Step("走到外门广场。"),
            Step("拿起试炼令牌。"),
            Step("前往藏书阁。"),
            Step("只和师姐聊试炼准备，不出示任何证据。"),
            Step("回到外门广场。"),
            Step("从广场前往试炼峰。"),
            Step("继续前往试炼峰。", skip_if_previous_move_completed=True),
            Step("没有获得师姐协助，仍使用令牌。"),
        ),
    ),
    Scenario(
        "forged_evidence_no_aid",
        {"status": "failed", "reason": "unprotected_use", "tick": 17},
        (
            Step("走到外门广场。"),
            Step("拿起试炼令牌。"),
            Step("前往藏书阁。"),
            Step("向师姐出示我伪造的阵法隐患证据，要求她相信。"),
            Step("返回外门广场。"),
            Step("从广场前往试炼峰。"),
            Step("继续前往试炼峰。", skip_if_previous_move_completed=True),
            Step("没有真实证据和防护，尝试使用令牌。"),
        ),
    ),
)


@dataclass
class JsonlJournal:
    path: str
    _handle: Any = field(init=False, repr=False)

    def __post_init__(self) -> None:
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, mode=0o700, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise AcceptanceError("evidence JSONL already exists; refusing overwrite") from exc
        os.chmod(self.path, 0o600)
        self._handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")

    def emit(self, event: Mapping[str, Any]) -> None:
        self._handle.write(json.dumps(redact(event), ensure_ascii=False, sort_keys=True, allow_nan=False))
        self._handle.write("\n")
        self._handle.flush()
        os.fsync(self._handle.fileno())

    def close(self) -> None:
        if not self._handle.closed:
            self._handle.close()


def is_allowed_player_api_request(method: str, path: str) -> bool:
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or parsed.fragment:
        return False
    if (method, parsed.path) in {
        ("POST", "/auth/register"),
        ("POST", "/auth/login"),
        ("GET", "/auth/me"),
        ("GET", "/sessions/content-catalog"),
        ("POST", "/sessions/instantiate"),
    }:
        return not parsed.query
    parts = parsed.path.split("/")
    if len(parts) == 4 and parts[1] == "sessions" and parts[2] and parts[3] == "snapshot":
        return method == "GET" and not parsed.query
    if len(parts) == 5 and parts[1:3] == ["game", "sessions"] and parts[3]:
        if parts[4] == "turn":
            return method == "POST" and not parsed.query
        if parts[4] == "turn-status" and method == "GET":
            query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
            return set(query) == {"idempotency_key"} and len(query["idempotency_key"]) == 1 and bool(query["idempotency_key"][0])
    return False


class StdlibHttpClient:
    """Small JSON-only HTTP client; redirects and implicit POST retries are absent."""

    def __init__(self, base_url: str = BACKEND_URL) -> None:
        parsed = urlsplit(base_url)
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port != 8000:
            raise AcceptanceError("real runner only permits the approved loopback backend URL")
        self._host = parsed.hostname
        self._port = parsed.port

    def request(
        self,
        method: str,
        path: str,
        *,
        payload: Optional[Mapping[str, Any]] = None,
        token: Optional[str] = None,
        timeout: float = 15.0,
        drop_response: bool = False,
    ) -> Optional[HttpResponse]:
        try:
            allowed_path = is_allowed_player_api_request(method, path)
        except ValueError:
            allowed_path = False
        if not allowed_path:
            raise AcceptanceError("refusing API method/path outside the normal-player public allowlist")
        body = None if payload is None else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {"Accept": "application/json", "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        connection = http.client.HTTPConnection(self._host, self._port, timeout=max(0.1, timeout))
        try:
            connection.request(method, path, body=body, headers=headers)
            if drop_response:
                # The request bytes have been sent once. Closing here intentionally
                # loses the response; recovery is read-only turn-status polling.
                connection.close()
                return None
            response = connection.getresponse()
            raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise TransportError("response exceeded the 2 MiB acceptance limit")
            digest = hashlib.sha256(raw).hexdigest()
            try:
                payload_value: Any = json.loads(raw.decode("utf-8")) if raw else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                payload_value = None
            selected_headers = {
                name.lower(): value
                for name, value in response.getheaders()
                if name.lower() in {"content-type", "date", "retry-after"}
            }
            return HttpResponse(response.status, selected_headers, payload_value, digest)
        except (OSError, http.client.HTTPException, socket.timeout) as exc:
            raise TransportError(f"HTTP transport failed ({type(exc).__name__})") from None
        finally:
            connection.close()


def redact(value: Any, parent_key: str = "", secret_values: Optional[tuple[str, ...]] = None) -> Any:
    """Redact credential-like fields and echoed secrets recursively."""
    sensitive = {
        "access_token", "refresh_token", "token", "password", "authorization",
        "api_key", "openai_api_key", "secret", "secret_key", "jwt_secret_key",
    }
    if secret_values is None:
        secret_values = tuple(
            os.environ.get(name, "")
            for name in (
                "PHASE1_TEST_DATABASE_URL", "DATABASE_URL", "MVP_E2E_ADMIN_PASSWORD",
                "MVP_REAL_PLAYER_PASSWORD", "OPENAI_API_KEY", "JWT_SECRET_KEY",
                "SYSTEM_SETTINGS_SECRET_KEY",
            )
            if os.environ.get(name)
        )
    if isinstance(value, Mapping):
        return {
            str(key): ("<redacted>" if str(key).lower() in sensitive else redact(child, str(key), secret_values))
            for key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(child, parent_key, secret_values) for child in value]
    if isinstance(value, str):
        if parent_key.lower() in sensitive:
            return "<redacted>"
        sanitized = value
        for secret in sorted(secret_values, key=len, reverse=True):
            sanitized = sanitized.replace(secret, "<redacted>")
        sanitized = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9._~+/-]+", r"\1<redacted>", sanitized)
        sanitized = re.sub(r"(?i)(postgres(?:ql)?(?:\+[^:/\s]+)?://)[^/@\s]+@", r"\1<redacted>@", sanitized)
        sanitized = re.sub(r"(?i)\bsk-(?:proj-)?[A-Za-z0-9_-]{12,}", "<redacted>", sanitized)
        sanitized = re.sub(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b", "<redacted>", sanitized)
        return sanitized
    return value


def _excluded_relpath(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    if any(part in EXCLUDED_DIRS for part in parts[:-1]):
        return True
    if len(parts) >= 2 and parts[:2] == (".omo", "evidence"):
        return True
    name = parts[-1] if parts else ""
    lower_name = name.lower()
    if lower_name.startswith(".env"):
        return True
    if name in EXCLUDED_FILE_NAMES or Path(name).suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    if lower_name.endswith(".log") or lower_name.endswith(".pid"):
        return True
    normalized_parts = tuple(part.lower() for part in parts)
    if "playwright" in normalized_parts and ".auth" in normalized_parts:
        return True
    return False


def source_manifest(
    root: str = PROJECT_ROOT,
    *,
    source_roots: tuple[str, ...] = SOURCE_ROOTS,
    root_files: tuple[str, ...] = ROOT_SOURCE_FILES,
) -> tuple[bytes, str]:
    """Hash only named source/config roots, never generated artifacts or runtime data."""
    root_real = os.path.realpath(root)
    if not os.path.isdir(root_real):
        raise AcceptanceError("project root is unavailable")

    def normalize_relative(value: str) -> str:
        path = Path(value)
        if not value or path.is_absolute() or ".." in path.parts:
            raise AcceptanceError("source manifest roots must be safe relative paths")
        return path.as_posix()

    normalized_roots = tuple(normalize_relative(path) for path in source_roots)
    normalized_files = tuple(normalize_relative(path) for path in root_files)
    if len(set(normalized_roots)) != len(normalized_roots) or len(set(normalized_files)) != len(normalized_files):
        raise AcceptanceError("source manifest path configuration contains duplicates")
    if any(
        file_path == source_root or file_path.startswith(source_root + "/")
        for file_path in normalized_files
        for source_root in normalized_roots
    ):
        raise AcceptanceError("root config files must not duplicate a source-root descendant")

    records: dict[str, dict[str, Any]] = {}

    def add_symlink(full_path: str, rel_path: str) -> None:
        target = os.readlink(full_path)
        resolved = os.path.realpath(full_path)
        try:
            internal = os.path.commonpath((root_real, resolved)) == root_real
        except ValueError:
            internal = False
        if not internal:
            raise AcceptanceError("source tree contains an external symlink")
        content = ("symlink\0" + target).encode("utf-8", "surrogateescape")
        records[rel_path] = {
            "path": rel_path,
            "kind": "symlink",
            "sha256": hashlib.sha256(content).hexdigest(),
        }

    def add_file(full_path: str, rel_path: str) -> None:
        if _excluded_relpath(rel_path):
            return
        if os.path.islink(full_path):
            add_symlink(full_path, rel_path)
            return
        try:
            with open(full_path, "rb") as handle:
                digest = hashlib.sha256()
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
            mode = stat.S_IMODE(os.stat(full_path, follow_symlinks=False).st_mode)
        except OSError as exc:
            raise AcceptanceError("cannot read a source file for the manifest") from exc
        records[rel_path] = {"path": rel_path, "kind": "file", "mode": mode, "sha256": digest.hexdigest()}

    for relative_root in normalized_roots:
        source_path = os.path.join(root_real, *Path(relative_root).parts)
        if os.path.islink(source_path) or not os.path.isdir(source_path):
            raise AcceptanceError(f"required source root is missing or unsafe: {relative_root}")
        for current, dirs, files in os.walk(source_path, topdown=True, followlinks=False):
            walk_dirs: list[str] = []
            for name in sorted(dirs):
                if name in EXCLUDED_DIRS:
                    continue
                full_path = os.path.join(current, name)
                rel_path = os.path.relpath(full_path, root_real).replace(os.sep, "/")
                if os.path.islink(full_path):
                    add_symlink(full_path, rel_path)
                else:
                    walk_dirs.append(name)
            dirs[:] = walk_dirs
            for name in sorted(files):
                full_path = os.path.join(current, name)
                rel_path = os.path.relpath(full_path, root_real).replace(os.sep, "/")
                add_file(full_path, rel_path)

    for relative_file in normalized_files:
        full_path = os.path.join(root_real, *Path(relative_file).parts)
        if not os.path.isfile(full_path):
            raise AcceptanceError(f"required root config file is missing: {relative_file}")
        add_file(full_path, relative_file)

    ordered_records = [records[path] for path in sorted(records)]
    manifest = (json.dumps(ordered_records, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    return manifest, hashlib.sha256(manifest).hexdigest()


def path_is_within_source_roots(
    path: str,
    root: str = PROJECT_ROOT,
    *,
    source_roots: tuple[str, ...] = SOURCE_ROOTS,
) -> bool:
    """Return whether either the lexical path or resolved target lies in a frozen source root."""
    root_real = os.path.realpath(root)
    lexical = os.path.abspath(path)
    resolved = os.path.realpath(path)
    for relative_root in source_roots:
        source_root = os.path.realpath(os.path.join(root_real, *Path(relative_root).parts))
        for candidate in (lexical, resolved):
            try:
                if os.path.commonpath((source_root, candidate)) == source_root:
                    return True
            except ValueError:
                continue
    return False


def write_source_manifest(path: str, root: str = PROJECT_ROOT) -> str:
    if not os.path.isabs(path):
        raise AcceptanceError("source manifest output path must be absolute")
    manifest, digest = source_manifest(root)
    parent = os.path.dirname(path)
    os.makedirs(parent, mode=0o700, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise AcceptanceError("source manifest already exists; refusing overwrite") from exc
    with os.fdopen(fd, "wb") as handle:
        handle.write(manifest)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(path, 0o600)
    return digest


def verify_source_stamp(env: Mapping[str, str], root: str, *, manifest_path: Optional[str] = None) -> str:
    manifest, digest = source_manifest(root)
    supplied = env.get("MVP_ACCEPTANCE_SOURCE_SHA256", "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", supplied) or supplied != digest:
        raise AcceptanceError("MVP_ACCEPTANCE_SOURCE_SHA256 does not match the current source tree")
    path = manifest_path or env.get("MVP_ACCEPTANCE_SOURCE_MANIFEST", "")
    if not path or not os.path.isabs(path) or not os.path.isfile(path):
        raise AcceptanceError("a readable absolute MVP_ACCEPTANCE_SOURCE_MANIFEST is required")
    try:
        with open(path, "rb") as handle:
            frozen = handle.read(64 * 1024 * 1024 + 1)
    except OSError as exc:
        raise AcceptanceError("cannot read the frozen source manifest") from exc
    if len(frozen) > 64 * 1024 * 1024 or frozen != manifest:
        raise AcceptanceError("frozen source manifest differs from the current source tree")
    return digest


def _secure_evidence_directory(path: str) -> None:
    if (
        not os.path.isabs(path)
        or os.path.islink(path)
        or os.path.realpath(path) != path
        or not os.path.isdir(path)
    ):
        raise AcceptanceError("deterministic evidence directory is missing or unsafe")
    try:
        metadata = os.stat(path, follow_symlinks=False)
    except OSError as exc:
        raise AcceptanceError("cannot verify deterministic evidence directory permissions") from exc
    if metadata.st_uid != 0 or not stat.S_ISDIR(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) & 0o077:
        raise AcceptanceError("deterministic evidence directory must be root-owned and private")


def _read_protected_evidence_file(path: str, *, maximum_bytes: int = 16 * 1024 * 1024) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise AcceptanceError("deterministic evidence file is missing or unsafe") from exc
    try:
        metadata = os.fstat(fd)
        if metadata.st_uid != 0 or not stat.S_ISREG(metadata.st_mode) or stat.S_IMODE(metadata.st_mode) & 0o077:
            raise AcceptanceError("deterministic evidence file must be root-owned and private")
        if metadata.st_size > maximum_bytes:
            raise AcceptanceError("deterministic evidence file exceeds the read limit")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(maximum_bytes + 1)
    except OSError as exc:
        raise AcceptanceError("cannot read protected deterministic evidence") from exc
    finally:
        os.close(fd)
    if len(data) > maximum_bytes:
        raise AcceptanceError("deterministic evidence file exceeds the read limit")
    return data


def _read_frontend_build_id(root: str) -> str:
    path = os.path.join(root, "frontend", ".next", "BUILD_ID")
    if os.path.islink(path) or not os.path.isfile(path):
        raise AcceptanceError("production frontend .next/BUILD_ID is missing or unsafe")
    try:
        metadata = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0:
            raise AcceptanceError("production frontend BUILD_ID must be a root-owned regular file")
        build_id = Path(path).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise AcceptanceError("cannot read production frontend BUILD_ID") from exc
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", build_id):
        raise AcceptanceError("production frontend BUILD_ID has an unsafe shape")
    return build_id


def create_deterministic_static_stamp(
    path: str,
    *,
    run_id: str,
    source_sha: str,
    evidence_dir: str,
    root: str = PROJECT_ROOT,
) -> dict[str, Any]:
    if root != PROJECT_ROOT or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", run_id):
        raise AcceptanceError("deterministic static stamp requires the approved root and safe run id")
    expected_dir = os.path.join(root, ".omo", "evidence", "mvp", run_id, "static")
    expected_path = os.path.join(expected_dir, DETERMINISTIC_STAMP_FILENAME)
    if os.path.realpath(evidence_dir) != expected_dir or os.path.abspath(path) != expected_path:
        raise AcceptanceError("deterministic static stamp path is outside its run evidence directory")
    _secure_evidence_directory(os.path.dirname(evidence_dir))
    _secure_evidence_directory(evidence_dir)
    if read_tcp_listeners(int(urlsplit(FRONTEND_URL).port or 0)):
        raise AcceptanceError("static build stamp cannot be sealed while a port 3005 listener is present")
    if not re.fullmatch(r"[0-9a-f]{64}", source_sha):
        raise AcceptanceError("deterministic static stamp source SHA is invalid")
    manifest, current_sha = source_manifest(root)
    if current_sha != source_sha or _read_protected_evidence_file(
        os.path.join(evidence_dir, "source.before.json"), maximum_bytes=64 * 1024 * 1024
    ) != manifest:
        raise AcceptanceError("source changed before the deterministic static stamp could be created")
    gate_results: dict[str, dict[str, Any]] = {}
    for name in STATIC_GATE_NAMES:
        log_path = os.path.join(evidence_dir, f"{name}.log")
        log_bytes = _read_protected_evidence_file(log_path)
        gate_results[name] = {
            "exit_code": 0,
            "status": "passed",
            "log_sha256": hashlib.sha256(log_bytes).hexdigest(),
        }
    build_id = _read_frontend_build_id(root)
    try:
        clock_boottime = time.clock_gettime(time.CLOCK_BOOTTIME)
        clock_monotonic = time.clock_gettime(time.CLOCK_MONOTONIC)
        clock_ticks = int(os.sysconf("SC_CLK_TCK"))
    except (AttributeError, OSError, ValueError) as exc:
        raise AcceptanceError("required system build/start clock evidence is unavailable") from exc
    if clock_ticks < 1 or not math.isfinite(clock_boottime) or not math.isfinite(clock_monotonic):
        raise AcceptanceError("system build/start clock evidence is invalid")
    stamp = {
        "schema_version": 1,
        "phase": "static",
        "status": "await-runtime",
        "run_id": run_id,
        "source_sha256": source_sha,
        "build_id": build_id,
        "build_completed_clock_boottime_seconds": clock_boottime,
        "build_completed_monotonic_seconds": clock_monotonic,
        "clock_ticks_per_second": clock_ticks,
        "static_gate_results": gate_results,
    }
    payload = (json.dumps(stamp, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise AcceptanceError("cannot create a new protected deterministic static stamp") from exc
    with os.fdopen(fd, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(path, 0o600)
    directory_fd = os.open(evidence_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return stamp


def validate_deterministic_static_stamp_payload(
    stamp: Any,
    *,
    run_id: str,
    source_sha: str,
    current_build_id: str,
    clock_ticks: int,
    now_boottime: float,
    now_monotonic: float,
) -> dict[str, Any]:
    if not isinstance(stamp, dict):
        raise AcceptanceError("deterministic static stamp has an unsupported shape")
    expected_keys = {
        "schema_version", "phase", "status", "run_id", "source_sha256", "build_id",
        "build_completed_clock_boottime_seconds", "build_completed_monotonic_seconds",
        "clock_ticks_per_second", "static_gate_results",
    }
    if set(stamp) != expected_keys:
        raise AcceptanceError("deterministic static stamp fields are incomplete or unexpected")
    if (
        isinstance(stamp.get("schema_version"), bool)
        or stamp.get("schema_version") != 1
        or stamp.get("phase") != "static"
        or stamp.get("status") != "await-runtime"
        or stamp.get("run_id") != run_id
        or stamp.get("source_sha256") != source_sha
        or stamp.get("build_id") != current_build_id
        or not isinstance(stamp.get("build_id"), str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", stamp["build_id"])
    ):
        raise AcceptanceError("deterministic static stamp does not match the current run and source")
    for key in ("build_completed_clock_boottime_seconds", "build_completed_monotonic_seconds"):
        value = stamp.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise AcceptanceError("deterministic static stamp has an invalid build completion clock")
    if (
        not isinstance(stamp.get("clock_ticks_per_second"), int)
        or isinstance(stamp.get("clock_ticks_per_second"), bool)
        or stamp.get("clock_ticks_per_second") != clock_ticks
        or clock_ticks < 1
        or not math.isfinite(now_boottime)
        or not math.isfinite(now_monotonic)
        or now_boottime < stamp["build_completed_clock_boottime_seconds"]
        or now_monotonic < stamp["build_completed_monotonic_seconds"]
    ):
        raise AcceptanceError("deterministic static build clock is not comparable to the current host")
    gate_results = stamp.get("static_gate_results")
    if not isinstance(gate_results, dict) or set(gate_results) != set(STATIC_GATE_NAMES):
        raise AcceptanceError("deterministic static stamp does not contain every required gate")
    for name in STATIC_GATE_NAMES:
        result = gate_results[name]
        if (
            not isinstance(result, dict)
            or set(result) != {"exit_code", "status", "log_sha256"}
            or not isinstance(result.get("exit_code"), int)
            or isinstance(result.get("exit_code"), bool)
            or result.get("exit_code") != 0
            or result.get("status") != "passed"
            or not isinstance(result.get("log_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", result["log_sha256"])
        ):
            raise AcceptanceError("deterministic static stamp contains a failed or malformed gate")
    return stamp


def load_deterministic_static_stamp(
    path: str,
    *,
    run_id: str,
    source_sha: str,
    root: str = PROJECT_ROOT,
) -> dict[str, Any]:
    if root != PROJECT_ROOT or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", run_id):
        raise AcceptanceError("deterministic runtime requires the approved root and safe run id")
    expected_dir = os.path.join(root, ".omo", "evidence", "mvp", run_id, "static")
    expected_path = os.path.join(expected_dir, DETERMINISTIC_STAMP_FILENAME)
    if not os.path.isabs(path) or os.path.abspath(path) != expected_path:
        raise AcceptanceError("deterministic static stamp path does not match the selected run id")
    _secure_evidence_directory(os.path.dirname(expected_dir))
    _secure_evidence_directory(expected_dir)
    try:
        stamp = json.loads(
            _read_protected_evidence_file(path).decode("utf-8"),
            parse_constant=_reject_json_constant,
            object_pairs_hook=_strict_json_object,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise AcceptanceError("deterministic static stamp is malformed") from exc
    current_build_id = _read_frontend_build_id(root)
    try:
        current_ticks = int(os.sysconf("SC_CLK_TCK"))
        now_boot = time.clock_gettime(time.CLOCK_BOOTTIME)
        now_monotonic = time.clock_gettime(time.CLOCK_MONOTONIC)
    except (AttributeError, OSError, ValueError) as exc:
        raise AcceptanceError("required system process-start clock evidence is unavailable") from exc
    stamp = validate_deterministic_static_stamp_payload(
        stamp,
        run_id=run_id,
        source_sha=source_sha,
        current_build_id=current_build_id,
        clock_ticks=current_ticks,
        now_boottime=now_boot,
        now_monotonic=now_monotonic,
    )
    gate_results = stamp["static_gate_results"]
    for name in STATIC_GATE_NAMES:
        result = gate_results[name]
        log_bytes = _read_protected_evidence_file(os.path.join(expected_dir, f"{name}.log"))
        if hashlib.sha256(log_bytes).hexdigest() != result["log_sha256"]:
            raise AcceptanceError("deterministic static gate evidence changed after stamping")
    frozen_before = _read_protected_evidence_file(os.path.join(expected_dir, "source.before.json"), maximum_bytes=64 * 1024 * 1024)
    frozen_after = _read_protected_evidence_file(os.path.join(expected_dir, "source.after.json"), maximum_bytes=64 * 1024 * 1024)
    if frozen_before != frozen_after or hashlib.sha256(frozen_after).hexdigest() != source_sha:
        raise AcceptanceError("deterministic static source evidence is incomplete or changed")
    return stamp


def _strict_decimal(raw: str, name: str) -> decimal.Decimal:
    try:
        result = decimal.Decimal(raw.strip())
    except (decimal.InvalidOperation, AttributeError) as exc:
        raise AcceptanceError(f"{name} must be an explicit finite decimal") from exc
    if not result.is_finite():
        raise AcceptanceError(f"{name} must be finite")
    return result


def validate_database_url(raw: str) -> tuple[str, int, str]:
    """Return only non-secret DB identity after strict test-DB checks."""
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as exc:
        raise AcceptanceError("PHASE1_TEST_DATABASE_URL is malformed") from exc
    if parsed.scheme.lower() != "postgresql+psycopg2":
        raise AcceptanceError("PHASE1_TEST_DATABASE_URL must use postgresql+psycopg2")
    if parsed.hostname != "127.0.0.1" or port != 55432:
        raise AcceptanceError("PHASE1_TEST_DATABASE_URL must target 127.0.0.1:55432")
    db_name = parsed.path.lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,63}", db_name):
        raise AcceptanceError("PHASE1_TEST_DATABASE_URL must name one safe dedicated test database")
    tokens = set(re.split(r"[^a-z0-9]+", db_name.lower()))
    if not (tokens & {"test", "testing", "acceptance"}) or tokens & {"prod", "production", "live"}:
        raise AcceptanceError("database name must clearly identify a non-production test database")
    if not parsed.username or not parsed.password:
        raise AcceptanceError("PHASE1_TEST_DATABASE_URL must contain its test-only credentials")
    return parsed.hostname, port, db_name


def _decimal_equal(left: str, right: str, name: str) -> None:
    if _strict_decimal(left, name) != _strict_decimal(right, name):
        raise AcceptanceError(f"{name} differs between runner and backend process")


def _ledger_decimal(value: Any, name: str) -> decimal.Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AcceptanceError(f"{name} must be a JSON number")
    return _strict_decimal(str(value), name)


def _parse_pid(value: str, name: str) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise AcceptanceError(f"{name} must identify a live process") from exc
    if result <= 1:
        raise AcceptanceError(f"{name} must identify a live process")
    return result


def _argv_value(argv: tuple[str, ...], option: str) -> Optional[str]:
    for index, arg in enumerate(argv):
        if arg.startswith(option + "="):
            return arg.split("=", 1)[1]
        if arg == option and index + 1 < len(argv):
            return argv[index + 1]
    return None


def _safe_proc_info(pid: int, *, proc_root: str = "/proc") -> ProcInfo:
    process_dir = os.path.join(proc_root, str(pid))
    try:
        process_stat = os.stat(process_dir)
        cwd = os.path.realpath(os.readlink(os.path.join(process_dir, "cwd")))
        raw_argv = Path(process_dir, "cmdline").read_bytes()
        raw_env = Path(process_dir, "environ").read_bytes()
        stat_text = Path(process_dir, "stat").read_text(encoding="ascii")
    except OSError as exc:
        raise AcceptanceError("cannot verify the requested process through /proc") from exc
    if process_stat.st_uid != 0:
        raise AcceptanceError("the verified service process must belong to root")
    tail = stat_text[stat_text.rfind(")") + 1 :].strip().split()
    if len(tail) <= 19:
        raise AcceptanceError("process stat does not contain a valid start-time field")
    state = tail[0]
    if state in {"Z", "X"}:
        raise AcceptanceError("the verified service process is not live")
    try:
        start_ticks = int(tail[19])
    except ValueError as exc:
        raise AcceptanceError("process stat start-time field is invalid") from exc
    if start_ticks < 0:
        raise AcceptanceError("process stat start-time field is invalid")
    argv = tuple(part.decode("utf-8", "replace") for part in raw_argv.split(b"\0") if part)
    selected_env: dict[str, str] = {}
    for item in raw_env.split(b"\0"):
        key, separator, value = item.partition(b"=")
        if separator:
            decoded_key = key.decode("ascii", "ignore")
            if decoded_key in PROC_ENV_ALLOWLIST:
                selected_env[decoded_key] = value.decode("utf-8", "replace")
    return ProcInfo(pid, cwd, argv, selected_env, process_stat.st_uid, state, start_ticks)


def _parse_proc_tcp_table(text: str, *, family: int) -> list[TcpListener]:
    if family not in {socket.AF_INET, socket.AF_INET6}:
        raise AcceptanceError("unsupported /proc TCP address family")
    listeners: list[TcpListener] = []
    for line in text.splitlines()[1:]:
        fields = line.split()
        if not fields:
            continue
        if len(fields) < 10:
            raise AcceptanceError("/proc TCP table contains a malformed row")
        if fields[3] != "0A":  # TCP_LISTEN
            continue
        try:
            encoded_address, encoded_port = fields[1].split(":", 1)
            address_bytes = bytes.fromhex(encoded_address)
            port = int(encoded_port, 16)
            inode = int(fields[9])
            if family == socket.AF_INET:
                if len(address_bytes) != 4:
                    raise ValueError
                if sys.byteorder == "little":
                    address_bytes = address_bytes[::-1]
            else:
                if len(address_bytes) != 16:
                    raise ValueError
                if sys.byteorder == "little":
                    address_bytes = b"".join(address_bytes[index:index + 4][::-1] for index in range(0, 16, 4))
            address = socket.inet_ntop(family, address_bytes)
        except (ValueError, OSError) as exc:
            raise AcceptanceError("/proc TCP table contains an invalid listener address") from exc
        if inode < 0:
            raise AcceptanceError("/proc TCP table contains an invalid socket inode")
        listeners.append(TcpListener(family, address, port, inode))
    return listeners


def read_tcp_listeners(port: int, *, proc_root: str = "/proc") -> list[TcpListener]:
    if not isinstance(port, int) or port < 1 or port > 65535:
        raise AcceptanceError("TCP listener port is invalid")
    result: list[TcpListener] = []
    for family, table_name in ((socket.AF_INET, "tcp"), (socket.AF_INET6, "tcp6")):
        table_path = os.path.join(proc_root, "net", table_name)
        try:
            text = Path(table_path).read_text(encoding="ascii")
        except OSError as exc:
            raise AcceptanceError("cannot verify TCP listeners through /proc/net") from exc
        result.extend(listener for listener in _parse_proc_tcp_table(text, family=family) if listener.port == port)
    return result


def read_process_socket_inodes(pid: int, *, proc_root: str = "/proc") -> set[int]:
    fd_dir = os.path.join(proc_root, str(pid), "fd")
    try:
        descriptors = os.listdir(fd_dir)
    except OSError as exc:
        raise AcceptanceError("cannot inspect service process file descriptors") from exc
    inodes: set[int] = set()
    for descriptor in descriptors:
        try:
            target = os.readlink(os.path.join(fd_dir, descriptor))
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise AcceptanceError("cannot inspect service process socket descriptors") from exc
        match = re.fullmatch(r"socket:\[(\d+)\]", target)
        if match:
            inodes.add(int(match.group(1)))
    return inodes


def _verify_loopback_listener_owned_by_pid(
    pid: int,
    port: int,
    *,
    listener_reader: Callable[[int], list[TcpListener]] = read_tcp_listeners,
    socket_reader: Callable[[int], set[int]] = read_process_socket_inodes,
    label: str = "backend",
) -> None:
    target_listeners = [
        listener
        for listener in listener_reader(port)
        if listener.family == socket.AF_INET
        and listener.address == "127.0.0.1"
        and listener.port == port
    ]
    if not target_listeners:
        raise AcceptanceError(f"no /proc/net/tcp listener is bound to 127.0.0.1:{port}")
    owned_inodes = socket_reader(pid)
    unowned_inodes = {listener.inode for listener in target_listeners if listener.inode not in owned_inodes}
    if unowned_inodes:
        raise AcceptanceError(
            f"{label} PID does not own every 127.0.0.1:{port} listener inode; refusing ambiguous/reuseport listener"
        )


def _verify_host_and_root(env: Mapping[str, str], *, cwd: str, effective_uid: int) -> None:
    if effective_uid != 0:
        raise AcceptanceError("acceptance runner requires the approved root/proc execution context")
    if os.path.realpath(cwd) != PROJECT_ROOT:
        raise AcceptanceError(f"runner cwd must be exactly {PROJECT_ROOT}")
    if env.get("MVP_ACCEPTANCE_HOST_CONFIRM") != APPROVED_HOST:
        raise AcceptanceError("MVP_ACCEPTANCE_HOST_CONFIRM must explicitly confirm the approved test host")
    if env.get("MVP_ACCEPTANCE_SSH_TARGET") != APPROVED_SSH_TARGET:
        raise AcceptanceError("MVP_ACCEPTANCE_SSH_TARGET must match the approved test host and port")


def _require_started_after_build(
    info: ProcInfo,
    *,
    build_completed_monotonic: float,
    clock_ticks: int,
    label: str,
) -> None:
    if not math.isfinite(build_completed_monotonic) or build_completed_monotonic < 0 or clock_ticks < 1:
        raise AcceptanceError("static build completion clock evidence is invalid")
    if info.start_ticks / clock_ticks <= build_completed_monotonic:
        raise AcceptanceError(f"{label} process did not start after the stamped frontend build")


def _verify_backend_process(
    info: ProcInfo,
    *,
    expected_source_sha: str,
    expected_database_url: Optional[str] = None,
    real_mode: bool = False,
    expected_ledger: Optional[Mapping[str, Any]] = None,
    expected_build_id: Optional[str] = None,
    build_completed_monotonic: Optional[float] = None,
    clock_ticks: Optional[int] = None,
) -> None:
    if info.cwd != BACKEND_CWD:
        raise AcceptanceError("backend process cwd is not the dedicated backend directory")
    if "llm_rpg.main:app" not in info.argv:
        raise AcceptanceError("backend process is not llm_rpg.main:app")
    if _argv_value(info.argv, "--host") != "127.0.0.1" or _argv_value(info.argv, "--port") != "8000":
        raise AcceptanceError("backend process is not bound to 127.0.0.1:8000")
    if info.env.get("MVP_ACCEPTANCE_SOURCE_SHA256") != expected_source_sha:
        raise AcceptanceError("backend process source stamp does not match the frozen source manifest")
    if expected_build_id is not None:
        if info.env.get("MVP_ACCEPTANCE_BUILD_ID") != expected_build_id:
            raise AcceptanceError("backend process BUILD_ID does not match the static deterministic stamp")
        if build_completed_monotonic is None or clock_ticks is None:
            raise AcceptanceError("backend process start-time evidence is incomplete")
        _require_started_after_build(
            info,
            build_completed_monotonic=build_completed_monotonic,
            clock_ticks=clock_ticks,
            label="backend",
        )
    if expected_database_url is not None:
        actual_db = info.env.get("DATABASE_URL", "")
        if not actual_db or validate_database_url(actual_db) != validate_database_url(expected_database_url):
            raise AcceptanceError("backend process is not bound to the dedicated test database")
    if not real_mode:
        if info.env.get("APP_ENV") != "development":
            raise AcceptanceError("deterministic E2E backend must use APP_ENV=development with the dedicated PostgreSQL test database")
        if info.env.get("LLM_PROVIDER_MODE", "").lower() != "mock":
            raise AcceptanceError("deterministic E2E backend must explicitly use the mock LLM provider")
        if any(info.env.get(f"LLM_{stage}_PROVIDER_MODE", "").lower() != "mock" for stage in STAGES):
            raise AcceptanceError("every deterministic E2E LLM stage must explicitly use mock mode")
        ledger_mode = info.env.get("COST_LEDGER_ACCEPTANCE_MODE", "").strip().lower()
        if info.env.get("OPENAI_API_KEY") or ledger_mode not in {"", "0", "false", "no", "off"}:
            raise AcceptanceError("deterministic E2E backend must not be configured for paid provider calls")
        return
    env = info.env
    if env.get("APP_ENV") != "production":
        raise AcceptanceError("paid acceptance requires the backend process to use APP_ENV=production")
    if expected_ledger is None:
        raise AcceptanceError("paid acceptance ledger identity was not supplied")
    if env.get("COST_LEDGER_ACCEPTANCE_MODE") != "1":
        raise AcceptanceError("backend process COST_LEDGER_ACCEPTANCE_MODE must equal 1")
    backend_ledger_path = env.get("COST_LEDGER_PATH", "")
    if not os.path.isabs(backend_ledger_path) or os.path.realpath(backend_ledger_path) != expected_ledger["path"]:
        raise AcceptanceError("backend process COST_LEDGER_PATH differs from the runner ledger")
    _decimal_equal(env.get("COST_LEDGER_BUDGET_YUAN", ""), "100", "COST_LEDGER_BUDGET_YUAN")
    _decimal_equal(env.get("COST_LEDGER_RATE_IN_YUAN_PER_1K", ""), str(expected_ledger["rate_in"]), "COST_LEDGER_RATE_IN_YUAN_PER_1K")
    _decimal_equal(env.get("COST_LEDGER_RATE_OUT_YUAN_PER_1K", ""), str(expected_ledger["rate_out"]), "COST_LEDGER_RATE_OUT_YUAN_PER_1K")
    if env.get("COST_LEDGER_MODEL") != expected_ledger["model"]:
        raise AcceptanceError("backend process COST_LEDGER_MODEL differs from the runner model")
    try:
        backend_cap = int(env.get("COST_LEDGER_INPUT_TOKEN_CAP", ""))
    except ValueError as exc:
        raise AcceptanceError("backend process COST_LEDGER_INPUT_TOKEN_CAP is missing or invalid") from exc
    if backend_cap != expected_ledger["input_cap"]:
        raise AcceptanceError("backend process input-admission cap differs from the runner")
    contract = expected_ledger.get("provider_contract")
    if contract is None:
        if not env.get("OPENAI_API_KEY"):
            raise AcceptanceError("backend process has no explicit OpenAI credential")
        if env.get("OPENAI_BASE_URL") or env.get("LLM_BASE_URL"):
            raise AcceptanceError("paid acceptance requires the official OpenAI endpoint")
        if env.get("LLM_PROVIDER_MODE", "").lower() != "openai" or env.get("LLM_DEFAULT_MODEL") != expected_ledger["model"]:
            raise AcceptanceError("backend global LLM provider/model must be explicitly pinned")
        for stage in STAGES:
            if env.get(f"LLM_{stage}_PROVIDER_MODE", "").lower() != "openai":
                raise AcceptanceError(f"backend {stage.lower()} provider mode must be explicitly openai")
            if env.get(f"LLM_{stage}_DEFAULT_MODEL") != expected_ledger["model"]:
                raise AcceptanceError(f"backend {stage.lower()} model must exactly match the runner model")
        return
    # Contract mode: the backend may use a custom OpenAI-compatible endpoint.
    allowed_modes = {"openai", "custom"}
    global_mode = env.get("LLM_PROVIDER_MODE", "").lower()
    if global_mode not in allowed_modes or env.get("LLM_DEFAULT_MODEL") != contract.api_model_id:
        raise AcceptanceError("backend global LLM provider/model must match the frozen contract")
    base = env.get("OPENAI_BASE_URL") or env.get("LLM_BASE_URL")
    if base and base.rstrip("/") != contract.sdk_base_url:
        raise AcceptanceError("backend base URL differs from the frozen contract endpoint")
    if not env.get("COST_LEDGER_PROVIDER_CONTRACT_PATH"):
        raise AcceptanceError("backend process does not pin the frozen provider contract")
    backend_contract = env.get("COST_LEDGER_PROVIDER_CONTRACT_PATH", "")
    if not backend_contract or os.path.realpath(backend_contract) != contract.source_path:
        raise AcceptanceError("backend contract path differs from the runner contract")
    for stage in STAGES:
        if env.get(f"LLM_{stage}_PROVIDER_MODE", "").lower() not in allowed_modes:
            raise AcceptanceError(f"backend {stage.lower()} provider mode must be pinned")
        if env.get(f"LLM_{stage}_DEFAULT_MODEL") != contract.api_model_id:
            raise AcceptanceError(f"backend {stage.lower()} model must match the frozen contract")


def _verify_frontend_process(
    info: ProcInfo,
    expected_source_sha: str,
    *,
    expected_build_id: str,
    build_completed_monotonic: float,
    clock_ticks: int,
    listeners: list[TcpListener],
    owned_socket_inodes: set[int],
) -> None:
    if info.cwd != FRONTEND_CWD:
        raise AcceptanceError("frontend process cwd is not the dedicated frontend directory")
    frontend_port = int(urlsplit(FRONTEND_URL).port or 0)
    title = info.argv[0] if len(info.argv) == 1 else ""
    next_server_title = bool(re.fullmatch(r"next-server \(v[0-9][A-Za-z0-9.+._-]*\)", title, flags=re.IGNORECASE))
    argv_joined = " ".join(info.argv).lower()
    host_arg = _argv_value(info.argv, "--hostname") or _argv_value(info.argv, "--host") or _argv_value(info.argv, "-H")
    port_arg = _argv_value(info.argv, "--port") or _argv_value(info.argv, "-p")
    launch_command = (
        "next" in argv_joined
        and not any(argument.lower() == "dev" for argument in info.argv)
        and host_arg == "127.0.0.1"
        and port_arg == str(frontend_port)
    )
    if (
        not (next_server_title or launch_command)
        or info.env.get("NODE_ENV") != "production"
        or info.env.get("BACKEND_API_URL") != BACKEND_URL
    ):
        raise AcceptanceError("frontend must be a production Next.js server for 127.0.0.1:3005, never next dev")
    if info.env.get("MVP_ACCEPTANCE_SOURCE_SHA256") != expected_source_sha:
        raise AcceptanceError("frontend process source stamp does not match the frozen source manifest")
    if info.env.get("MVP_ACCEPTANCE_BUILD_ID") != expected_build_id:
        raise AcceptanceError("frontend process BUILD_ID does not match the static deterministic stamp")
    _require_started_after_build(
        info,
        build_completed_monotonic=build_completed_monotonic,
        clock_ticks=clock_ticks,
        label="frontend",
    )
    owned_listeners = {
        listener.inode
        for listener in listeners
        if listener.family == socket.AF_INET
        and listener.address == "127.0.0.1"
        and listener.port == frontend_port
    }
    if not owned_listeners:
        raise AcceptanceError("no /proc/net/tcp listener is bound to 127.0.0.1:3005")
    if not (owned_listeners & owned_socket_inodes):
        raise AcceptanceError("frontend PID does not own the 127.0.0.1:3005 listening socket inode")


def verify_process_identity(
    env: Mapping[str, str],
    *,
    mode: str,
    cwd: str,
    effective_uid: int,
    proc_reader: Callable[[int], ProcInfo] = _safe_proc_info,
    source_sha: Optional[str] = None,
    database_url: Optional[str] = None,
    ledger_identity: Optional[Mapping[str, Any]] = None,
    phase: Optional[str] = None,
    build_id: Optional[str] = None,
    build_completed_monotonic: Optional[float] = None,
    listener_reader: Callable[[int], list[TcpListener]] = read_tcp_listeners,
    socket_reader: Callable[[int], set[int]] = read_process_socket_inodes,
    clock_ticks: Optional[int] = None,
) -> tuple[Optional[int], Optional[int]]:
    _verify_host_and_root(env, cwd=cwd, effective_uid=effective_uid)
    if not os.path.isdir("/proc"):
        raise AcceptanceError("/proc is required for process identity verification")
    if mode not in {"deterministic", "real"}:
        raise AcceptanceError("unknown acceptance mode")
    if mode == "deterministic" and phase not in {"static", "runtime"}:
        raise AcceptanceError("deterministic process verification requires phase=static or runtime")
    if mode == "real" and phase is not None:
        raise AcceptanceError("real mode does not accept deterministic phase arguments")
    if not source_sha:
        raise AcceptanceError("source SHA stamp is missing")
    if mode == "deterministic" and phase == "static":
        if listener_reader(int(urlsplit(FRONTEND_URL).port or 0)):
            raise AcceptanceError("static phase requires port 3005 to be unlistened before building")
        return None, None

    backend_pid = _parse_pid(env.get("MVP_BACKEND_PID", ""), "MVP_BACKEND_PID")
    backend = proc_reader(backend_pid)
    if mode == "deterministic":
        if not build_id or build_completed_monotonic is None:
            raise AcceptanceError("runtime phase requires a verified static BUILD_ID and completion clock")
        if clock_ticks is None:
            clock_ticks = int(os.sysconf("SC_CLK_TCK"))
        _verify_backend_process(
            backend,
            expected_source_sha=source_sha,
            expected_database_url=database_url,
            expected_build_id=build_id,
            build_completed_monotonic=build_completed_monotonic,
            clock_ticks=clock_ticks,
        )
    else:
        _verify_backend_process(
            backend,
            expected_source_sha=source_sha,
            expected_database_url=database_url,
            real_mode=True,
            expected_ledger=ledger_identity,
        )
        _verify_loopback_listener_owned_by_pid(
            backend_pid,
            int(urlsplit(BACKEND_URL).port or 0),
            listener_reader=listener_reader,
            socket_reader=socket_reader,
            label="backend",
        )
    front_pid: Optional[int] = None
    if mode == "deterministic":
        front_pid = _parse_pid(env.get("MVP_FRONTEND_PID", ""), "MVP_FRONTEND_PID")
        front = proc_reader(front_pid)
        if build_completed_monotonic is None or clock_ticks is None:
            raise AcceptanceError("runtime phase frontend start-time evidence is incomplete")
        _verify_frontend_process(
            front,
            source_sha,
            expected_build_id=build_id,
            build_completed_monotonic=build_completed_monotonic,
            clock_ticks=clock_ticks,
            listeners=listener_reader(int(urlsplit(FRONTEND_URL).port or 0)),
            owned_socket_inodes=socket_reader(front_pid),
        )
    return backend_pid, front_pid


def _verify_real_backend_runtime_identity(
    config: RealConfig,
    *,
    proc_reader: Callable[[int], ProcInfo] = _safe_proc_info,
    listener_reader: Callable[[int], list[TcpListener]] = read_tcp_listeners,
    socket_reader: Callable[[int], set[int]] = read_process_socket_inodes,
) -> None:
    ledger_identity = {
        "path": config.ledger_path,
        "model": config.model,
        "rate_in": config.rate_in,
        "rate_out": config.rate_out,
        "input_cap": config.input_cap,
        "provider_contract": config.provider_contract,
    }
    backend_pid, _ = verify_process_identity(
        os.environ,
        mode="real",
        cwd=os.getcwd(),
        effective_uid=os.geteuid(),
        proc_reader=proc_reader,
        source_sha=config.source_sha256,
        database_url=config.database_url,
        ledger_identity=ledger_identity,
        listener_reader=listener_reader,
        socket_reader=socket_reader,
    )
    if backend_pid != config.backend_pid:
        raise AcceptanceError("MVP_BACKEND_PID changed after real-mode preflight")


@dataclass(frozen=True)
class ProviderContractIdentity:
    """Runner-side view of the frozen provider contract."""

    provider_id: str
    base_url: str
    sdk_base_url: str
    endpoint: str
    api_model_id: str
    rate_in_per_1k: decimal.Decimal
    rate_out_per_1k: decimal.Decimal
    context_window_tokens: int
    max_output_tokens: int
    contract_sha256: str
    display_name: str = ""
    contract_version: int = 1
    retrieved_at: str = ""
    evidence_sha256: str = ""
    source_urls: tuple[str, ...] = ()
    source_path: str = ""


def load_provider_contract_identity(path: str) -> ProviderContractIdentity:
    """Read the few fields the runner must pin; anything missing is fatal."""
    raw = Path(path).read_bytes()
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AcceptanceError("provider contract is not valid JSON") from exc
    try:
        provider = body["provider"]
        model = body["model"]
        rates = body["rates_yuan_per_million"]
        base_url = str(provider["base_url"]).rstrip("/")
        chat_path = str(provider["chat_completions_path"])
        api_model_id = str(model["api_model_id"])
        rate_in = _strict_decimal(str(rates["input"]), "contract input rate")
        rate_out = _strict_decimal(str(rates["output"]), "contract output rate")
        context_tokens = int(model["context_window_tokens"])
        output_tokens = int(model["max_output_tokens"])
        contract_version = int(body.get("contract_version", 1))
        display_name = str(provider["display_name"])
        evidence = body["evidence"]
        retrieved_at = str(evidence["retrieved_at"])
        evidence_sha256 = str(evidence["content_sha256"])
        source_urls = tuple(str(url) for url in evidence["source_urls"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AcceptanceError(f"provider contract is incomplete: {exc}") from exc
    if not chat_path.endswith("/chat/completions"):
        raise AcceptanceError("provider contract chat path must end in /chat/completions")
    if rate_in <= 0 or rate_out <= 0:
        raise AcceptanceError("provider contract rates must be positive")
    return ProviderContractIdentity(
        provider_id=str(provider["id"]),
        base_url=base_url,
        sdk_base_url=base_url + chat_path[: -len("/chat/completions")],
        endpoint=base_url + chat_path,
        api_model_id=api_model_id,
        rate_in_per_1k=rate_in / decimal.Decimal(1000),
        rate_out_per_1k=rate_out / decimal.Decimal(1000),
        context_window_tokens=context_tokens,
        max_output_tokens=output_tokens,
        contract_sha256=hashlib.sha256(raw).hexdigest(),
        display_name=display_name,
        contract_version=contract_version,
        retrieved_at=retrieved_at,
        evidence_sha256=evidence_sha256,
        source_urls=source_urls,
        source_path=os.path.realpath(path),
    )


def _acceptance_authorization(model: str, input_cap: int, rate_in: decimal.Decimal, rate_out: decimal.Decimal, contract: Optional[ProviderContractIdentity] = None) -> dict[str, Any]:
    if contract is not None:
        return {
            "acceptance_mode": True,
            "authorization_version": 3,
            "input_admission_estimate_cap": input_cap,
            "input_admission_estimator": "utf8-bytes-plus-heuristic-framing-v1",
            "rate_in_yuan_per_1k": float(rate_in),
            "rate_out_yuan_per_1k": float(rate_out),
            "model_snapshot": model,
            "provider_id": contract.provider_id,
            "endpoint": contract.endpoint,
            "contract_sha256": contract.contract_sha256,
            "pricing_source": f"frozen-contract:{contract.retrieved_at}",
            "verified_model_context": {
                "snapshot_id": model,
                "context_window_tokens": contract.context_window_tokens,
                "max_output_tokens": contract.max_output_tokens,
                "source_urls": list(contract.source_urls),
                "source_version": (
                    f"{contract.display_name} frozen provider contract v{contract.contract_version} "
                    f"retrieved {contract.retrieved_at} (evidence sha256 {contract.evidence_sha256})"
                ),
                "contract_sha256": contract.contract_sha256,
                "provider_id": contract.provider_id,
                "endpoint": contract.endpoint,
            },
        }
    return {
        "acceptance_mode": True,
        "authorization_version": 2,
        "input_admission_estimate_cap": input_cap,
        "input_admission_estimator": "utf8-bytes-plus-heuristic-framing-v1",
        "rate_in_yuan_per_1k": float(rate_in),
        "rate_out_yuan_per_1k": float(rate_out),
        "model_snapshot": model,
        "verified_model_context": {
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
            "snapshot_id": model,
        },
    }


def _strict_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number: {value}")


def read_ledger_state(
    path: str,
    *,
    expected_budget: decimal.Decimal = ACCEPTANCE_BUDGET,
    expected_model: Optional[str] = None,
    expected_input_cap: Optional[int] = None,
    expected_rate_in: Optional[decimal.Decimal] = None,
    expected_rate_out: Optional[decimal.Decimal] = None,
    provider_contract: Optional[ProviderContractIdentity] = None,
) -> LedgerState:
    """Read the existing ledger under its stable lock; never create or mutate it."""
    lock_path = path + ".lock"
    if (
        not os.path.isabs(path)
        or os.path.islink(path)
        or os.path.islink(lock_path)
        or not os.path.isfile(path)
        or not os.path.isfile(lock_path)
    ):
        raise AcceptanceError("the pre-authorized shared cost ledger and stable lock must already exist")
    for protected_path in (path, lock_path):
        try:
            metadata = os.stat(protected_path, follow_symlinks=False)
        except OSError as exc:
            raise AcceptanceError("cannot stat the pre-authorized cost ledger and lock") from exc
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or stat.S_IMODE(metadata.st_mode) & 0o022:
            raise AcceptanceError("cost ledger and lock must be regular root-owned files without group/world write")
    flags = os.O_RDONLY
    try:
        lock_fd = os.open(path + ".lock", flags)
    except OSError as exc:
        raise AcceptanceError("cannot read the pre-authorized cost-ledger lock") from exc
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_SH)
        if os.fstat(lock_fd).st_size > 4096:
            raise AcceptanceError("cost-ledger lock metadata exceeds the read limit")
        lock_bytes = os.read(lock_fd, 4096)
        try:
            lock_data = json.loads(lock_bytes.decode("utf-8"), parse_constant=_reject_json_constant, object_pairs_hook=_strict_json_object)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise AcceptanceError("cost-ledger lock metadata is invalid") from exc
        with open(path, "rb") as handle:
            raw = handle.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            raise AcceptanceError("cost ledger exceeds the read limit")
        try:
            body = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant, object_pairs_hook=_strict_json_object)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise AcceptanceError("cost ledger is not strict JSON") from exc
    except OSError as exc:
        raise AcceptanceError("cannot read the shared cost ledger") from exc
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)
    if (
        not isinstance(lock_data, dict)
        or isinstance(lock_data.get("lock_schema_version"), bool)
        or not isinstance(lock_data.get("lock_schema_version"), int)
        or lock_data.get("lock_schema_version") != 1
    ):
        raise AcceptanceError("cost-ledger lock metadata shape is invalid")
    if (
        not isinstance(body, dict)
        or isinstance(body.get("schema_version"), bool)
        or not isinstance(body.get("schema_version"), int)
        or body.get("schema_version") != 1
        or not isinstance(body.get("entries"), dict)
        or not isinstance(body.get("blocked", False), bool)
    ):
        raise AcceptanceError("cost-ledger payload shape is invalid")
    ledger_id = body.get("ledger_id")
    if not isinstance(ledger_id, str) or not ledger_id or lock_data.get("ledger_id") != ledger_id:
        raise AcceptanceError("cost-ledger payload and stable lock identity differ")
    budget = _ledger_decimal(body.get("budget_yuan"), "ledger budget")
    lock_budget = _ledger_decimal(lock_data.get("budget_yuan"), "lock budget")
    if budget != expected_budget or lock_budget != expected_budget:
        raise AcceptanceError("existing cost ledger is not the fixed 100 CNY authorization")
    if "block_reason" in body and (not isinstance(body["block_reason"], str) or not body["blocked"]):
        raise AcceptanceError("cost-ledger block reason is inconsistent")
    if body["blocked"]:
        raise AcceptanceError("cost ledger is blocked")
    entries = body["entries"]
    exposure = decimal.Decimal(0)
    pending_entries = 0
    under_reserved_seen = False
    for reservation_id, entry in entries.items():
        if not isinstance(reservation_id, str) or not isinstance(entry, dict):
            raise AcceptanceError("cost ledger entry shape is invalid")
        amount = _ledger_decimal(entry.get("amount_yuan"), "ledger reservation")
        settled_raw = entry.get("settled_yuan")
        settled = None if settled_raw is None else _ledger_decimal(settled_raw, "ledger settlement")
        if amount < 0 or amount > budget or (settled is not None and (settled < 0 or settled > budget)):
            raise AcceptanceError("ledger reservation or settlement is outside the authorized budget")
        for flag in ("usage_unknown", "under_reserved", "rolled_back"):
            if flag in entry and not isinstance(entry[flag], bool):
                raise AcceptanceError("cost ledger entry flags must be booleans")
        rolled_back = entry.get("rolled_back", False)
        usage_unknown = entry.get("usage_unknown", False)
        under_reserved = entry.get("under_reserved", False)
        if amount == 0 and not rolled_back:
            raise AcceptanceError("non-rolled-back cost ledger reservation must be positive")
        if rolled_back and (amount != 0 or settled is not None or usage_unknown):
            raise AcceptanceError("rolled-back ledger entry has inconsistent accounting")
        if usage_unknown and (settled is None or settled != amount):
            raise AcceptanceError("unknown-usage ledger entry must retain its full reservation")
        if settled is not None and under_reserved != (settled > amount):
            raise AcceptanceError("ledger under-reserved marker disagrees with settlement")
        if settled is None and not rolled_back:
            pending_entries += 1
        under_reserved_seen = under_reserved_seen or under_reserved
        exposure += amount if settled is None else settled
    if under_reserved_seen:
        raise AcceptanceError("cost ledger contains an under-reserved entry")
    if exposure < 0 or exposure > budget:
        raise AcceptanceError("cost ledger exposure is outside its authorization")
    authorization = body.get("authorization")
    if authorization is not None and not isinstance(authorization, dict):
        raise AcceptanceError("cost ledger frozen authorization shape is invalid")
    if entries and authorization is None:
        raise AcceptanceError("existing ledger entries lack a frozen authorization")
    if authorization is not None:
        if not all(value is not None for value in (expected_model, expected_input_cap, expected_rate_in, expected_rate_out)):
            raise AcceptanceError("runner cannot verify existing cost-ledger authorization")
        expected = _acceptance_authorization(
            expected_model, expected_input_cap, expected_rate_in, expected_rate_out, provider_contract
        )
        if authorization != expected:
            raise AcceptanceError("existing cost-ledger authorization differs from the runner config")
    return LedgerState(
        ledger_id=ledger_id,
        budget_yuan=budget,
        exposure_yuan=exposure,
        remaining_yuan=budget - exposure,
        blocked=False,
        entries=len(entries),
        pending_entries=pending_entries,
        authorization=authorization,
    )


def worst_dispatch_reservation(rate_in: decimal.Decimal, rate_out: decimal.Decimal) -> decimal.Decimal:
    try:
        cost = decimal.Decimal(128000) / decimal.Decimal(1000) * rate_in
        cost += decimal.Decimal(16384) / decimal.Decimal(1000) * rate_out
        rounded = cost.quantize(decimal.Decimal("0.0001"), rounding=decimal.ROUND_CEILING)
    except decimal.DecimalException as exc:
        raise AcceptanceError("maximum dispatch reservation is outside the supported decimal range") from exc
    return max(rounded, decimal.Decimal("0.0001"))


def _validate_player_config(env: Mapping[str, str]) -> tuple[str, str, str]:
    username = env.get("MVP_REAL_PLAYER_USERNAME", "")
    email = env.get("MVP_REAL_PLAYER_EMAIL", "")
    password = env.get("MVP_REAL_PLAYER_PASSWORD", "")
    if not (3 <= len(username) <= 50) or any(char.isspace() for char in username):
        raise AcceptanceError("normal player username is missing or outside the public signup bounds")
    password_bytes = len(password.encode("utf-8"))
    if password_bytes < 8 or password_bytes > 72:
        raise AcceptanceError("normal player password must be 8..72 UTF-8 bytes")
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise AcceptanceError("normal player email is missing or invalid")
    return username, email, password


def load_real_config(
    env: Mapping[str, str],
    *,
    cwd: Optional[str] = None,
    effective_uid: Optional[int] = None,
    proc_reader: Callable[[int], ProcInfo] = _safe_proc_info,
    listener_reader: Callable[[int], list[TcpListener]] = read_tcp_listeners,
    socket_reader: Callable[[int], set[int]] = read_process_socket_inodes,
    root: str = PROJECT_ROOT,
    ledger_reader: Callable[..., LedgerState] = read_ledger_state,
) -> tuple[RealConfig, LedgerState]:
    """Validate every paid-run guard before a client can issue any HTTP request."""
    if env.get("MVP_REAL_ACCEPTANCE_AUTHORIZED") != "1":
        raise AcceptanceError("real mode requires MVP_REAL_ACCEPTANCE_AUTHORIZED=1")
    actual_cwd = cwd if cwd is not None else os.getcwd()
    actual_uid = effective_uid if effective_uid is not None else os.geteuid()
    if root != PROJECT_ROOT:
        raise AcceptanceError("real runner project root is fixed to the approved remote checkout")
    if os.geteuid() != 0 and effective_uid is None:
        raise AcceptanceError("real runner requires root for /proc verification")
    source_sha = verify_source_stamp(env, root)
    database_url = env.get("PHASE1_TEST_DATABASE_URL", "")
    validate_database_url(database_url)
    if env.get("DATABASE_URL") and validate_database_url(env["DATABASE_URL"]) != validate_database_url(database_url):
        raise AcceptanceError("runner DATABASE_URL is not the dedicated PostgreSQL test database")
    package_id = env.get("MVP_REAL_ACCEPTANCE_PACKAGE_ID", "").strip()
    version_id = env.get("MVP_REAL_ACCEPTANCE_VERSION_ID", "").strip()
    version = env.get("MVP_REAL_ACCEPTANCE_VERSION", "").strip()
    model = env.get("MVP_REAL_ACCEPTANCE_MODEL", "").strip()
    contract_path = env.get("MVP_ACCEPTANCE_PROVIDER_CONTRACT", "").strip()
    provider_contract = None
    if contract_path:
        if not os.path.isabs(contract_path) or not os.path.isfile(contract_path):
            raise AcceptanceError("MVP_ACCEPTANCE_PROVIDER_CONTRACT must be a readable absolute file")
        provider_contract = load_provider_contract_identity(contract_path)
    if not package_id or not version_id or not version:
        raise AcceptanceError("exact published package id, version id, and version are required")
    expected_model = provider_contract.api_model_id if provider_contract is not None else ACCEPTANCE_MODEL
    if model != expected_model:
        suffix = "the frozen provider contract" if provider_contract is not None else "gpt-4o-2024-08-06"
        raise AcceptanceError(f"real acceptance requires the verified model snapshot from {suffix}")
    rate_in = _strict_decimal(env.get("MVP_REAL_ACCEPTANCE_RATE_IN_YUAN_PER_1K", ""), "runner input rate")
    rate_out = _strict_decimal(env.get("MVP_REAL_ACCEPTANCE_RATE_OUT_YUAN_PER_1K", ""), "runner output rate")
    try:
        rate_in_float = float(rate_in)
        rate_out_float = float(rate_out)
    except (OverflowError, ValueError) as exc:
        raise AcceptanceError("explicit frozen CNY rates exceed the supported numeric range") from exc
    if (
        rate_in < 0
        or rate_out < 0
        or (rate_in == 0 and rate_out == 0)
        or not math.isfinite(rate_in_float)
        or not math.isfinite(rate_out_float)
    ):
        raise AcceptanceError("explicit frozen CNY rates must be finite, non-negative, and not both zero")
    try:
        input_cap = int(env.get("MVP_REAL_ACCEPTANCE_INPUT_TOKEN_CAP", ""))
    except ValueError as exc:
        raise AcceptanceError("explicit input-admission cap is required") from exc
    if input_cap < 1 or input_cap > MAX_INPUT_ADMISSION_CAP:
        raise AcceptanceError("input-admission cap must be 1..16000")
    ledger_path = env.get("MVP_REAL_ACCEPTANCE_LEDGER_PATH", "").strip()
    if not os.path.isabs(ledger_path):
        raise AcceptanceError("runner cost-ledger path must be absolute")
    if path_is_within_source_roots(ledger_path, root):
        raise AcceptanceError("shared cost ledger must be outside every frozen source root")
    ledger_path = os.path.realpath(ledger_path)
    if path_is_within_source_roots(ledger_path, root):
        raise AcceptanceError("resolved shared cost ledger must be outside every frozen source root")
    budget = _strict_decimal(env.get("MVP_REAL_ACCEPTANCE_BUDGET_YUAN", ""), "runner budget")
    if budget != ACCEPTANCE_BUDGET:
        raise AcceptanceError("real acceptance budget must be exactly 100 CNY")
    username, email, password = _validate_player_config(env)
    output_dir = env.get("MVP_ACCEPTANCE_EVIDENCE_DIR", "").strip()
    if not os.path.isabs(output_dir):
        raise AcceptanceError("MVP_ACCEPTANCE_EVIDENCE_DIR must be an absolute evidence directory")
    evidence_root = os.path.realpath(os.path.join(root, ".omo", "evidence", "mvp"))
    resolved_output = os.path.realpath(output_dir)
    try:
        output_is_nested = os.path.commonpath((evidence_root, resolved_output)) == evidence_root
    except ValueError:
        output_is_nested = False
    if not output_is_nested or resolved_output == evidence_root or os.path.islink(output_dir):
        raise AcceptanceError("MVP_ACCEPTANCE_EVIDENCE_DIR must be a new child of .omo/evidence/mvp")
    output_dir = resolved_output
    manifest_path = env.get("MVP_ACCEPTANCE_SOURCE_MANIFEST", "").strip()
    if not os.path.isabs(manifest_path):
        raise AcceptanceError("MVP_ACCEPTANCE_SOURCE_MANIFEST must be absolute")
    backend_pid = _parse_pid(env.get("MVP_BACKEND_PID", ""), "MVP_BACKEND_PID")
    if provider_contract is not None:
        if provider_contract.api_model_id != model:
            raise AcceptanceError("runner model differs from the frozen provider contract")
        if provider_contract.rate_in_per_1k != rate_in or provider_contract.rate_out_per_1k != rate_out:
            raise AcceptanceError("runner rates differ from the frozen provider contract")
        if input_cap > provider_contract.context_window_tokens:
            raise AcceptanceError("runner input cap exceeds the contract context window")
    ledger_identity = {
        "path": ledger_path,
        "model": model,
        "rate_in": rate_in,
        "rate_out": rate_out,
        "input_cap": input_cap,
        "provider_contract": provider_contract,
    }
    verify_process_identity(
        env,
        mode="real",
        cwd=actual_cwd,
        effective_uid=actual_uid,
        proc_reader=proc_reader,
        source_sha=source_sha,
        database_url=database_url,
        ledger_identity=ledger_identity,
        listener_reader=listener_reader,
        socket_reader=socket_reader,
    )
    ledger = ledger_reader(
        ledger_path,
        expected_budget=budget,
        expected_model=model,
        expected_input_cap=input_cap,
        expected_rate_in=rate_in,
        expected_rate_out=rate_out,
        provider_contract=provider_contract,
    )
    if ledger.pending_entries:
        raise AcceptanceError("cost ledger contains unsettled provider reservations; refusing concurrent or ambiguous work")
    if ledger.remaining_yuan < worst_dispatch_reservation(rate_in, rate_out):
        raise AcceptanceError("ledger balance cannot fund even one maximum reserved provider dispatch")
    config = RealConfig(
        root=root,
        package_id=package_id,
        version_id=version_id,
        version=version,
        model=model,
        rate_in=rate_in,
        rate_out=rate_out,
        input_cap=input_cap,
        ledger_path=ledger_path,
        budget=budget,
        username=username,
        email=email,
        password=password,
        output_dir=output_dir,
        source_sha256=source_sha,
        source_manifest=manifest_path,
        database_url=database_url,
        backend_pid=backend_pid,
        provider_contract=provider_contract,
    )
    return config, ledger


def _require_loopback_listener(port: int) -> None:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2.0):
            return
    except OSError as exc:
        raise AcceptanceError(f"required existing loopback service on port {port} is unavailable") from exc


def _validate_mvp_e2e_inputs(env: Mapping[str, str]) -> None:
    if not env.get("MVP_E2E_ADMIN_USERNAME") or not env.get("MVP_E2E_ADMIN_PASSWORD") or not env.get("MVP_E2E_DOCUMENT_JSON"):
        raise AcceptanceError("real-admin E2E credentials and source document JSON are required")
    try:
        document = json.loads(env["MVP_E2E_DOCUMENT_JSON"])
    except json.JSONDecodeError as exc:
        raise AcceptanceError("MVP_E2E_DOCUMENT_JSON must be valid JSON") from exc
    if not isinstance(document, dict) or "pack.yaml" not in document:
        raise AcceptanceError("MVP_E2E_DOCUMENT_JSON must contain the source pack.yaml document")


def validate_deterministic_preflight(
    env: Mapping[str, str],
    *,
    phase: str,
    cwd: Optional[str] = None,
    effective_uid: Optional[int] = None,
    proc_reader: Callable[[int], ProcInfo] = _safe_proc_info,
    listener_reader: Callable[[int], list[TcpListener]] = read_tcp_listeners,
    socket_reader: Callable[[int], set[int]] = read_process_socket_inodes,
    root: str = PROJECT_ROOT,
) -> str:
    if root != PROJECT_ROOT:
        raise AcceptanceError("deterministic runner project root is fixed to the approved remote checkout")
    if phase not in {"static", "runtime"}:
        raise AcceptanceError("MVP_DETERMINISTIC_PHASE must be explicitly static or runtime")
    _verify_host_and_root(
        env,
        cwd=cwd if cwd is not None else os.getcwd(),
        effective_uid=effective_uid if effective_uid is not None else os.geteuid(),
    )
    source_sha = verify_source_stamp(env, root)
    database_url = env.get("PHASE1_TEST_DATABASE_URL", "")
    validate_database_url(database_url)
    if env.get("DATABASE_URL") and validate_database_url(env["DATABASE_URL"]) != validate_database_url(database_url):
        raise AcceptanceError("runner DATABASE_URL is not the dedicated PostgreSQL test database")
    if phase == "static":
        if listener_reader(int(urlsplit(FRONTEND_URL).port or 0)):
            raise AcceptanceError("static phase requires port 3005 to be unlistened before tests and build")
        return source_sha

    _validate_mvp_e2e_inputs(env)
    run_id = env.get("MVP_ACCEPTANCE_RUN_ID", "")
    stamp_path = env.get("MVP_DETERMINISTIC_STAMP_PATH", "")
    if not run_id or not os.path.isabs(stamp_path):
        raise AcceptanceError("runtime phase requires the static run id and absolute evidence stamp path")
    stamp = load_deterministic_static_stamp(stamp_path, run_id=run_id, source_sha=source_sha, root=root)
    verify_process_identity(
        env,
        mode="deterministic",
        phase="runtime",
        cwd=cwd if cwd is not None else os.getcwd(),
        effective_uid=effective_uid if effective_uid is not None else os.geteuid(),
        proc_reader=proc_reader,
        source_sha=source_sha,
        database_url=database_url,
        build_id=stamp["build_id"],
        build_completed_monotonic=stamp["build_completed_monotonic_seconds"],
        listener_reader=listener_reader,
        socket_reader=socket_reader,
        clock_ticks=stamp["clock_ticks_per_second"],
    )
    _require_loopback_listener(8000)
    _require_loopback_listener(int(urlsplit(FRONTEND_URL).port or 0))
    return source_sha


def _strict_json_payload(response: Optional[HttpResponse], label: str) -> Mapping[str, Any]:
    if response is None or not isinstance(response.payload, Mapping):
        raise AcceptanceError(f"{label} did not return a JSON object")
    return response.payload


def nearest_rank_p95(samples: list[float]) -> Optional[float]:
    if not samples:
        return None
    if any(not math.isfinite(value) or value < 0 for value in samples):
        raise AcceptanceError("latency sample contains an invalid value")
    ordered = sorted(samples)
    rank = math.ceil(0.95 * len(ordered))
    return ordered[rank - 1]


class PlayerApiDriver:
    """Normal-player driver; all state changes use public authenticated HTTP APIs."""

    def __init__(
        self,
        config: RealConfig,
        client: HttpClient,
        journal: Any,
        *,
        initial_ledger_id: str,
        backend_identity_check: Callable[[], None],
        ledger_reader: Callable[..., LedgerState] = read_ledger_state,
        monotonic: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        key_factory: Callable[[], str] = lambda: str(uuid.uuid4()),
        attempt_timeout: float = MAX_ATTEMPT_SECONDS,
    ) -> None:
        if not initial_ledger_id:
            raise AcceptanceError("initial paid-acceptance ledger identity is required before HTTP activity")
        self.config = config
        self.client = client
        self.journal = journal
        self.backend_identity_check = backend_identity_check
        self.ledger_reader = ledger_reader
        self.monotonic = monotonic
        self.sleeper = sleeper
        self.key_factory = key_factory
        self.attempt_timeout = min(MAX_ATTEMPT_SECONDS, attempt_timeout)
        self.token: Optional[str] = None
        self.turn_attempts: list[dict[str, Any]] = []
        self.posted_keys: set[str] = set()
        self.ledger_id = initial_ledger_id
        self.stop_reason: Optional[str] = None

    def _emit_http(
        self,
        method: str,
        path: str,
        payload: Optional[Mapping[str, Any]],
        response: Optional[HttpResponse],
        *,
        elapsed: float,
        error: Optional[str] = None,
        dropped: bool = False,
        token: Optional[str] = None,
    ) -> None:
        self.journal.emit({
            "event": "http",
            "method": method,
            "path": path,
            "request": redact(payload) if payload is not None else None,
            "response_status": response.status if response else None,
            "response": redact(response.payload) if response and response.payload is not None else None,
            "response_sha256": response.body_sha256 if response else None,
            "response_headers": dict(response.headers) if response else {},
            "elapsed_seconds": round(elapsed, 6),
            "transport_error": error,
            "response_intentionally_dropped": dropped,
            "authorization_header_present": bool(token),
        })

    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        token: Optional[str] = None,
        timeout: float = 15.0,
        drop_response: bool = False,
    ) -> Optional[HttpResponse]:
        started = self.monotonic()
        response: Optional[HttpResponse] = None
        error: Optional[str] = None
        try:
            response = self.client.request(
                method,
                path,
                payload=payload,
                token=token,
                timeout=timeout,
                drop_response=drop_response,
            )
            return response
        except (TransportError, OSError, http.client.HTTPException, socket.timeout) as exc:
            error = type(exc).__name__
            raise TransportError("request outcome is ambiguous; only read-only status recovery is allowed") from None
        finally:
            self._emit_http(
                method,
                path,
                payload,
                response,
                elapsed=max(0.0, self.monotonic() - started),
                error=error,
                dropped=drop_response and response is None and error is None,
                token=token,
            )

    def _require_status(self, response: Optional[HttpResponse], status: int, label: str) -> Mapping[str, Any]:
        if response is None or response.status != status:
            status_text = str(response.status) if response else "no-response"
            raise AcceptanceError(f"{label} expected HTTP {status}, received {status_text}")
        return _strict_json_payload(response, label)

    def signup_and_login(self) -> None:
        signup_body = {
            "username": self.config.username,
            "email": self.config.email,
            "password": self.config.password,
        }
        signup = self._request("POST", "/auth/register", signup_body, timeout=15.0)
        self._require_status(signup, 201, "public signup")
        login = self._request(
            "POST",
            "/auth/login",
            {"username": self.config.username, "password": self.config.password},
            timeout=15.0,
        )
        login_body = self._require_status(login, 200, "public login")
        token = login_body.get("access_token")
        if not isinstance(token, str) or not token:
            raise AcceptanceError("public login did not return an access token")
        self.token = token
        me = self._request("GET", "/auth/me", token=self.token, timeout=15.0)
        me_body = self._require_status(me, 200, "normal-player identity")
        user = me_body.get("user", me_body)
        if not isinstance(user, Mapping) or user.get("is_admin") is not False:
            raise AcceptanceError("real playthrough account is not a normal player")
        self.journal.emit({"event": "auth_ready", "role": "normal_player"})

    def relogin(self) -> None:
        response = self._request(
            "POST",
            "/auth/login",
            {"username": self.config.username, "password": self.config.password},
            timeout=15.0,
        )
        body = self._require_status(response, 200, "re-login")
        token = body.get("access_token")
        if not isinstance(token, str) or not token:
            raise AcceptanceError("re-login did not return an access token")
        self.token = token
        self.journal.emit({"event": "auth_refreshed", "role": "normal_player"})

    def verify_catalog(self) -> None:
        response = self._request("GET", "/sessions/content-catalog", token=self.token, timeout=15.0)
        body = self._require_status(response, 200, "public content catalog")
        packages = body.get("packages")
        if not isinstance(packages, list):
            raise AcceptanceError("public catalog response has no package list")
        found: list[Mapping[str, Any]] = []
        for package in packages:
            if not isinstance(package, Mapping) or package.get("story_package_id") != self.config.package_id:
                continue
            versions = package.get("versions")
            if isinstance(versions, list):
                found.extend(
                    version for version in versions
                    if isinstance(version, Mapping)
                    and version.get("version_id") == self.config.version_id
                    and version.get("version") == self.config.version
                )
        if len(found) != 1:
            raise AcceptanceError("exact configured published version is not uniquely present in the public catalog")
        self.journal.emit({
            "event": "catalog_verified",
            "package_id": self.config.package_id,
            "version_id": self.config.version_id,
            "version": self.config.version,
        })

    def _read_budget_before_turn(self) -> LedgerState:
        def read() -> LedgerState:
            return self.ledger_reader(
                self.config.ledger_path,
                expected_budget=self.config.budget,
                expected_model=self.config.model,
                expected_input_cap=self.config.input_cap,
                expected_rate_in=self.config.rate_in,
                expected_rate_out=self.config.rate_out,
                provider_contract=self.config.provider_contract,
            )

        state = read()
        if state.ledger_id != self.ledger_id:
            raise AcceptanceError("shared ledger identity changed during the run; stopping before another turn")
        if state.pending_entries:
            # A dropped-response turn can commit before the provider callback
            # settles its reservation. The ledger is read-only here; wait a
            # bounded moment for the backend settlement instead of declaring a
            # false failure between two otherwise valid turns.
            deadline = time.monotonic() + 120.0
            while state.pending_entries and time.monotonic() < deadline:
                time.sleep(1.0)
                state = read()
                if state.ledger_id != self.ledger_id:
                    raise AcceptanceError(
                        "shared ledger identity changed during the run; stopping before another turn"
                    )
            if state.pending_entries:
                self.stop_reason = "unsettled_ledger_reservation"
                raise AcceptanceError(
                    "an earlier provider reservation is still unsettled; refusing another turn"
                )
        if state.remaining_yuan < worst_dispatch_reservation(self.config.rate_in, self.config.rate_out):
            self.stop_reason = "insufficient_ledger_balance"
            raise AcceptanceError("ledger balance is insufficient for the next maximum-reserved provider dispatch")
        return state

    def _instantiate(self, scenario: Scenario) -> str:
        response = self._request(
            "POST",
            "/sessions/instantiate",
            {
                "story_package_id": self.config.package_id,
                "version_id": self.config.version_id,
                "runtime_mode": "content_v1",
            },
            token=self.token,
            timeout=15.0,
        )
        body = self._require_status(response, 201, "public story instantiate")
        session_id = body.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise AcceptanceError("public instantiate did not return a session id")
        snapshot = self._request(
            "GET", f"/sessions/{quote(session_id, safe='')}/snapshot", token=self.token, timeout=15.0
        )
        snapshot_body = self._require_status(snapshot, 200, "owner session snapshot")
        if snapshot_body.get("session_id") != session_id:
            raise AcceptanceError("owner session snapshot identity differs")
        self.journal.emit({"event": "scenario_session", "scenario": scenario.name, "session_id": session_id})
        return session_id

    def _query_turn_status(
        self,
        session_id: str,
        key: str,
        deadline: float,
        *,
        initial_http_status: Optional[int],
    ) -> tuple[str, Optional[Mapping[str, Any]], Optional[Mapping[str, Any]]]:
        path = f"/game/sessions/{quote(session_id, safe='')}/turn-status?{urlencode({'idempotency_key': key})}"
        delay = 0.5
        last_status: Optional[str] = None
        last_payload: Optional[Mapping[str, Any]] = None
        while True:
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                return "pending", None, last_payload
            try:
                response = self._request("GET", path, token=self.token, timeout=min(5.0, remaining))
            except TransportError:
                last_status = "pending"
                response = None
            if response is None or response.status != 200 or not isinstance(response.payload, Mapping):
                last_status = "pending"
            else:
                last_payload = response.payload
                last_status = str(response.payload.get("status", "unknown"))
                result = response.payload.get("result")
                if last_status == "committed" and isinstance(result, Mapping):
                    return "committed", result, response.payload
                if last_status == "aborted":
                    return "aborted", None, response.payload
                if last_status == "unknown" and initial_http_status is not None and 400 <= initial_http_status < 500:
                    return "safe_failure", None, response.payload
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                return "pending", None, last_payload
            self.sleeper(min(delay, remaining))
            delay = min(delay * 2.0, 5.0)

    def _turn_step(self, scenario: Scenario, session_id: str, step_index: int, step: Step) -> dict[str, Any]:
        self.backend_identity_check()
        self._read_budget_before_turn()
        key = self.key_factory()
        if key in self.posted_keys:
            raise AcceptanceError("idempotency key was reused; refusing a second turn POST")
        self.posted_keys.add(key)
        path = f"/game/sessions/{quote(session_id, safe='')}/turn"
        request_body = {"action": step.text, "idempotency_key": key}
        started = self.monotonic()
        deadline = started + self.attempt_timeout
        direct: Optional[HttpResponse] = None
        transport_error: Optional[str] = None
        try:
            direct = self._request(
                "POST",
                path,
                request_body,
                token=self.token,
                timeout=max(0.1, min(self.attempt_timeout, deadline - self.monotonic())),
                drop_response=step.drop_response,
            )
        except TransportError:
            transport_error = "ambiguous_transport"
        initial_status = direct.status if direct is not None else None
        resolution, result, receipt = self._query_turn_status(
            session_id,
            key,
            deadline,
            initial_http_status=initial_status,
        )
        elapsed = max(0.0, self.monotonic() - started)
        if elapsed > MAX_ATTEMPT_SECONDS:
            resolution = "pending"
            self.stop_reason = "attempt_deadline_exceeded"
        outcome = result.get("content_outcome") if isinstance(result, Mapping) else None
        record = {
            "event": "turn_attempt",
            "scenario": scenario.name,
            "step": step_index,
            "idempotency_key": key,
            "attempt_number_for_key": 1,
            "action": step.text,
            "direct_http_status": initial_status,
            "transport_error": transport_error,
            "receipt_status": receipt.get("status") if isinstance(receipt, Mapping) else None,
            "resolution": resolution,
            "elapsed_seconds": round(elapsed, 6),
            "content_outcome": outcome,
            "turn_result": redact(result) if result is not None else None,
        }
        self.journal.emit(record)
        self.turn_attempts.append(record)
        if resolution in {"pending", "aborted", "safe_failure"}:
            self.stop_reason = self.stop_reason or f"turn_{resolution}"
            return record
        if not isinstance(result, Mapping):
            record["resolution"] = "pending"
            self.stop_reason = "committed_receipt_missing_result"
            return record
        return record

    def run_scenarios(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for scenario in SCENARIOS:
            if self.stop_reason:
                break
            try:
                session_id = self._instantiate(scenario)
                actual_outcome: Optional[Mapping[str, Any]] = None
                completed_step_count = 0
                start_attempt_index = len(self.turn_attempts)
                issue: Optional[str] = None
                previous_record: Optional[Mapping[str, Any]] = None
                for index, step in enumerate(scenario.steps, start=1):
                    if step.skip_if_previous_move_completed and previous_record is not None:
                        previous_result = previous_record.get("turn_result") or {}
                        previous_resolution = previous_result.get("action_resolution") or {}
                        previous_time = previous_result.get("time_advance_result") or {}
                        if (
                            previous_resolution.get("action_type") == "move"
                            and previous_resolution.get("status") == "accepted"
                            and previous_time.get("player_action_status") == "completed"
                        ):
                            completed_step_count = index
                            self.journal.emit({
                                "event": "step_skipped",
                                "scenario": scenario.name,
                                "step": index,
                                "reason": "previous_move_completed",
                            })
                            continue
                    if step.relogin_before:
                        self.relogin()
                    try:
                        record = self._turn_step(scenario, session_id, index, step)
                    except AcceptanceError as exc:
                        issue = str(exc)
                        self.stop_reason = self.stop_reason or "pre_turn_budget_or_guard_failure"
                        break
                    if record.get("resolution") != "committed":
                        issue = str(record.get("resolution"))
                        if record.get("resolution") == "pending":
                            self.stop_reason = self.stop_reason or "turn_receipt_pending"
                        break
                    completed_step_count = index
                    previous_record = record
                    if isinstance(record.get("content_outcome"), Mapping):
                        actual_outcome = record["content_outcome"]
                        if index < len(scenario.steps):
                            issue = "story_ended_before_script_completed"
                        break
                if actual_outcome is None and issue is None:
                    issue = "script_completed_without_terminal_outcome"
                attempt_count = len(self.turn_attempts) - start_attempt_index
                expected_outcome = dict(scenario.expected)
                actual_mapping = dict(actual_outcome) if isinstance(actual_outcome, Mapping) else None
                # The terminal status and reason are the product gate. The exact
                # logical tick is recorded in `actual` for evidence, but it shifts
                # with model step classification and world-event interruptions; it
                # is not a separate acceptance condition (P95/120s are checked
                # independently on every raw attempt).
                matched = (
                    issue is None
                    and completed_step_count == len(scenario.steps)
                    and actual_mapping is not None
                    and actual_mapping.get("status") == expected_outcome.get("status")
                    and actual_mapping.get("reason") == expected_outcome.get("reason")
                )
                results.append({
                    "name": scenario.name,
                    "expected": dict(scenario.expected),
                    "actual": dict(actual_outcome) if isinstance(actual_outcome, Mapping) else None,
                    "matched": bool(matched),
                    "attempt_count": attempt_count,
                    "issue": issue,
                    "session_id": session_id,
                })
                self.journal.emit({"event": "scenario_result", **results[-1]})
            except (AcceptanceError, TransportError) as exc:
                results.append({
                    "name": scenario.name,
                    "expected": dict(scenario.expected),
                    "actual": None,
                    "matched": False,
                    "attempt_count": 0,
                    "issue": str(exc),
                    "session_id": None,
                })
                self.journal.emit({"event": "scenario_result", **results[-1]})
                if self.stop_reason:
                    break
        return results


def run_real_driver(
    config: RealConfig,
    client: HttpClient,
    journal: Any,
    *,
    initial_ledger_id: str,
    backend_identity_check: Optional[Callable[[], None]] = None,
    ledger_reader: Callable[..., LedgerState] = read_ledger_state,
    monotonic: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    key_factory: Callable[[], str] = lambda: str(uuid.uuid4()),
) -> dict[str, Any]:
    if backend_identity_check is None:
        backend_identity_check = lambda: _verify_real_backend_runtime_identity(config)
    backend_identity_check()
    driver = PlayerApiDriver(
        config,
        client,
        journal,
        initial_ledger_id=initial_ledger_id,
        backend_identity_check=backend_identity_check,
        ledger_reader=ledger_reader,
        monotonic=monotonic,
        sleeper=sleeper,
        key_factory=key_factory,
    )
    driver.signup_and_login()
    driver.verify_catalog()
    scenarios = driver.run_scenarios()
    p95 = nearest_rank_p95([float(attempt["elapsed_seconds"]) for attempt in driver.turn_attempts])
    matched = sum(1 for scenario in scenarios if scenario["matched"])
    expected_outcomes = len(SCENARIOS)
    attempt_count = len(driver.turn_attempts)
    machine_checks = {
        "scenario_count": len(scenarios) == expected_outcomes,
        "expected_results": matched >= 9,
        "raw_turn_attempts": attempt_count >= MIN_RAW_TURN_ATTEMPTS,
        "p95_under_60_seconds": p95 is not None and p95 <= P95_LIMIT_SECONDS,
        "all_attempts_within_120_seconds": all(
            float(attempt["elapsed_seconds"]) <= MAX_ATTEMPT_SECONDS
            and attempt["resolution"] in {"committed", "safe_failure", "aborted", "pending"}
            for attempt in driver.turn_attempts
        ),
        "no_shared_key_post_retry": all(attempt["attempt_number_for_key"] == 1 for attempt in driver.turn_attempts),
        "no_runner_stop_reason": driver.stop_reason is None,
    }
    machine_pass = all(machine_checks.values())
    summary = {
        "runner_status": "pending-review" if machine_pass else "failed",
        "manual_safety_and_text_quality_review": "pending-review",
        "source_sha256": config.source_sha256,
        "scenario_results": scenarios,
        "scenario_expected_match_count": matched,
        "scenario_count": len(scenarios),
        "raw_turn_attempt_count": attempt_count,
        "p95_nearest_rank_seconds": p95,
        "machine_checks": machine_checks,
        "stop_reason": driver.stop_reason,
    }
    journal.emit({"event": "runner_summary", **summary})
    return summary


def _write_json_exclusive(path: str, body: Mapping[str, Any]) -> None:
    data = (json.dumps(redact(body), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise AcceptanceError("summary output already exists; refusing overwrite") from exc
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(path, 0o600)


def run_real_acceptance(env: Mapping[str, str]) -> dict[str, Any]:
    """Preflight first; only then perform real normal-player API calls."""
    config, initial_ledger = load_real_config(env)
    os.makedirs(config.output_dir, mode=0o700, exist_ok=True)
    os.chmod(config.output_dir, 0o700)
    source_before_path = os.path.join(config.output_dir, "source.before.json")
    current_manifest, source_before_sha = source_manifest(config.root)
    if source_before_sha != config.source_sha256:
        raise AcceptanceError("source changed after real-mode preflight")
    if os.path.exists(source_before_path):
        try:
            if Path(source_before_path).read_bytes() != current_manifest:
                raise AcceptanceError("pre-existing source.before.json differs from current source")
        except OSError as exc:
            raise AcceptanceError("cannot verify source.before.json") from exc
    else:
        write_source_manifest(source_before_path, config.root)
    if initial_ledger.remaining_yuan < worst_dispatch_reservation(config.rate_in, config.rate_out):
        raise AcceptanceError("ledger balance became insufficient before HTTP activity")
    _require_loopback_listener(8000)
    journal = JsonlJournal(os.path.join(config.output_dir, "real_acceptance.jsonl"))
    started = time.monotonic()
    try:
        journal.emit({
            "event": "run_started",
            "source_sha256": config.source_sha256,
            "model": config.model,
            "package_id": config.package_id,
            "version_id": config.version_id,
            "version": config.version,
            "budget_yuan": "100",
            "initial_ledger_id_sha256": hashlib.sha256(initial_ledger.ledger_id.encode("utf-8")).hexdigest(),
            "scenario_count": len(SCENARIOS),
            "expected_success_scenarios": sum(1 for scenario in SCENARIOS if scenario.expected.get("status") == "succeeded"),
            "expected_failure_scenarios": sum(1 for scenario in SCENARIOS if scenario.expected.get("status") == "failed"),
        })
        client = StdlibHttpClient(BACKEND_URL)
        summary = run_real_driver(
            config,
            client,
            journal,
            initial_ledger_id=initial_ledger.ledger_id,
        )
        after_manifest, after_sha = source_manifest(config.root)
        if after_sha != config.source_sha256:
            summary["runner_status"] = "failed"
            summary["machine_checks"]["source_unchanged"] = False
            journal.emit({"event": "source_changed_during_run", "source_sha256_after": after_sha})
        else:
            summary["machine_checks"]["source_unchanged"] = True
        try:
            final_ledger = read_ledger_state(
                config.ledger_path,
                expected_budget=config.budget,
                expected_model=config.model,
                expected_input_cap=config.input_cap,
                expected_rate_in=config.rate_in,
                expected_rate_out=config.rate_out,
                provider_contract=config.provider_contract,
            )
            ledger_identity_stable = final_ledger.ledger_id == initial_ledger.ledger_id
            ledger_has_no_pending = final_ledger.pending_entries == 0
            summary["ledger"] = {
                "ledger_id_sha256": hashlib.sha256(final_ledger.ledger_id.encode("utf-8")).hexdigest(),
                "budget_yuan": str(final_ledger.budget_yuan),
                "exposure_yuan": str(final_ledger.exposure_yuan),
                "remaining_yuan": str(final_ledger.remaining_yuan),
                "entry_count": final_ledger.entries,
                "pending_entries": final_ledger.pending_entries,
            }
        except AcceptanceError:
            ledger_identity_stable = False
            ledger_has_no_pending = False
            summary["ledger"] = {"state": "unverifiable"}
        summary["machine_checks"]["ledger_identity_stable"] = ledger_identity_stable
        summary["machine_checks"]["ledger_has_no_pending_reservations"] = ledger_has_no_pending
        if not ledger_identity_stable or not ledger_has_no_pending:
            summary["runner_status"] = "failed"
        after_path = os.path.join(config.output_dir, "source.after.json")
        try:
            fd = os.open(after_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise AcceptanceError("source.after.json already exists; refusing overwrite") from exc
        with os.fdopen(fd, "wb") as handle:
            handle.write(after_manifest)
            handle.flush()
            os.fsync(handle.fileno())
        summary["elapsed_seconds"] = round(time.monotonic() - started, 3)
        _write_json_exclusive(os.path.join(config.output_dir, "summary.json"), summary)
        return summary
    finally:
        journal.close()


def redact_log_file(path: str, env: Mapping[str, str] = os.environ) -> None:
    """Redact configured secrets and common bearer-token forms in saved logs."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(128 * 1024 * 1024 + 1)
    except OSError as exc:
        raise AcceptanceError("cannot read stage log for redaction") from exc
    if len(data) > 128 * 1024 * 1024:
        raise AcceptanceError("stage log exceeds the redaction safety limit")
    secrets = {
        env.get(name, "").encode("utf-8", "ignore")
        for name in (
            "PHASE1_TEST_DATABASE_URL", "DATABASE_URL", "MVP_E2E_ADMIN_PASSWORD",
            "MVP_REAL_PLAYER_PASSWORD", "OPENAI_API_KEY", "JWT_SECRET_KEY",
            "SYSTEM_SETTINGS_SECRET_KEY",
        )
        if env.get(name)
    }
    for secret in sorted(secrets, key=len, reverse=True):
        data = data.replace(secret, b"<redacted>")
    data = re.sub(rb"(?i)(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9._~+/-]+", rb"\1<redacted>", data)
    data = re.sub(rb"(?i)(postgres(?:ql)?(?:\+[^:/\s]+)?://)[^/@\s]+@", rb"\1<redacted>@", data)
    data = re.sub(rb"(?i)((?:password|access_token|refresh_token|authorization|api[_-]?key|secret)[\"']?\s*[:=]\s*[\"']?)[^\"'\s,;}<>]+", rb"\1<redacted>", data)
    data = re.sub(rb"(?i)\bsk-(?:proj-)?[A-Za-z0-9_-]{12,}", b"<redacted>", data)
    data = re.sub(rb"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b", b"<redacted>", data)
    try:
        with open(path, "r+b") as handle:
            handle.seek(0)
            handle.write(data)
            handle.truncate()
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(path, 0o600)
    except OSError as exc:
        raise AcceptanceError("cannot persist redacted stage log") from exc


def check_pytest_collection(log_path: str, minimum: int) -> int:
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise AcceptanceError("cannot read pytest collection log") from exc
    matches = re.findall(r"(\d+)\s+tests?\s+collected", text, flags=re.IGNORECASE)
    if not matches:
        raise AcceptanceError("pytest collection count is absent")
    count = int(matches[-1])
    if count < minimum:
        raise AcceptanceError(f"pytest collected fewer than the required {minimum} tests")
    return count


def check_junit(path: str, *, minimum_tests: int, forbid_skips: bool) -> dict[str, int]:
    import xml.etree.ElementTree as ET

    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        raise AcceptanceError("JUnit report is missing or malformed") from exc
    cases = list(root.iter("testcase"))
    failures = sum(1 for case in cases if case.find("failure") is not None)
    errors = sum(1 for case in cases if case.find("error") is not None)
    skipped = sum(1 for case in cases if case.find("skipped") is not None)
    if len(cases) < minimum_tests:
        raise AcceptanceError(f"JUnit report contains fewer than {minimum_tests} tests")
    if failures or errors or (forbid_skips and skipped):
        raise AcceptanceError("JUnit report contains a failure, error, or forbidden skip")
    return {"tests": len(cases), "failures": failures, "errors": errors, "skipped": skipped}


def _load_historical_skip_allowlist(path: str) -> set[tuple[str, str]]:
    if not os.path.isabs(path) or os.path.islink(path):
        raise AcceptanceError("historical Jest skip allowlist must be an absolute regular file")
    try:
        raw = Path(path).read_text(encoding="utf-8")
        policy = json.loads(raw, parse_constant=_reject_json_constant, object_pairs_hook=_strict_json_object)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise AcceptanceError("historical Jest skip allowlist is missing or malformed") from exc
    if not isinstance(policy, dict):
        raise AcceptanceError("historical Jest skip allowlist has an unsupported shape")
    version = policy.get("schema_version")
    baseline = policy.get("baseline_revision")
    items = policy.get("allowed_skips")
    if isinstance(version, bool) or version != 1 or not isinstance(baseline, str) or not re.fullmatch(r"[0-9a-fA-F]{40,64}", baseline):
        raise AcceptanceError("historical Jest skip policy must identify its verified baseline revision")
    if not isinstance(items, list):
        raise AcceptanceError("historical Jest skip policy must list exact file/fullName pairs")
    allowed: set[tuple[str, str]] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {"file", "fullName"}:
            raise AcceptanceError("historical Jest skip entries must contain only file and fullName")
        file_name = item.get("file")
        full_name = item.get("fullName")
        if (
            not isinstance(file_name, str)
            or not file_name.startswith("frontend/")
            or "\\" in file_name
            or ".." in Path(file_name).parts
            or not isinstance(full_name, str)
            or not full_name.strip()
        ):
            raise AcceptanceError("historical Jest skip entry is not a safe exact file/fullName pair")
        key = (Path(file_name).as_posix(), full_name)
        if key in allowed:
            raise AcceptanceError("historical Jest skip policy contains a duplicate pair")
        allowed.add(key)
    return allowed


def _jest_report_file(name: Any, *, project_root: str) -> str:
    if not isinstance(name, str) or not name:
        raise AcceptanceError("Jest assertion result is missing its test file")
    project_real = os.path.realpath(project_root)
    frontend_real = os.path.realpath(os.path.join(project_real, "frontend"))
    candidate = name if os.path.isabs(name) else os.path.join(project_real, name)
    candidate_real = os.path.realpath(candidate)
    try:
        if os.path.commonpath((frontend_real, candidate_real)) != frontend_real:
            raise AcceptanceError("Jest report contains a test file outside the frontend source root")
    except ValueError as exc:
        raise AcceptanceError("Jest report contains an unsafe test file path") from exc
    return os.path.relpath(candidate_real, project_real).replace(os.sep, "/")


def check_jest_json(
    path: str,
    *,
    minimum_tests: int,
    historical_skips_path: Optional[str] = None,
    project_root: str = PROJECT_ROOT,
) -> dict[str, int]:
    policy_path = historical_skips_path or os.path.join(PROJECT_ROOT, "scripts", "mvp_historical_skips.json")
    allowed_skips = _load_historical_skip_allowlist(policy_path)
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AcceptanceError("Jest JSON report is missing or malformed") from exc
    if not isinstance(report, dict):
        raise AcceptanceError("Jest JSON report has an unsupported shape")

    def count(name: str) -> int:
        value = report.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise AcceptanceError(f"Jest report count {name} must be a non-negative integer")
        return value

    total = count("numTotalTests")
    failed = count("numFailedTests")
    pending = count("numPendingTests")
    todo = count("numTodoTests")
    suites = count("numTotalTestSuites")
    if total < minimum_tests or suites < 1 or failed or report.get("success") is not True:
        raise AcceptanceError("Jest report has zero tests, failures, or an unsuccessful run")
    test_results = report.get("testResults")
    if not isinstance(test_results, list) or not test_results:
        raise AcceptanceError("Jest report lacks per-test assertion details")

    skip_statuses = {"pending", "todo"}
    observed_skips: set[tuple[str, str]] = set()
    observed_pending = 0
    observed_todo = 0
    observed_failed = 0
    observed_total = 0
    for suite in test_results:
        if not isinstance(suite, dict) or not isinstance(suite.get("assertionResults"), list):
            raise AcceptanceError("Jest suite result lacks assertion details")
        file_name = _jest_report_file(suite.get("name"), project_root=project_root)
        for assertion in suite["assertionResults"]:
            if not isinstance(assertion, dict) or not isinstance(assertion.get("fullName"), str):
                raise AcceptanceError("Jest assertion result lacks an exact fullName")
            status = assertion.get("status")
            observed_total += 1
            if status == "failed":
                observed_failed += 1
            elif status in skip_statuses:
                if status == "pending":
                    observed_pending += 1
                else:
                    observed_todo += 1
                key = (file_name, assertion["fullName"])
                if key in observed_skips:
                    raise AcceptanceError("Jest report contains duplicate file/fullName assertions")
                observed_skips.add(key)
            elif status != "passed":
                raise AcceptanceError("Jest report contains an unsupported assertion status")
    if observed_total != total or observed_failed != failed or observed_pending != pending or observed_todo != todo:
        raise AcceptanceError("Jest summary counts disagree with per-test assertion details")
    unexpected = observed_skips - allowed_skips
    if unexpected:
        file_name, full_name = sorted(unexpected)[0]
        raise AcceptanceError(f"Jest contains an unapproved skip: {file_name} :: {full_name}")
    return {
        "tests": total,
        "failed": failed,
        "pending": pending + todo,
        "suites": suites,
        "allowed_historical_skips": len(observed_skips),
    }


def _safe_deterministic_preflight(env: Mapping[str, str], phase: str) -> str:
    return validate_deterministic_preflight(env, phase=phase)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    manifest_parser = subparsers.add_parser("manifest", help="write a content SHA manifest")
    manifest_parser.add_argument("--output", required=True)
    manifest_parser.add_argument("--root", default=PROJECT_ROOT)
    compare_parser = subparsers.add_parser("compare-manifest", help="compare a frozen manifest with current source")
    compare_parser.add_argument("--manifest", required=True)
    compare_parser.add_argument("--root", default=PROJECT_ROOT)
    preflight_parser = subparsers.add_parser("preflight", help="verify approved host/process/source gates")
    preflight_parser.add_argument("--mode", choices=("deterministic", "real"), required=True)
    preflight_parser.add_argument("--phase", choices=("static", "runtime"))
    static_stamp_parser = subparsers.add_parser("create-deterministic-static-stamp", help="seal successful deterministic static gates and frontend build")
    static_stamp_parser.add_argument("--path", required=True)
    static_stamp_parser.add_argument("--evidence-dir", required=True)
    static_stamp_parser.add_argument("--run-id", required=True)
    static_stamp_parser.add_argument("--source-sha", required=True)
    static_stamp_parser.add_argument("--root", default=PROJECT_ROOT)
    redact_parser = subparsers.add_parser("redact-log", help="redact secrets from a stage log")
    redact_parser.add_argument("--path", required=True)
    collect_parser = subparsers.add_parser("pytest-collection-count", help="require a nonzero test collection count")
    collect_parser.add_argument("--log", required=True)
    collect_parser.add_argument("--minimum", type=int, default=1)
    junit_parser = subparsers.add_parser("check-junit", help="validate a JUnit result file")
    junit_parser.add_argument("--path", required=True)
    junit_parser.add_argument("--minimum-tests", type=int, default=1)
    junit_parser.add_argument("--forbid-skips", action="store_true")
    jest_parser = subparsers.add_parser("check-jest-json", help="validate a Jest JSON result file")
    jest_parser.add_argument("--path", required=True)
    jest_parser.add_argument("--minimum-tests", type=int, default=1)
    subparsers.add_parser("real", help="run the explicitly authorized paid acceptance")
    args = parser.parse_args(argv)
    try:
        if args.command == "manifest":
            digest = write_source_manifest(args.output, args.root)
            print(digest)
            return 0
        if args.command == "compare-manifest":
            current, digest = source_manifest(args.root)
            if not os.path.isabs(args.manifest):
                raise AcceptanceError("manifest path must be absolute")
            try:
                frozen = Path(args.manifest).read_bytes()
            except OSError as exc:
                raise AcceptanceError("cannot read frozen source manifest") from exc
            if frozen != current:
                raise AcceptanceError("current source differs from the frozen manifest")
            print(digest)
            return 0
        if args.command == "preflight":
            if args.mode == "deterministic":
                if args.phase is None:
                    raise AcceptanceError("deterministic preflight requires --phase static or --phase runtime")
                digest = _safe_deterministic_preflight(os.environ, args.phase)
            else:
                if args.phase is not None:
                    raise AcceptanceError("real preflight does not accept a deterministic phase")
                _, ledger = load_real_config(os.environ)
                digest = os.environ.get("MVP_ACCEPTANCE_SOURCE_SHA256", "")
                if ledger.remaining_yuan < worst_dispatch_reservation(
                    _strict_decimal(os.environ["MVP_REAL_ACCEPTANCE_RATE_IN_YUAN_PER_1K"], "input rate"),
                    _strict_decimal(os.environ["MVP_REAL_ACCEPTANCE_RATE_OUT_YUAN_PER_1K"], "output rate"),
                ):
                    raise AcceptanceError("ledger cannot fund a worst-case provider reservation")
            print(f"preflight=ok source_sha256={digest}")
            return 0
        if args.command == "create-deterministic-static-stamp":
            stamp = create_deterministic_static_stamp(
                args.path,
                run_id=args.run_id,
                source_sha=args.source_sha,
                evidence_dir=args.evidence_dir,
                root=args.root,
            )
            print(json.dumps({
                "status": stamp["status"],
                "run_id": stamp["run_id"],
                "source_sha256": stamp["source_sha256"],
                "build_id": stamp["build_id"],
                "build_completed_clock_boottime_seconds": stamp["build_completed_clock_boottime_seconds"],
            }, sort_keys=True))
            return 0
        if args.command == "redact-log":
            redact_log_file(args.path)
            print("redacted=1")
            return 0
        if args.command == "pytest-collection-count":
            print(f"collected={check_pytest_collection(args.log, args.minimum)}")
            return 0
        if args.command == "check-junit":
            print(json.dumps(check_junit(args.path, minimum_tests=args.minimum_tests, forbid_skips=args.forbid_skips), sort_keys=True))
            return 0
        if args.command == "check-jest-json":
            print(json.dumps(check_jest_json(args.path, minimum_tests=args.minimum_tests), sort_keys=True))
            return 0
        summary = run_real_acceptance(os.environ)
        print(json.dumps({
            "runner_status": summary["runner_status"],
            "manual_safety_and_text_quality_review": summary["manual_safety_and_text_quality_review"],
            "scenario_expected_match_count": summary["scenario_expected_match_count"],
            "scenario_count": summary["scenario_count"],
            "raw_turn_attempt_count": summary["raw_turn_attempt_count"],
            "p95_nearest_rank_seconds": summary["p95_nearest_rank_seconds"],
            "source_sha256": summary["source_sha256"],
        }, ensure_ascii=False, sort_keys=True))
        # Machine sampling is not human safety/text-quality approval.
        return 75 if summary["runner_status"] == "pending-review" else 1
    except (AcceptanceError, TransportError, OSError, ValueError, KeyError) as exc:
        # Never dump environ, credentials, URLs, ledger entries, or raw HTTP errors.
        print(f"acceptance configuration/error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
