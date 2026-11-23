"""Unit checks for the fail-closed MVP acceptance driver (mock transport only).

These tests never import the FastAPI application and never make HTTP/model calls.
"""
from __future__ import annotations

import decimal
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUNNER_PATH = PROJECT_ROOT / "scripts" / "run_mvp_real_acceptance.py"
RUNNER_SHELL_PATH = PROJECT_ROOT / "scripts" / "run_mvp_acceptance.sh"
_spec = importlib.util.spec_from_file_location("mvp_real_acceptance_runner", RUNNER_PATH)
assert _spec is not None and _spec.loader is not None
runner = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = runner
_spec.loader.exec_module(runner)


class MemoryJournal:
    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(dict(event))


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def monotonic(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


class MockPublicApi:
    """Small in-memory HTTP stub for public auth/session/turn-status paths."""

    def __init__(
        self,
        *,
        lose_first_turn_response=False,
        premature_outcome_scenarios=(),
        outcome_overrides=None,
    ):
        self.calls = []
        self.sessions = {}
        self.posted_keys = []
        self.status_reads = {}
        self.lose_first_turn_response = lose_first_turn_response
        self.premature_outcome_scenarios = set(premature_outcome_scenarios)
        self.outcome_overrides = dict(outcome_overrides or {})

    @staticmethod
    def response(status, payload):
        raw = json.dumps(payload, sort_keys=True).encode("utf-8")
        return runner.HttpResponse(status, {"content-type": "application/json"}, payload, hashlib.sha256(raw).hexdigest())

    def request(self, method, path, *, payload=None, token=None, timeout=15.0, drop_response=False):
        self.calls.append((method, path, payload, token, drop_response))
        if method == "POST" and path == "/auth/register":
            return self.response(201, {"user": {"is_admin": False}})
        if method == "POST" and path == "/auth/login":
            return self.response(200, {"access_token": "mock-token", "user": {"is_admin": False}})
        if method == "GET" and path == "/auth/me":
            return self.response(200, {"id": "player-1", "username": "mvp-player", "is_admin": False})
        if method == "GET" and path == "/sessions/content-catalog":
            return self.response(200, {"packages": [{
                "story_package_id": "qingyun_trial_mvp",
                "versions": [{"version_id": "version-1", "version": "1.0.0"}],
            }]})
        if method == "POST" and path == "/sessions/instantiate":
            session_id = f"session-{len(self.sessions) + 1}"
            scenario = runner.SCENARIOS[len(self.sessions)]
            self.sessions[session_id] = {"scenario": scenario, "turns": 0}
            return self.response(201, {"session_id": session_id})
        if method == "GET" and path.endswith("/snapshot"):
            session_id = path.split("/")[-2]
            return self.response(200, {"session_id": session_id})
        if method == "POST" and path.endswith("/turn"):
            session_id = path.split("/")[-2]
            key = payload["idempotency_key"]
            self.posted_keys.append(key)
            self.sessions[session_id]["turns"] += 1
            if self.lose_first_turn_response and len(self.posted_keys) == 1:
                raise runner.TransportError("mock response loss")
            if drop_response:
                return None
            return self.response(200, {"idempotency_key": key})
        if method == "GET" and "/turn-status?" in path:
            parsed = urlsplit(path)
            session_id = parsed.path.split("/")[-2]
            key = parse_qs(parsed.query)["idempotency_key"][0]
            key_reads = self.status_reads.get(key, 0) + 1
            self.status_reads[key] = key_reads
            state = self.sessions[session_id]
            scenario = state["scenario"]
            if self.lose_first_turn_response and key_reads == 1:
                return self.response(200, {"status": "unknown", "result": None})
            turns = state["turns"]
            final = turns >= len(scenario.steps)
            premature = scenario.name in self.premature_outcome_scenarios and turns >= 1
            outcome = self.outcome_overrides.get(scenario.name, dict(scenario.expected))
            result = {"content_outcome": dict(outcome) if final or premature else None}
            return self.response(200, {
                "session_id": session_id,
                "idempotency_key": key,
                "status": "committed",
                "result": result,
            })
        raise AssertionError(f"unexpected mocked endpoint: {method} {path}")


def make_real_config():
    return runner.RealConfig(
        root=runner.PROJECT_ROOT,
        package_id="qingyun_trial_mvp",
        version_id="version-1",
        version="1.0.0",
        model=runner.ACCEPTANCE_MODEL,
        rate_in=decimal.Decimal("0.01"),
        rate_out=decimal.Decimal("0.02"),
        input_cap=16000,
        ledger_path="/var/lib/mvp-acceptance/cost-ledger.json",
        budget=decimal.Decimal("100"),
        username="mvp-player",
        email="mvp-player@example.test",
        password="not-a-real-secret",
        output_dir="/tmp/mvp-acceptance-evidence",
        source_sha256="a" * 64,
        source_manifest="/tmp/mvp-source.json",
        database_url="postgresql+psycopg2://test:fake@127.0.0.1:55432/mvp_test",
        backend_pid=1234,
    )


def fake_ledger_reader(*_args, **_kwargs):
    return runner.LedgerState(
        ledger_id="stable-ledger",
        budget_yuan=decimal.Decimal("100"),
        exposure_yuan=decimal.Decimal("0"),
        remaining_yuan=decimal.Decimal("100"),
        blocked=False,
        entries=0,
        pending_entries=0,
        authorization=None,
    )


def test_driver_refuses_to_post_while_a_ledger_reservation_is_unsettled():
    config = make_real_config()
    client = MockPublicApi()
    journal = MemoryJournal()

    def pending_ledger_reader(*_args, **_kwargs):
        state = fake_ledger_reader()
        return runner.LedgerState(
            ledger_id=state.ledger_id,
            budget_yuan=state.budget_yuan,
            exposure_yuan=state.exposure_yuan,
            remaining_yuan=state.remaining_yuan,
            blocked=False,
            entries=1,
            pending_entries=1,
            authorization=None,
        )

    driver = runner.PlayerApiDriver(
        config,
        client,
        journal,
        initial_ledger_id="stable-ledger",
        backend_identity_check=lambda: None,
        ledger_reader=pending_ledger_reader,
    )
    with pytest.raises(runner.AcceptanceError, match="still unsettled"):
        driver._read_budget_before_turn()
    assert client.calls == []


def test_frozen_inventory_has_five_success_and_five_failure_scripts():
    assert len(runner.SCENARIOS) == 10
    assert sum(item.expected["status"] == "succeeded" for item in runner.SCENARIOS) == 5
    assert sum(item.expected["status"] == "failed" for item in runner.SCENARIOS) == 5
    assert sum(len(item.steps) for item in runner.SCENARIOS) >= runner.MIN_RAW_TURN_ATTEMPTS


def test_nearest_rank_p95_uses_ceil_of_ninety_five_percent():
    assert runner.nearest_rank_p95([float(value) for value in range(1, 31)]) == 29.0
    assert runner.nearest_rank_p95([float(value) for value in range(1, 101)]) == 95.0
    assert runner.nearest_rank_p95([]) is None


def test_real_mode_missing_authorization_fails_before_transport(monkeypatch):
    constructed = []
    monkeypatch.setattr(runner, "StdlibHttpClient", lambda *_args, **_kwargs: constructed.append(True))
    with pytest.raises(runner.AcceptanceError, match="MVP_REAL_ACCEPTANCE_AUTHORIZED"):
        runner.run_real_acceptance({})
    assert constructed == []


def test_http_allowlist_contains_only_public_player_paths():
    assert runner.is_allowed_player_api_request("POST", "/auth/register")
    assert runner.is_allowed_player_api_request("GET", "/game/sessions/s-1/turn-status?idempotency_key=key-1")
    assert runner.is_allowed_player_api_request("POST", "/game/sessions/s-1/turn")
    assert not runner.is_allowed_player_api_request("POST", "/debug/turn")
    assert not runner.is_allowed_player_api_request("POST", "/admin/content-drafts")
    assert not runner.is_allowed_player_api_request("POST", "/game/sessions/s-1/turn?retry=1")


def test_database_gate_accepts_only_local_psycopg_test_database():
    url = "postgresql+psycopg2://test_user:secret@127.0.0.1:55432/phase1_mvp_test"
    assert runner.validate_database_url(url) == ("127.0.0.1", 55432, "phase1_mvp_test")
    derived = "postgresql+psycopg2://test_user:secret@127.0.0.1:55432/mvp_e2e_test_0123456789abcdef0123456789abcdef"
    assert runner.validate_database_url(derived) == (
        "127.0.0.1", 55432, "mvp_e2e_test_0123456789abcdef0123456789abcdef"
    )
    for invalid in (
        "sqlite:///tmp/app.db",
        "postgresql+psycopg2://test:secret@127.0.0.1:5432/mvp_test",
        "postgresql+psycopg2://test:secret@127.0.0.1:55432/production",
        "postgresql+psycopg2://test:secret@127.0.0.1:55432/mvp_e2e_test;drop",
    ):
        with pytest.raises(runner.AcceptanceError):
            runner.validate_database_url(invalid)


def _shell_function_body(script: str, name: str) -> str:
    start_marker = f"{name}() {{"
    start = script.index(start_marker) + len(start_marker)
    end = script.index("\n}", start)
    return script[start:end]


def test_acceptance_backend_stages_prevent_dotenv_secret_backfill():
    script = RUNNER_SHELL_PATH.read_text(encoding="utf-8")
    shared = _shell_function_body(script, "configure_isolated_backend_test_env")
    for required in (
        "export OPENAI_API_KEY=''",
        "export COST_LEDGER_ACCEPTANCE_MODE=0",
        "export COST_LEDGER_PATH=''",
        "export OPENAI_BASE_URL=''",
        "export LLM_BASE_URL=''",
        "export LLM_PROVIDER_MODE=auto",
        "export LLM_INPUT_INTENT_PROVIDER_MODE=auto",
        "export LLM_WORLD_PROVIDER_MODE=auto",
        "export LLM_SCENE_PROVIDER_MODE=auto",
        "export LLM_NPC_PROVIDER_MODE=auto",
        "export LLM_NARRATION_PROVIDER_MODE=auto",
    ):
        assert required in shared
    assert "PROVIDER_MODE=mock" not in shared
    assert "unset OPENAI_API_KEY" not in script
    assert "unset COST_LEDGER_" not in script

    for stage in ("run_backend_sqlite", "run_backend_sqlite_suite"):
        body = _shell_function_body(script, stage)
        assert "configure_isolated_backend_test_env" in body
        assert "export DATABASE_URL='sqlite:///:memory:'" in body
        assert "export PHASE1_TEST_DATABASE_URL=''" in body
        assert "export PHASE1_REQUIRE_POSTGRES=0" in body

    for stage in ("run_pg_migration", "run_pg_collect", "run_pg_gate"):
        body = _shell_function_body(script, stage)
        assert "configure_isolated_backend_test_env" in body
        assert "export PHASE1_TEST_DATABASE_URL=\"${PHASE1_TEST_DATABASE_URL:?validated PostgreSQL test DSN is required}\"" in body
        assert "export PHASE1_REQUIRE_POSTGRES=1" in body
        assert "export DATABASE_URL=\"$PHASE1_TEST_DATABASE_URL\"" in body


def test_deterministic_static_phase_needs_no_service_pids_and_rejects_port_3005_listener():
    env = {
        "MVP_ACCEPTANCE_HOST_CONFIRM": runner.APPROVED_HOST,
        "MVP_ACCEPTANCE_SSH_TARGET": runner.APPROVED_SSH_TARGET,
    }
    result = runner.verify_process_identity(
        env,
        mode="deterministic",
        phase="static",
        cwd=runner.PROJECT_ROOT,
        effective_uid=0,
        source_sha="a" * 64,
        listener_reader=lambda _port: [],
    )
    assert result == (None, None)
    with pytest.raises(runner.AcceptanceError, match="port 3005"):
        runner.verify_process_identity(
            env,
            mode="deterministic",
            phase="static",
            cwd=runner.PROJECT_ROOT,
            effective_uid=0,
            source_sha="a" * 64,
            listener_reader=lambda port: [runner.TcpListener(runner.socket.AF_INET, "127.0.0.1", port, 2345)],
        )


def test_static_stamp_is_await_runtime_and_binds_every_gate():
    stamp = {
        "schema_version": 1,
        "phase": "static",
        "status": "await-runtime",
        "run_id": "mock-run",
        "source_sha256": "a" * 64,
        "build_id": "static-build-123",
        "build_completed_clock_boottime_seconds": 100.0,
        "build_completed_monotonic_seconds": 100.0,
        "clock_ticks_per_second": 100,
        "static_gate_results": {
            name: {"exit_code": 0, "status": "passed", "log_sha256": "b" * 64}
            for name in runner.STATIC_GATE_NAMES
        },
    }
    result = runner.validate_deterministic_static_stamp_payload(
        stamp,
        run_id="mock-run",
        source_sha="a" * 64,
        current_build_id="static-build-123",
        clock_ticks=100,
        now_boottime=101.0,
        now_monotonic=101.0,
    )
    assert result["status"] == "await-runtime"
    no_longer_pending = dict(stamp, status="passed")
    with pytest.raises(runner.AcceptanceError, match="does not match"):
        runner.validate_deterministic_static_stamp_payload(
            no_longer_pending,
            run_id="mock-run",
            source_sha="a" * 64,
            current_build_id="static-build-123",
            clock_ticks=100,
            now_boottime=101.0,
            now_monotonic=101.0,
        )
    incomplete = dict(stamp, static_gate_results=dict(stamp["static_gate_results"]))
    incomplete["static_gate_results"].pop(runner.STATIC_GATE_NAMES[0])
    with pytest.raises(runner.AcceptanceError, match="every required gate"):
        runner.validate_deterministic_static_stamp_payload(
            incomplete,
            run_id="mock-run",
            source_sha="a" * 64,
            current_build_id="static-build-123",
            clock_ticks=100,
            now_boottime=101.0,
            now_monotonic=101.0,
        )


def _mock_deterministic_runtime_identity(socket_inode=4242, *, frontend_start_ticks=10010):
    source_sha = "a" * 64
    build_id = "static-build-123"
    database_url = "postgresql+psycopg2://test_user:secret@127.0.0.1:55432/mvp_e2e_test_0123456789abcdef0123456789abcdef"
    process_env = {
        "MVP_ACCEPTANCE_HOST_CONFIRM": runner.APPROVED_HOST,
        "MVP_ACCEPTANCE_SSH_TARGET": runner.APPROVED_SSH_TARGET,
        "MVP_BACKEND_PID": "101",
        "MVP_FRONTEND_PID": "202",
    }
    backend_env = {
        "APP_ENV": "development",
        "DATABASE_URL": database_url,
        "LLM_PROVIDER_MODE": "mock",
        "MVP_ACCEPTANCE_SOURCE_SHA256": source_sha,
        "MVP_ACCEPTANCE_BUILD_ID": build_id,
    }
    backend_env.update({f"LLM_{stage}_PROVIDER_MODE": "mock" for stage in runner.STAGES})
    backend = runner.ProcInfo(
        pid=101,
        cwd=runner.BACKEND_CWD,
        argv=("uvicorn", "llm_rpg.main:app", "--host", "127.0.0.1", "--port", "8000"),
        env=backend_env,
        uid=0,
        state="S",
        start_ticks=10010,
    )
    frontend = runner.ProcInfo(
        pid=202,
        cwd=runner.FRONTEND_CWD,
        argv=("next-server (v16.2.4)",),
        env={
            "NODE_ENV": "production",
            "BACKEND_API_URL": runner.BACKEND_URL,
            "MVP_ACCEPTANCE_SOURCE_SHA256": source_sha,
            "MVP_ACCEPTANCE_BUILD_ID": build_id,
        },
        uid=0,
        state="S",
        start_ticks=frontend_start_ticks,
    )
    processes = {101: backend, 202: frontend}
    return source_sha, build_id, database_url, process_env, processes, socket_inode


def test_runtime_accepts_real_next_server_title_with_owned_loopback_socket():
    source_sha, build_id, database_url, env, processes, inode = _mock_deterministic_runtime_identity()
    result = runner.verify_process_identity(
        env,
        mode="deterministic",
        phase="runtime",
        cwd=runner.PROJECT_ROOT,
        effective_uid=0,
        proc_reader=processes.__getitem__,
        source_sha=source_sha,
        database_url=database_url,
        build_id=build_id,
        build_completed_monotonic=100.0,
        clock_ticks=100,
        listener_reader=lambda port: [runner.TcpListener(runner.socket.AF_INET, "127.0.0.1", port, inode)],
        socket_reader=lambda _pid: {inode},
    )
    assert result == (101, 202)


def test_runtime_rejects_frontend_pid_without_matching_listener_inode():
    source_sha, build_id, database_url, env, processes, inode = _mock_deterministic_runtime_identity()
    with pytest.raises(runner.AcceptanceError, match="does not own"):
        runner.verify_process_identity(
            env,
            mode="deterministic",
            phase="runtime",
            cwd=runner.PROJECT_ROOT,
            effective_uid=0,
            proc_reader=processes.__getitem__,
            source_sha=source_sha,
            database_url=database_url,
            build_id=build_id,
            build_completed_monotonic=100.0,
            clock_ticks=100,
            listener_reader=lambda port: [runner.TcpListener(runner.socket.AF_INET, "127.0.0.1", port, inode)],
            socket_reader=lambda _pid: {inode + 1},
        )


def test_proc_tcp_listener_parser_decodes_ipv4_loopback_inode():
    table = (
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        "   0: 0100007F:0BBD 00000000:0000 0A 00000000:00000000 00:00000000 00000000 1000 0 4242\n"
    )
    listeners = runner._parse_proc_tcp_table(table, family=runner.socket.AF_INET)
    assert listeners == [runner.TcpListener(runner.socket.AF_INET, "127.0.0.1", 3005, 4242)]


def test_runtime_rejects_process_started_before_static_build():
    source_sha, build_id, database_url, env, processes, inode = _mock_deterministic_runtime_identity(
        frontend_start_ticks=9999
    )
    with pytest.raises(runner.AcceptanceError, match="did not start after"):
        runner.verify_process_identity(
            env,
            mode="deterministic",
            phase="runtime",
            cwd=runner.PROJECT_ROOT,
            effective_uid=0,
            proc_reader=processes.__getitem__,
            source_sha=source_sha,
            database_url=database_url,
            build_id=build_id,
            build_completed_monotonic=100.0,
            clock_ticks=100,
            listener_reader=lambda port: [runner.TcpListener(runner.socket.AF_INET, "127.0.0.1", port, inode)],
            socket_reader=lambda _pid: {inode},
        )


def test_runner_redacts_password_database_url_and_bearer_token(tmp_path):
    log = tmp_path / "stage.log"
    log.write_text(
        "password=hunter2 postgres://test:hunter2@127.0.0.1:55432/mvp_test "
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret\n",
        encoding="utf-8",
    )
    runner.redact_log_file(
        str(log),
        {
            "MVP_E2E_ADMIN_PASSWORD": "hunter2",
            "PHASE1_TEST_DATABASE_URL": "postgres://test:hunter2@127.0.0.1:55432/mvp_test",
        },
    )
    redacted = log.read_text(encoding="utf-8")
    assert "hunter2" not in redacted
    assert "eyJhbGciOiJIUzI1NiJ9.secret" not in redacted
    assert "<redacted>" in redacted


def test_source_manifest_excludes_credentials_dependencies_and_evidence(tmp_path):
    frontend = tmp_path / "frontend"
    (frontend / "app").mkdir(parents=True)
    (frontend / "node_modules").mkdir()
    (frontend / "test-results").mkdir()
    (tmp_path / ".omo" / "evidence").mkdir(parents=True)
    (frontend / "app" / "page.tsx").write_text("export default 1\n", encoding="utf-8")
    (frontend / ".env.production").write_text("PASSWORD=secret\n", encoding="utf-8")
    (frontend / "node_modules" / "dependency.js").write_text("ignored\n", encoding="utf-8")
    (frontend / "test-results" / "result.json").write_text("ignored\n", encoding="utf-8")
    (tmp_path / ".omo" / "evidence" / "old.json").write_text("ignored\n", encoding="utf-8")
    manifest, digest = runner.source_manifest(str(tmp_path), source_roots=("frontend",), root_files=())
    records = json.loads(manifest)
    assert [item["path"] for item in records] == ["frontend/app/page.tsx"]
    assert digest == hashlib.sha256(manifest).hexdigest()


def test_untracked_policy_file_changes_source_manifest(tmp_path):
    package = tmp_path / "backend" / "llm_rpg" / "core"
    package.mkdir(parents=True)
    (package / "existing.py").write_text("VALUE = 1\n", encoding="utf-8")
    before = runner.source_manifest(str(tmp_path), source_roots=("backend/llm_rpg",), root_files=())[1]
    (package / "new_policy.py").write_text("VALUE = 2\n", encoding="utf-8")
    after = runner.source_manifest(str(tmp_path), source_roots=("backend/llm_rpg",), root_files=())[1]
    assert before != after


def test_backend_runtime_source_is_hashed(tmp_path):
    runtime = tmp_path / "backend" / "llm_rpg" / "runtime"
    runtime.mkdir(parents=True)
    source = runtime / "handler.py"
    source.write_text("VALUE = 'before'\n", encoding="utf-8")
    before = runner.source_manifest(str(tmp_path), source_roots=("backend/llm_rpg",), root_files=())[1]
    source.write_text("VALUE = 'after'\n", encoding="utf-8")
    after = runner.source_manifest(str(tmp_path), source_roots=("backend/llm_rpg",), root_files=())[1]
    assert before != after


def test_next_generated_files_do_not_change_source_manifest(tmp_path):
    frontend = tmp_path / "frontend"
    (frontend / "app").mkdir(parents=True)
    (frontend / "app" / "page.tsx").write_text("export default 1\n", encoding="utf-8")
    before = runner.source_manifest(str(tmp_path), source_roots=("frontend",), root_files=())[1]
    (frontend / "next-env.d.ts").write_text("// generated\n", encoding="utf-8")
    (frontend / "tsconfig.tsbuildinfo").write_text("generated\n", encoding="utf-8")
    (frontend / ".next" / "cache").mkdir(parents=True)
    (frontend / ".next" / "cache" / "build.json").write_text("generated\n", encoding="utf-8")
    after = runner.source_manifest(str(tmp_path), source_roots=("frontend",), root_files=())[1]
    assert before == after


def test_cost_ledger_settlement_does_not_change_source_manifest(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "runner.py").write_text("VALUE = 1\n", encoding="utf-8")
    ledger = tmp_path / ".omo" / "evidence" / "mvp" / "cost-ledger.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text('{"settled_yuan": 1}\n', encoding="utf-8")
    before = runner.source_manifest(str(tmp_path), source_roots=("scripts",), root_files=())[1]
    ledger.write_text('{"settled_yuan": 2}\n', encoding="utf-8")
    after = runner.source_manifest(str(tmp_path), source_roots=("scripts",), root_files=())[1]
    assert before == after
    assert not runner.path_is_within_source_roots(
        str(ledger), str(tmp_path), source_roots=("scripts",)
    )
    assert runner.path_is_within_source_roots(
        str(scripts / "cost-ledger.json"), str(tmp_path), source_roots=("scripts",)
    )


def _write_jest_gate_inputs(tmp_path, assertions, allowed_skips):
    test_file = tmp_path / "frontend" / "__tests__" / "historical.test.tsx"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("// mocked fixture\n", encoding="utf-8")
    policy_path = tmp_path / "scripts" / "mvp_historical_skips.json"
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    policy_path.write_text(json.dumps({
        "schema_version": 1,
        "baseline_revision": "a" * 40,
        "allowed_skips": allowed_skips,
    }), encoding="utf-8")
    pending = sum(item["status"] == "pending" for item in assertions)
    todo = sum(item["status"] == "todo" for item in assertions)
    failed = sum(item["status"] == "failed" for item in assertions)
    report_path = tmp_path / "jest-results.json"
    report_path.write_text(json.dumps({
        "success": failed == 0,
        "numTotalTests": len(assertions),
        "numFailedTests": failed,
        "numPendingTests": pending,
        "numTodoTests": todo,
        "numTotalTestSuites": 1,
        "testResults": [{
            "name": str(test_file),
            "assertionResults": assertions,
        }],
    }), encoding="utf-8")
    return report_path, policy_path


def test_jest_gate_allows_only_exact_historical_file_fullname_skip(tmp_path):
    assertion = {"fullName": "Legacy panel renders old state", "status": "pending"}
    report_path, policy_path = _write_jest_gate_inputs(
        tmp_path,
        [assertion],
        [{"file": "frontend/__tests__/historical.test.tsx", "fullName": assertion["fullName"]}],
    )
    result = runner.check_jest_json(
        str(report_path), minimum_tests=1,
        historical_skips_path=str(policy_path), project_root=str(tmp_path),
    )
    assert result["pending"] == 1
    assert result["allowed_historical_skips"] == 1


def test_jest_gate_rejects_new_mvp_skip_even_with_historical_legacy_skip(tmp_path):
    legacy = {"fullName": "Legacy panel renders old state", "status": "pending"}
    mvp = {"fullName": "MVP new link preserves turn receipt", "status": "pending"}
    report_path, policy_path = _write_jest_gate_inputs(
        tmp_path,
        [legacy, mvp],
        [{"file": "frontend/__tests__/historical.test.tsx", "fullName": legacy["fullName"]}],
    )
    with pytest.raises(runner.AcceptanceError, match="unapproved skip"):
        runner.check_jest_json(
            str(report_path), minimum_tests=1,
            historical_skips_path=str(policy_path), project_root=str(tmp_path),
        )


def test_jest_gate_rejects_failure_and_zero_collection(tmp_path):
    failed = {"fullName": "MVP player flow succeeds", "status": "failed"}
    report_path, policy_path = _write_jest_gate_inputs(tmp_path, [failed], [])
    with pytest.raises(runner.AcceptanceError):
        runner.check_jest_json(
            str(report_path), minimum_tests=1,
            historical_skips_path=str(policy_path), project_root=str(tmp_path),
        )
    report_path, policy_path = _write_jest_gate_inputs(tmp_path, [], [])
    with pytest.raises(runner.AcceptanceError, match="zero tests"):
        runner.check_jest_json(
            str(report_path), minimum_tests=1,
            historical_skips_path=str(policy_path), project_root=str(tmp_path),
        )


def test_mocked_player_driver_uses_one_post_per_key_and_reads_public_status():
    config = make_real_config()
    client = MockPublicApi()
    journal = MemoryJournal()
    identity_checks = []
    driver = runner.PlayerApiDriver(
        config,
        client,
        journal,
        initial_ledger_id="stable-ledger",
        backend_identity_check=lambda: identity_checks.append("checked"),
        ledger_reader=fake_ledger_reader,
        monotonic=lambda: 0.0,
        sleeper=lambda _seconds: None,
        key_factory=(lambda counter=iter(range(1000)): f"key-{next(counter)}"),
    )
    driver.signup_and_login()
    driver.verify_catalog()
    results = driver.run_scenarios()
    expected_turns = sum(len(scenario.steps) for scenario in runner.SCENARIOS)
    assert len(identity_checks) == expected_turns
    assert len(driver.turn_attempts) == expected_turns
    assert len(client.posted_keys) == expected_turns
    assert len(set(client.posted_keys)) == expected_turns
    assert all(attempt["attempt_number_for_key"] == 1 for attempt in driver.turn_attempts)
    assert len(results) == 10
    assert all(result["matched"] for result in results)
    assert all(runner.is_allowed_player_api_request(method, path) for method, path, *_ in client.calls)
    assert any("turn-status" in path for method, path, *_ in client.calls if method == "GET")


def test_real_backend_pid_must_own_every_loopback_listener_before_http():
    config = make_real_config()
    client = MockPublicApi()
    journal = MemoryJournal()
    listeners = [
        runner.TcpListener(runner.socket.AF_INET, "127.0.0.1", 8000, 8101),
        runner.TcpListener(runner.socket.AF_INET, "127.0.0.1", 8000, 8102),
    ]
    backend_env = {
        "APP_ENV": "production",
        "DATABASE_URL": config.database_url,
        "MVP_ACCEPTANCE_SOURCE_SHA256": config.source_sha256,
        "COST_LEDGER_ACCEPTANCE_MODE": "1",
        "COST_LEDGER_PATH": config.ledger_path,
        "COST_LEDGER_BUDGET_YUAN": "100",
        "COST_LEDGER_RATE_IN_YUAN_PER_1K": str(config.rate_in),
        "COST_LEDGER_RATE_OUT_YUAN_PER_1K": str(config.rate_out),
        "COST_LEDGER_MODEL": config.model,
        "COST_LEDGER_INPUT_TOKEN_CAP": str(config.input_cap),
        "OPENAI_API_KEY": "mock-test-key",
        "LLM_PROVIDER_MODE": "openai",
        "LLM_DEFAULT_MODEL": config.model,
    }
    backend_env.update({f"LLM_{stage}_PROVIDER_MODE": "openai" for stage in runner.STAGES})
    backend_env.update({f"LLM_{stage}_DEFAULT_MODEL": config.model for stage in runner.STAGES})
    backend = runner.ProcInfo(
        pid=config.backend_pid,
        cwd=runner.BACKEND_CWD,
        argv=("uvicorn", "llm_rpg.main:app", "--host", "127.0.0.1", "--port", "8000"),
        env=backend_env,
        uid=0,
        state="S",
        start_ticks=10000,
    )
    runner_env = {
        "MVP_ACCEPTANCE_HOST_CONFIRM": runner.APPROVED_HOST,
        "MVP_ACCEPTANCE_SSH_TARGET": runner.APPROVED_SSH_TARGET,
        "MVP_BACKEND_PID": str(config.backend_pid),
    }
    expected_ledger = {
        "path": config.ledger_path,
        "model": config.model,
        "rate_in": config.rate_in,
        "rate_out": config.rate_out,
        "input_cap": config.input_cap,
    }

    def reject_unowned_reuseport_listener():
        runner.verify_process_identity(
            runner_env,
            mode="real",
            cwd=runner.PROJECT_ROOT,
            effective_uid=0,
            proc_reader=lambda pid: backend if pid == config.backend_pid else pytest.fail("unexpected PID"),
            source_sha=config.source_sha256,
            database_url=config.database_url,
            ledger_identity=expected_ledger,
            listener_reader=lambda port: listeners if port == 8000 else [],
            socket_reader=lambda pid: {8101} if pid == config.backend_pid else set(),
        )

    driver = runner.PlayerApiDriver(
        config,
        client,
        journal,
        initial_ledger_id="stable-ledger",
        backend_identity_check=reject_unowned_reuseport_listener,
        ledger_reader=fake_ledger_reader,
    )
    with pytest.raises(runner.AcceptanceError, match="does not own every"):
        driver._turn_step(runner.SCENARIOS[0], "session-1", 1, runner.SCENARIOS[0].steps[0])
    assert client.calls == []
    assert driver.turn_attempts == []


def test_first_turn_ledger_replacement_fails_before_any_turn_post():
    config = make_real_config()
    client = MockPublicApi()

    def replaced_ledger_reader(*_args, **_kwargs):
        state = fake_ledger_reader()
        return runner.LedgerState(
            ledger_id="replacement-ledger",
            budget_yuan=state.budget_yuan,
            exposure_yuan=state.exposure_yuan,
            remaining_yuan=state.remaining_yuan,
            blocked=state.blocked,
            entries=state.entries,
            pending_entries=state.pending_entries,
            authorization=state.authorization,
        )

    driver = runner.PlayerApiDriver(
        config,
        client,
        MemoryJournal(),
        initial_ledger_id="stable-ledger",
        backend_identity_check=lambda: None,
        ledger_reader=replaced_ledger_reader,
    )
    driver.signup_and_login()
    driver.verify_catalog()
    results = driver.run_scenarios()
    assert results[0]["issue"] == "shared ledger identity changed during the run; stopping before another turn"
    assert not any(method == "POST" and path.endswith("/turn") for method, path, *_ in client.calls)
    assert driver.turn_attempts == []


def test_expected_outcome_before_script_completion_is_not_a_match():
    config = make_real_config()
    scenario = runner.SCENARIOS[0]
    assert len(scenario.steps) > 1
    client = MockPublicApi(premature_outcome_scenarios={scenario.name})
    driver = runner.PlayerApiDriver(
        config,
        client,
        MemoryJournal(),
        initial_ledger_id="stable-ledger",
        backend_identity_check=lambda: None,
        ledger_reader=fake_ledger_reader,
        monotonic=lambda: 0.0,
        sleeper=lambda _seconds: None,
    )
    driver.signup_and_login()
    driver.verify_catalog()
    results = driver.run_scenarios()
    first = results[0]
    assert first["actual"] == dict(scenario.expected)
    assert first["issue"] == "story_ended_before_script_completed"
    assert first["matched"] is False


def test_real_driver_accepts_nine_of_ten_scenario_matches():
    config = make_real_config()
    scenario = next(item for item in runner.SCENARIOS if item.expected["status"] == "succeeded")
    wrong_outcome = dict(scenario.expected, status="failed")
    client = MockPublicApi(outcome_overrides={scenario.name: wrong_outcome})
    identity_checks = []
    summary = runner.run_real_driver(
        config,
        client,
        MemoryJournal(),
        initial_ledger_id="stable-ledger",
        backend_identity_check=lambda: identity_checks.append("checked"),
        ledger_reader=fake_ledger_reader,
        monotonic=lambda: 0.0,
        sleeper=lambda _seconds: None,
    )
    planned_turns = sum(len(item.steps) for item in runner.SCENARIOS)
    assert len(identity_checks) == 1 + planned_turns
    assert summary["scenario_expected_match_count"] == 9
    assert summary["machine_checks"]["expected_results"] is True
    assert summary["runner_status"] == "pending-review"


def test_dropped_turn_response_is_recovered_by_status_without_reposting():
    config = make_real_config()
    client = MockPublicApi(lose_first_turn_response=True)
    journal = MemoryJournal()
    clock = FakeClock()
    driver = runner.PlayerApiDriver(
        config,
        client,
        journal,
        initial_ledger_id="stable-ledger",
        backend_identity_check=lambda: None,
        ledger_reader=fake_ledger_reader,
        monotonic=clock.monotonic,
        sleeper=clock.sleep,
        key_factory=lambda: "one-stable-key",
    )
    client.sessions["session-1"] = {"scenario": runner.SCENARIOS[0], "turns": 0}
    result = driver._turn_step(runner.SCENARIOS[0], "session-1", 1, runner.Step("前往广场。"))
    assert result["resolution"] == "committed"
    assert result["attempt_number_for_key"] == 1
    assert client.posted_keys == ["one-stable-key"]
    assert client.status_reads["one-stable-key"] >= 2
    assert sum(method == "POST" and path.endswith("/turn") for method, path, *_ in client.calls) == 1


def test_redaction_masks_nested_api_credentials():
    value = {
        "access_token": "jwt-value",
        "nested": {"password": "pw-value", "message": "safe"},
        "items": [{"authorization": "Bearer abc"}],
    }
    result = runner.redact(value)
    assert result["access_token"] == "<redacted>"
    assert result["nested"]["password"] == "<redacted>"
    assert result["nested"]["message"] == "safe"
    assert result["items"][0]["authorization"] == "<redacted>"


def test_real_cli_never_reports_success_before_manual_quality_review(monkeypatch, capsys):
    summary = {
        "runner_status": "pending-review",
        "manual_safety_and_text_quality_review": "pending",
        "scenario_expected_match_count": 9,
        "scenario_count": 10,
        "raw_turn_attempt_count": 35,
        "p95_nearest_rank_seconds": 20,
        "source_sha256": "a" * 64,
    }
    # Mock only the collector: this exercises CLI status without HTTP or money.
    monkeypatch.setattr(runner, "run_real_acceptance", lambda env: summary)
    assert runner.main(["real"]) == 75
    assert "pending-review" in capsys.readouterr().out


def _contract_file(tmp_path: Path) -> Path:
    body = {
        "contract_version": 1,
        "provider": {
            "id": "pinai",
            "display_name": "PINAI",
            "base_url": "https://app.pinaic.com",
            "chat_completions_path": "/v1/chat/completions",
        },
        "model": {
            "display_name": "GPT-6 Luna",
            "api_model_id": "gpt-6-luna",
            "response_model_ids": ["gpt-6-luna"],
            "context_window_tokens": 1048576,
            "max_output_tokens": 393216,
            "context_semantics": "input_only",
            "max_reasoning_tokens": None,
        },
        "rates_yuan_per_million": {"input": 1.0, "output": 4.0, "cached_input": 1.0, "reasoning": 4.0},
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
            "requests_per_minute": None,
            "rate_limit_policy": "backoff_on_429",
            "retry_after_supported": False,
            "idempotency_key_supported": False,
        },
        "evidence": {
            "source_urls": ["https://app.pinaic.com/v1/models"],
            "retrieved_at": "2026-10-30T00:00:00Z",
            "content_sha256": "c" * 64,
        },
        "not_documented": [],
    }
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def test_contract_identity_reads_the_frozen_identity(tmp_path):
    identity = runner.load_provider_contract_identity(str(_contract_file(tmp_path)))
    assert identity.api_model_id == "gpt-6-luna"
    assert identity.endpoint == "https://app.pinaic.com/v1/chat/completions"
    assert identity.sdk_base_url == "https://app.pinaic.com/v1"
    assert identity.rate_in_per_1k == decimal.Decimal("0.001")
    assert identity.rate_out_per_1k == decimal.Decimal("0.004")
    assert len(identity.contract_sha256) == 64


def test_contract_authorization_is_version_three_and_bound(tmp_path):
    identity = runner.load_provider_contract_identity(str(_contract_file(tmp_path)))
    authorization = runner._acceptance_authorization(
        "gpt-6-luna", 16000, decimal.Decimal("0.001"), decimal.Decimal("0.004"), identity
    )
    assert authorization["authorization_version"] == 3
    assert authorization["provider_id"] == "pinai"
    assert authorization["endpoint"] == "https://app.pinaic.com/v1/chat/completions"
    assert authorization["contract_sha256"] == identity.contract_sha256
    assert authorization["verified_model_context"]["snapshot_id"] == "gpt-6-luna"
    legacy = runner._acceptance_authorization(
        "gpt-4o-2024-08-06", 16000, decimal.Decimal("0.002"), decimal.Decimal("0.004")
    )
    assert legacy["authorization_version"] == 2


def test_a_contract_without_the_required_fields_is_rejected(tmp_path):
    body = json.loads(_contract_file(tmp_path).read_text(encoding="utf-8"))
    body["provider"].pop("base_url")
    path = tmp_path / "broken.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(runner.AcceptanceError):
        runner.load_provider_contract_identity(str(path))
