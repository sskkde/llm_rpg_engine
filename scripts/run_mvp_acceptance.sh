#!/usr/bin/env bash
# Remote-only MVP acceptance gate. This script never starts or restarts a service.
set -Eeuo pipefail
umask 077

readonly PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
readonly RUNNER="$PROJECT_ROOT/scripts/run_mvp_real_acceptance.py"
readonly BACKEND_DIR="$PROJECT_ROOT/backend"
readonly FRONTEND_DIR="$PROJECT_ROOT/frontend"
readonly PYTHON="$(command -v python3 || true)"
readonly BACKEND_PYTHON="$BACKEND_DIR/.venv/bin/python"
readonly EVIDENCE_ROOT="$PROJECT_ROOT/.omo/evidence/mvp"

usage() {
  printf 'Usage: %s deterministic (MVP_DETERMINISTIC_PHASE=static|runtime)\n       %s real\n' "${0##*/}" "${0##*/}" >&2
  exit 2
}

[[ $# -eq 1 ]] || usage
MODE="$1"
[[ "$MODE" == "deterministic" || "$MODE" == "real" ]] || usage
DETERMINISTIC_PHASE="${MVP_DETERMINISTIC_PHASE:-}"
if [[ "$MODE" == "deterministic" ]]; then
  [[ "$DETERMINISTIC_PHASE" == "static" || "$DETERMINISTIC_PHASE" == "runtime" ]] || {
    printf 'ERROR: deterministic mode requires MVP_DETERMINISTIC_PHASE=static|runtime.\n' >&2
    exit 2
  }
else
  DETERMINISTIC_PHASE=""
fi
[[ -n "$PYTHON" && -f "$RUNNER" ]] || { printf 'ERROR: Python runner is unavailable.\n' >&2; exit 2; }
[[ "$(pwd -P)" == "$PROJECT_ROOT" ]] || { printf 'ERROR: run only from %s.\n' "$PROJECT_ROOT" >&2; exit 2; }
[[ "$EUID" -eq 0 ]] || { printf 'ERROR: approved root execution is required.\n' >&2; exit 2; }
[[ ! -L "$PROJECT_ROOT/.omo" && ! -L "$PROJECT_ROOT/.omo/evidence" && ! -L "$EVIDENCE_ROOT" ]] || {
  printf 'ERROR: evidence path must not traverse a symlink.\n' >&2
  exit 2
}

if [[ "$MODE" == "deterministic" && "$DETERMINISTIC_PHASE" == "runtime" && -z "${MVP_ACCEPTANCE_RUN_ID:-}" ]]; then
  printf 'ERROR: runtime phase requires the exact MVP_ACCEPTANCE_RUN_ID from static phase.\n' >&2
  exit 2
fi
run_id="${MVP_ACCEPTANCE_RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)-$$}"
[[ "$run_id" =~ ^[A-Za-z0-9._-]{1,80}$ ]] || { printf 'ERROR: invalid MVP_ACCEPTANCE_RUN_ID.\n' >&2; exit 2; }
mkdir -p "$EVIDENCE_ROOT"
RUN_DIR="$EVIDENCE_ROOT/$run_id"
STATIC_STAMP_PATH="$RUN_DIR/static/deterministic-static-stamp.json"
if [[ "$MODE" == "deterministic" && "$DETERMINISTIC_PHASE" == "static" ]]; then
  mkdir "$RUN_DIR" || { printf 'ERROR: evidence run directory already exists.\n' >&2; exit 2; }
  chmod 700 "$RUN_DIR"
  EVIDENCE_DIR="$RUN_DIR/static"
  mkdir "$EVIDENCE_DIR" || { printf 'ERROR: static evidence directory already exists.\n' >&2; exit 2; }
  chmod 700 "$EVIDENCE_DIR"
elif [[ "$MODE" == "deterministic" && "$DETERMINISTIC_PHASE" == "runtime" ]]; then
  [[ -d "$RUN_DIR" && ! -L "$RUN_DIR" && -d "$RUN_DIR/static" && ! -L "$RUN_DIR/static" && -f "$STATIC_STAMP_PATH" && ! -L "$STATIC_STAMP_PATH" ]] || {
    printf 'ERROR: static phase evidence/stamp is missing or unsafe for this run id.\n' >&2
    exit 2
  }
  EVIDENCE_DIR="$RUN_DIR/runtime"
  mkdir "$EVIDENCE_DIR" || { printf 'ERROR: runtime evidence directory already exists.\n' >&2; exit 2; }
  chmod 700 "$EVIDENCE_DIR"
else
  EVIDENCE_DIR="$RUN_DIR"
  mkdir "$EVIDENCE_DIR" || { printf 'ERROR: evidence run directory already exists.\n' >&2; exit 2; }
  chmod 700 "$EVIDENCE_DIR"
fi
[[ ! -L "$RUN_DIR" && ! -L "$EVIDENCE_DIR" && ! -L "$RUN_DIR/static" ]] || {
  printf 'ERROR: evidence run path must not traverse a symlink.\n' >&2
  exit 2
}
printf 'MVP_ACCEPTANCE_RUN_ID=%s\n' "$run_id"
if [[ "$MODE" == "deterministic" ]]; then
  printf 'MVP_DETERMINISTIC_PHASE=%s\n' "$DETERMINISTIC_PHASE"
  export MVP_ACCEPTANCE_RUN_ID="$run_id"
  export MVP_DETERMINISTIC_STAMP_PATH="$STATIC_STAMP_PATH"
fi
export MVP_ACCEPTANCE_EVIDENCE_DIR="$EVIDENCE_DIR"
export MVP_ACCEPTANCE_SOURCE_MANIFEST="$EVIDENCE_DIR/source.before.json"

finalize() {
  local original_rc=$?
  local final_rc=$original_rc
  trap - EXIT
  set +e
  if [[ ! -f "$EVIDENCE_DIR/source.after.json" ]]; then
    "$PYTHON" "$RUNNER" manifest --root "$PROJECT_ROOT" --output "$EVIDENCE_DIR/source.after.json" >/dev/null 2>&1
    if [[ $? -ne 0 ]]; then
      printf 'SOURCE_SHA_COMPARE=UNVERIFIABLE\n'
      final_rc=1
    fi
  fi
  if [[ -f "$EVIDENCE_DIR/source.before.json" && -f "$EVIDENCE_DIR/source.after.json" ]]; then
    if cmp -s "$EVIDENCE_DIR/source.before.json" "$EVIDENCE_DIR/source.after.json"; then
      printf 'SOURCE_SHA_COMPARE=IDENTICAL\n'
    else
      printf 'SOURCE_SHA_COMPARE=DIFFERENT\n'
      final_rc=1
    fi
  fi
  if [[ "$MODE" == "deterministic" ]]; then
    if [[ "$DETERMINISTIC_PHASE" == "static" && "$original_rc" -eq 75 && "$final_rc" -eq 75 ]]; then
      printf 'OVERALL_ACCEPTANCE_STATUS=await-runtime\n'
    elif [[ "$DETERMINISTIC_PHASE" == "runtime" && "$original_rc" -eq 0 && "$final_rc" -eq 0 ]]; then
      printf 'OVERALL_ACCEPTANCE_STATUS=passed\n'
    elif [[ "$final_rc" -ne 0 ]]; then
      printf 'OVERALL_ACCEPTANCE_STATUS=failed-or-incomplete\n'
    else
      printf 'OVERALL_ACCEPTANCE_STATUS=not_evaluated\n'
    fi
  fi
  printf 'FULL_EXIT=%s\n' "$final_rc"
  exit "$final_rc"
}
trap finalize EXIT

source_sha="$($PYTHON "$RUNNER" manifest --root "$PROJECT_ROOT" --output "$MVP_ACCEPTANCE_SOURCE_MANIFEST")" || {
  printf 'ERROR: source manifest creation failed.\n' >&2
  exit 2
}
if [[ "${MVP_ACCEPTANCE_SOURCE_SHA256:-}" != "$source_sha" ]]; then
  printf 'ERROR: MVP_ACCEPTANCE_SOURCE_SHA256 must equal the frozen source manifest digest.\n' >&2
  exit 2
fi
printf 'SOURCE_SHA256=%s\n' "$source_sha"

if [[ "$MODE" == "deterministic" ]]; then
  PREFLIGHT_ARGS=(preflight --mode "$MODE" --phase "$DETERMINISTIC_PHASE")
else
  PREFLIGHT_ARGS=(preflight --mode "$MODE")
fi
if ! "$PYTHON" "$RUNNER" "${PREFLIGHT_ARGS[@]}" >"$EVIDENCE_DIR/preflight.log" 2>&1; then
  "$PYTHON" "$RUNNER" redact-log --path "$EVIDENCE_DIR/preflight.log" >/dev/null 2>&1 || rm -f "$EVIDENCE_DIR/preflight.log"
  printf 'PREFLIGHT_EXIT=2\n'
  printf 'ERROR: %s-mode preflight failed; inspect the protected evidence log if present.\n' "$MODE" >&2
  exit 2
fi
"$PYTHON" "$RUNNER" redact-log --path "$EVIDENCE_DIR/preflight.log" >/dev/null 2>&1 || {
  rm -f "$EVIDENCE_DIR/preflight.log"
  printf 'ERROR: could not safely persist the redacted preflight log.\n' >&2
  exit 2
}
printf 'PREFLIGHT_EXIT=0\n'

run_stage() {
  local stage="$1"
  shift
  local log_path="$EVIDENCE_DIR/$stage.log"
  local stage_rc
  printf 'STAGE_START name=%s\n' "$stage"
  if "$@" >"$log_path" 2>&1; then
    stage_rc=0
  else
    stage_rc=$?
  fi
  if ! "$PYTHON" "$RUNNER" redact-log --path "$log_path" >/dev/null 2>&1; then
    rm -f "$log_path"
    stage_rc=125
  fi
  local artifacts=()
  case "$stage" in
    backend-sqlite-suite) artifacts=("$EVIDENCE_DIR/backend-sqlite.xml") ;;
    postgres-required-gate) artifacts=("$EVIDENCE_DIR/postgres.xml") ;;
    frontend-jest) artifacts=("$EVIDENCE_DIR/frontend-jest.json") ;;
    external-mvp-four-device-e2e) artifacts=("$EVIDENCE_DIR/playwright.xml") ;;
    real-player-api) artifacts=("$EVIDENCE_DIR/real_acceptance.jsonl" "$EVIDENCE_DIR/summary.json") ;;
  esac
  local artifact
  for artifact in "${artifacts[@]}"; do
    if [[ -f "$artifact" ]] && ! "$PYTHON" "$RUNNER" redact-log --path "$artifact" >/dev/null 2>&1; then
      rm -f "$artifact"
      stage_rc=125
    fi
  done
  printf 'STAGE_EXIT name=%s code=%s evidence=%s\n' "$stage" "$stage_rc" "$log_path"
  return "$stage_rc"
}

check_collection() {
  local name="$1"
  local minimum="$2"
  local log_path="$3"
  run_stage "$name-collect-gate" "$PYTHON" "$RUNNER" pytest-collection-count --log "$log_path" --minimum "$minimum"
}

check_junit() {
  local name="$1"
  local xml_path="$2"
  local minimum="$3"
  local forbid_skips="$4"
  local args=("$PYTHON" "$RUNNER" check-junit --path "$xml_path" --minimum-tests "$minimum")
  [[ "$forbid_skips" == "yes" ]] && args+=(--forbid-skips)
  run_stage "$name-result-gate" "${args[@]}"
}

configure_isolated_backend_test_env() {
  export APP_ENV=testing
  export OPENAI_API_KEY=''
  export OPENAI_BASE_URL=''
  export LLM_BASE_URL=''
  export LLM_PROVIDER_MODE=auto
  export LLM_INPUT_INTENT_PROVIDER_MODE=auto
  export LLM_WORLD_PROVIDER_MODE=auto
  export LLM_SCENE_PROVIDER_MODE=auto
  export LLM_NPC_PROVIDER_MODE=auto
  export LLM_NARRATION_PROVIDER_MODE=auto
  export COST_LEDGER_ACCEPTANCE_MODE=0
  export COST_LEDGER_PATH=''
  export COST_LEDGER_BUDGET_YUAN=''
  export COST_LEDGER_MODEL=''
  export COST_LEDGER_INPUT_TOKEN_CAP=''
  export COST_LEDGER_RATE_IN_YUAN_PER_1K=''
  export COST_LEDGER_RATE_OUT_YUAN_PER_1K=''
}

run_backend_sqlite() {
  (
    cd "$BACKEND_DIR"
    configure_isolated_backend_test_env
    export DATABASE_URL='sqlite:///:memory:'
    export PHASE1_TEST_DATABASE_URL=''
    export PHASE1_REQUIRE_POSTGRES=0
    "$BACKEND_PYTHON" -m pytest --collect-only -q
  )
}

run_backend_sqlite_suite() {
  (
    cd "$BACKEND_DIR"
    configure_isolated_backend_test_env
    export DATABASE_URL='sqlite:///:memory:'
    export PHASE1_TEST_DATABASE_URL=''
    export PHASE1_REQUIRE_POSTGRES=0
    "$BACKEND_PYTHON" -m pytest -q --junitxml="$EVIDENCE_DIR/backend-sqlite.xml"
  )
}

PG_GATE_FILES=(
  tests/integration/test_mvp_authoring_postgres.py
  tests/integration/test_turn_authority_postgres.py
  tests/integration/test_turn_claim_service_fencing.py
  tests/integration/test_turn_prepare_commit_boundary.py
  tests/integration/test_turn_claim_lifecycle.py
  tests/integration/test_turn_postgres_foundation.py
  tests/integration/test_turn_time_simulation_postgres.py
  tests/integration/test_content_runtime_postgres.py
  tests/integration/test_quest_plotbeat_postgres.py
  tests/integration/test_turn_session_writer_locking.py
  tests/integration/test_pgvector_extension.py
)

run_pg_migration() {
  (
    cd "$BACKEND_DIR"
    configure_isolated_backend_test_env
    export PHASE1_TEST_DATABASE_URL="${PHASE1_TEST_DATABASE_URL:?validated PostgreSQL test DSN is required}"
    export PHASE1_REQUIRE_POSTGRES=1
    export DATABASE_URL="$PHASE1_TEST_DATABASE_URL"
    "$BACKEND_PYTHON" -m alembic upgrade head
  )
}

run_pg_collect() {
  (
    cd "$BACKEND_DIR"
    configure_isolated_backend_test_env
    export PHASE1_TEST_DATABASE_URL="${PHASE1_TEST_DATABASE_URL:?validated PostgreSQL test DSN is required}"
    export PHASE1_REQUIRE_POSTGRES=1
    export DATABASE_URL="$PHASE1_TEST_DATABASE_URL"
    "$BACKEND_PYTHON" -m pytest --collect-only -q "${PG_GATE_FILES[@]}"
  )
}

run_pg_gate() {
  (
    cd "$BACKEND_DIR"
    configure_isolated_backend_test_env
    export PHASE1_TEST_DATABASE_URL="${PHASE1_TEST_DATABASE_URL:?validated PostgreSQL test DSN is required}"
    export PHASE1_REQUIRE_POSTGRES=1
    export DATABASE_URL="$PHASE1_TEST_DATABASE_URL"
    "$BACKEND_PYTHON" -m pytest -q --junitxml="$EVIDENCE_DIR/postgres.xml" "${PG_GATE_FILES[@]}"
  )
}

run_pg_full_suite() {
  (
    cd "$BACKEND_DIR"
    configure_isolated_backend_test_env
    export PHASE1_TEST_DATABASE_URL="${PHASE1_TEST_DATABASE_URL:?validated PostgreSQL test DSN is required}"
    export PHASE1_REQUIRE_POSTGRES=1
    export DATABASE_URL='sqlite:///:memory:'
    "$BACKEND_PYTHON" -m pytest -q --junitxml="$EVIDENCE_DIR/backend-pg-full.xml"
  )
}

run_frontend_lint() {
  cd "$FRONTEND_DIR"
  npm run lint
}

run_frontend_typecheck() {
  cd "$FRONTEND_DIR"
  ./node_modules/.bin/tsc --noEmit
}

run_frontend_jest() {
  cd "$FRONTEND_DIR"
  NODE_ENV=development ./node_modules/.bin/jest --runInBand --passWithNoTests=false --json --outputFile="$EVIDENCE_DIR/frontend-jest.json"
}

run_frontend_build() {
  cd "$FRONTEND_DIR"
  npm run build
}

run_external_mvp_e2e() {
  cd "$FRONTEND_DIR"
  export MVP_E2E=1
  export PLAYWRIGHT_EXTERNAL_SERVER=1
  export PLAYWRIGHT_BASE_URL="http://127.0.0.1:3005"
  export PLAYWRIGHT_JUNIT_OUTPUT_FILE="$EVIDENCE_DIR/playwright.xml"
  ./node_modules/.bin/playwright test \
    e2e/mvp-authoring.spec.ts \
    e2e/mvp-playthrough.spec.ts \
    e2e/mvp-recovery.spec.ts \
    --project=chromium \
    --project="Mobile Chrome" \
    --project="Mobile Safari" \
    --project="Tablet" \
    --workers=1 \
    --retries=0 \
    --trace=off \
    --reporter=list,junit \
    --output="$EVIDENCE_DIR/playwright-results"
}

if [[ "$MODE" == "real" ]]; then
  if run_stage real-player-api "$PYTHON" "$RUNNER" real; then
    runner_status="$($PYTHON -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["runner_status"])' "$EVIDENCE_DIR/summary.json")"
    printf 'REAL_RUNNER_STATUS=%s\n' "$runner_status"
    exit 0
  else
    stage_rc=$?
    if [[ "$stage_rc" -eq 75 ]]; then
      printf 'REAL_RUNNER_STATUS=pending-review\n'
      printf 'OVERALL_ACCEPTANCE_STATUS=pending-review\n'
    fi
    exit "$stage_rc"
  fi
fi

[[ -x "$BACKEND_PYTHON" ]] || { printf 'ERROR: remote backend virtualenv is unavailable.\n' >&2; exit 2; }
if [[ "$DETERMINISTIC_PHASE" == "static" ]]; then
  [[ -x "$FRONTEND_DIR/node_modules/.bin/tsc" && -x "$FRONTEND_DIR/node_modules/.bin/jest" ]] || {
    printf 'ERROR: frontend static-check dependencies are unavailable; installation is not attempted.\n' >&2
    exit 2
  }
else
  [[ -x "$FRONTEND_DIR/node_modules/.bin/playwright" ]] || {
    printf 'ERROR: Playwright dependencies are unavailable; installation is not attempted.\n' >&2
    exit 2
  }
fi

if [[ "$DETERMINISTIC_PHASE" == "static" ]]; then
  if ! run_stage backend-sqlite-collect run_backend_sqlite; then exit 1; fi
  if ! check_collection backend-sqlite 1 "$EVIDENCE_DIR/backend-sqlite-collect.log"; then exit 1; fi
  if ! run_stage backend-sqlite-suite run_backend_sqlite_suite; then exit 1; fi
  if ! check_junit backend-sqlite "$EVIDENCE_DIR/backend-sqlite.xml" 1 no; then exit 1; fi

  if ! run_stage postgres-migration run_pg_migration; then exit 1; fi
  if ! run_stage postgres-collect run_pg_collect; then exit 1; fi
  if ! check_collection postgres 55 "$EVIDENCE_DIR/postgres-collect.log"; then exit 1; fi
  if ! run_stage postgres-required-gate run_pg_gate; then exit 1; fi
  if ! check_junit postgres "$EVIDENCE_DIR/postgres.xml" 55 yes; then exit 1; fi

  # R3: the whole backend suite with the real PostgreSQL DSN present, so every
  # PostgreSQL-required gate actually executes instead of skipping. The PG-only
  # fixture suites above stay the strict no-skip gate; this full run is where the
  # historical SQLite/mock skips are still counted and classified.
  if ! run_stage backend-pg-full-suite run_pg_full_suite; then exit 1; fi
  if ! check_junit backend-pg-full "$EVIDENCE_DIR/backend-pg-full.xml" 4300 no; then exit 1; fi

  if ! run_stage frontend-lint run_frontend_lint; then exit 1; fi
  if ! run_stage frontend-tsc run_frontend_typecheck; then exit 1; fi
  if ! run_stage frontend-jest run_frontend_jest; then exit 1; fi
  if ! run_stage frontend-jest-result-gate "$PYTHON" "$RUNNER" check-jest-json --path "$EVIDENCE_DIR/frontend-jest.json" --minimum-tests 1; then exit 1; fi
  if ! run_stage frontend-build run_frontend_build; then exit 1; fi
  if ! "$PYTHON" "$RUNNER" create-deterministic-static-stamp \
      --path "$STATIC_STAMP_PATH" \
      --evidence-dir "$EVIDENCE_DIR" \
      --run-id "$run_id" \
      --source-sha "$source_sha" \
      --root "$PROJECT_ROOT" >"$EVIDENCE_DIR/static-stamp.log" 2>&1; then
    "$PYTHON" "$RUNNER" redact-log --path "$EVIDENCE_DIR/static-stamp.log" >/dev/null 2>&1 || rm -f "$EVIDENCE_DIR/static-stamp.log"
    printf 'ERROR: static gate/build stamp could not be sealed.\n' >&2
    exit 1
  fi
  "$PYTHON" "$RUNNER" redact-log --path "$EVIDENCE_DIR/static-stamp.log" >/dev/null 2>&1 || {
    rm -f "$EVIDENCE_DIR/static-stamp.log"
    printf 'ERROR: could not safely persist the static stamp result.\n' >&2
    exit 1
  }
  printf 'DETERMINISTIC_STATIC_CHECKS=completed\n'
  printf 'DETERMINISTIC_STATUS=await-runtime\n'
  printf 'OVERALL_ACCEPTANCE_STATUS=await-runtime\n'
  printf 'STATIC_STAMP=%s\n' "$STATIC_STAMP_PATH"
  exit 75
fi

if ! run_stage external-mvp-four-device-e2e run_external_mvp_e2e; then exit 1; fi
if ! check_junit external-mvp-four-device-e2e "$EVIDENCE_DIR/playwright.xml" 16 yes; then exit 1; fi

printf 'DETERMINISTIC_RUNTIME_CHECKS=completed\n'
printf 'REAL_MODEL_ACCEPTANCE=not_run\n'
exit 0
