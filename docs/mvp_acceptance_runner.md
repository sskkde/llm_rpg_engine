# MVP acceptance runners

`run_mvp_acceptance.sh` is a remote-only, fail-closed gate for the frozen MVP acceptance plan. It has two explicit modes; it never starts, stops, or restarts a backend or frontend process.

## Shared safety gates

Run only on the approved test host as root, from exactly the repository root. All modes require these operator attestations:

- `MVP_ACCEPTANCE_HOST_CONFIRM=<approved test host>` must equal `MVP_APPROVED_HOST` (default: non-routable placeholder `approved-test-host.invalid`)
- `MVP_ACCEPTANCE_SSH_TARGET=<approved SSH target>` must equal `MVP_APPROVED_SSH_TARGET` (default: `root@approved-test-host.invalid:22`)
- `MVP_ACCEPTANCE_SOURCE_SHA256=<64-hex digest of the frozen source manifest>`
- `PHASE1_TEST_DATABASE_URL` must be `postgresql+psycopg2` on `127.0.0.1:55432`, with a clearly test-named database; `mvp_e2e_test_<32 lowercase hex>` is an accepted isolated name. During runtime, the backend process `DATABASE_URL` must identify that same database. URL credentials are never printed.

Only deterministic **runtime** and real mode require `MVP_BACKEND_PID`. The PID must identify the repository's `backend/` directory, `llm_rpg.main:app`, loopback port 8000, and carry the matching source stamp. Deterministic runtime also requires `MVP_FRONTEND_PID` and a matching `MVP_ACCEPTANCE_BUILD_ID` in both service processes.

The source manifest walks only explicit roots: `backend/llm_rpg` (including its `runtime` sources), `backend/tests`, `backend/alembic`, `frontend` (source, tests, configs, and `test-utils.tsx`), `content_packs`, `scripts`, `docs`, `nginx`, `.github/workflows`, and `.omo/plans`, plus an explicit root/backend config-file list. Missing roots fail closed. It excludes VCS metadata, dependencies, caches/build output (including `frontend/next-env.d.ts` and `tsconfig.tsbuildinfo`), credential files, runtime data/volumes, and `.omo/evidence`; it does not globally exclude directories named `runtime`. Each phase writes its own `source.before.json` and compares it byte-for-byte to `source.after.json`; mismatches fail the run. Propagate the frozen source digest into services only through the separately approved external start procedure. Do not use a digest guessed from this local workspace.

Evidence is written with restrictive permissions under `.omo/evidence/mvp/<run-id>/`. Deterministic phases use separate `static/` and `runtime/` directories; real mode uses its run directory. Logs and structured API evidence redact passwords, tokens, database URLs, and API keys. Output paths are never reused or overwritten.

## Deterministic mode: explicit static/runtime phases

Deterministic acceptance requires two invocations with the same `MVP_ACCEPTANCE_RUN_ID`. The script never starts or restarts a service.

### Static collection/build phase

```bash
export MVP_DETERMINISTIC_PHASE=static
# Optionally set MVP_ACCEPTANCE_RUN_ID to a chosen safe id.
bash scripts/run_mvp_acceptance.sh deterministic
```

Static preflight needs no backend or frontend PID and does not require E2E credentials. It fails if any TCP listener occupies port 3005, then runs:

1. Backend SQLite/mock full collection check and full pytest suite.
2. Alembic upgrade against only `PHASE1_TEST_DATABASE_URL`, then the selected PostgreSQL gate, including the MVP authoring CAS, turn/content persistence, the rules-3 Quest/PlotBeat gates, and eight pgvector extension/lifecycle tests. At least 55 tests must collect and execute; PostgreSQL gate skips are forbidden.
3. The whole backend suite once more with the real PostgreSQL DSN present (`PHASE1_REQUIRE_POSTGRES=1`), so every PostgreSQL-required test executes instead of skipping. Historical SQLite/mock skips are counted and classified there rather than claimed as a pass.
3. Frontend lint, `tsc --noEmit`, Jest with a nonzero test-count/pass gate and an exact historical skip allowlist (`scripts/mvp_historical_skips.json`: `schema_version: 1`, verified `baseline_revision`, and `allowed_skips` entries containing only `file` plus `fullName`), then production build. Any unlisted pending/todo case—including new MVP tests—or any failed/xfail/zero-collection result fails the gate; there is no blanket skip-count allowance.

Every backend test/migration subprocess uses a shared isolated environment: `OPENAI_API_KEY=''`, `COST_LEDGER_ACCEPTANCE_MODE=0`, and `COST_LEDGER_PATH=''` are exported (not unset, so `load_dotenv()` cannot backfill secrets or an old ledger); LLM provider modes are pinned to `auto`, not globally forced to `mock`. SQLite collection/suite stages explicitly set `DATABASE_URL=sqlite:///:memory:` and blank `PHASE1_TEST_DATABASE_URL`; PostgreSQL stages export the preflight-validated `PHASE1_TEST_DATABASE_URL` as `DATABASE_URL`.

On success, the static phase writes a root-owned, mode-0600 stamp in `.omo/evidence/mvp/<run-id>/static/deterministic-static-stamp.json`. It binds the frozen source SHA, `.next/BUILD_ID`, build completion `CLOCK_BOOTTIME` and comparable monotonic clock, and pass/exit-code/log-hash evidence for every static gate. The static command deliberately exits **75** and reports `await-runtime`; it is collection/build evidence only and can never report overall pass or `FULL_PASS`.

### Runtime cold-restart/E2E phase

After static exits 75, the operator/main must cold-restart the backend and production Next server externally, with no intervening rebuild. Both processes must inherit the stamped `MVP_ACCEPTANCE_SOURCE_SHA256` and `MVP_ACCEPTANCE_BUILD_ID`; the Next process must be bound to `127.0.0.1:3005`. Set `MVP_BACKEND_PID` and `MVP_FRONTEND_PID` to the actual service PIDs. Runtime verifies the static stamp and logs, unchanged source SHA and current `.next/BUILD_ID`, backend/frontend process start ticks later than build completion, and that the frontend PID owns the `127.0.0.1:3005` `/proc/net/tcp` listener inode through its `/proc/<pid>/fd` socket link. A `next-server (v16.2.4)` process title is accepted only with those environment, start-time, and socket-ownership checks; argv flags or a successful port connection alone are insufficient.

```bash
export MVP_DETERMINISTIC_PHASE=runtime
export MVP_ACCEPTANCE_RUN_ID=<the exact id printed by static>
bash scripts/run_mvp_acceptance.sh deterministic
```

Runtime does not run backend tests, frontend tests, or a build. It requires `MVP_E2E_ADMIN_USERNAME`, `MVP_E2E_ADMIN_PASSWORD`, and `MVP_E2E_DOCUMENT_JSON`; the JSON must be the canonical sample from `content_packs/qingyun_trial_mvp/` and include `pack.yaml`. The sample now declares `schema_version: 4`, so the browser run must publish that document and bind engine rules 3: the assisted playthrough asserts the owner-only `action-affordances` projection reports `submit_token_quest` complete and never exposes `plot_beats_fired`. A schema-3 document still publishes, but it fails this gate by design. It then runs the existing external production frontend with Playwright external-server mode forced. MVP authoring, fast/assisted-evidence player playthrough, and recovery specs run across Chromium, Mobile Chrome, Mobile Safari, and Tablet; at least 16 tests must execute with no skips. Trace, screenshots, and video are disabled to avoid capturing credentials or tokens. Runtime exits 0 and reports overall deterministic pass only if its E2E gates succeed and both phases have the same source/build evidence. The script never launches a replacement server.

## Real model mode

```bash
bash scripts/run_mvp_acceptance.sh real
```

This mode is disabled unless `MVP_REAL_ACCEPTANCE_AUTHORIZED=1` is explicitly supplied. It fails before HTTP if any host, `/proc`, source, database, account, model, rate, version, ledger, or balance check fails. The backend PID must own every `127.0.0.1:8000` listener inode; an unowned same-endpoint/reuseport listener is rejected. PID/socket ownership is checked during preflight and rechecked before every turn. It inspects only selected environment fields from `/proc/<MVP_BACKEND_PID>/environ`; unrelated environment values, secrets, and credentials are never printed.

Required runner configuration:

- `MVP_REAL_ACCEPTANCE_PACKAGE_ID`, `MVP_REAL_ACCEPTANCE_VERSION_ID`, and `MVP_REAL_ACCEPTANCE_VERSION`: the exact public published version to use.
- `MVP_REAL_ACCEPTANCE_MODEL=gpt-4o-2024-08-06`, plus explicit `MVP_REAL_ACCEPTANCE_RATE_IN_YUAN_PER_1K`, `MVP_REAL_ACCEPTANCE_RATE_OUT_YUAN_PER_1K`, and `MVP_REAL_ACCEPTANCE_INPUT_TOKEN_CAP` (1–16000).
- `MVP_REAL_ACCEPTANCE_LEDGER_PATH`: one absolute shared path; `MVP_REAL_ACCEPTANCE_BUDGET_YUAN=100` exactly.
- `MVP_REAL_PLAYER_USERNAME`, `MVP_REAL_PLAYER_EMAIL`, and `MVP_REAL_PLAYER_PASSWORD`: a fresh normal-player account. The account must not already exist; signup conflicts are not silently converted into logins.

The backend process must independently expose matching `COST_LEDGER_ACCEPTANCE_MODE=1`, `COST_LEDGER_PATH`, `COST_LEDGER_BUDGET_YUAN=100`, `COST_LEDGER_MODEL`, rates, and input cap; production APP_ENV; explicit OpenAI mode and the same exact model for the global route and all five stages; an OpenAI key; and no custom base URL. Its running database must still be the dedicated test database. The existing ledger and stable `.lock` file must already exist as root-owned regular files without group/world write, live outside all frozen source roots (for example under `.omo/evidence/mvp/` or at an external stable path), have a matching 100-CNY authorization/identity, contain no unsettled reservation, and have enough balance for at least one maximum reserved dispatch. The runner reads that ledger under a shared lock and never creates, resets, or edits it. Its initial ledger identity is pinned before HTTP activity; a changed ID is rejected before the first turn POST. It rechecks the same ledger identity/balance and absence of unsettled reservations before every turn and at the end.

After preflight, the runner uses only normal authenticated public endpoints: signup/login/identity, public catalog, published-version instantiate, player turn, owner session snapshot, and read-only turn-status. It creates ten fresh sessions for five expected success scripts and five expected failure scripts, records redacted JSONL evidence, and computes nearest-rank P95 over every raw player-turn attempt. A "continue moving" step is skipped when the previous move already completed, so the raw attempt count is script-defined rather than a fixed 61. A scenario counts as a match only when it has no issue, completes every scripted step, and reaches the expected terminal status and reason; the exact logical tick is recorded in `actual` for evidence but is not a pass condition, because it shifts with model step classification and world-event interruption (timing is independently bounded by the 120-second per-attempt rule and the P95 gate). At least 9 of 10 scenarios must match (the 5/5 expectations remain unchanged). Each attempt has a 120-second boundary; P95 must be at most 60 seconds and at least 30 attempts must be recorded. A possibly sent turn POST is never repeated with the same key: recovery uses read-only turn-status polling, and unresolved outcomes remain pending.

A completed machine run reports `runner_status=pending-review`, not `passed`, until the separate human safety and text-quality review is completed. Real-mode collection exits **75** while that review is pending; neither the CLI nor the wrapper can turn machine metrics alone into a success exit or overall acceptance approval. Missing configuration exits 2; failed machine gates exit nonzero. No paid/model HTTP call is made by either mode unless the operator explicitly invokes `real` with the authorization flag and every real-mode preflight gate succeeds.

## No execution performed here

These files define the future remote runner only. Creating or statically checking them does not execute pytest, builds, E2E, remote actions, signup, gameplay turns, or real model calls. The acceptance status remains unevaluated until the approved remote workflow is run.

## Backend provider contract gate (R2)

The paid-acceptance gate no longer names one hardcoded official OpenAI snapshot.
Setting an absolute `COST_LEDGER_PROVIDER_CONTRACT_PATH` makes the backend load
a frozen, credential-free contract (`llm_rpg/core/provider_contract.py`) and
derive the dispatch identity, the admission cap bound, and the CNY rates from
it:

- the contract must be closed (unknown fields refused) and every billing fact
  must be documented; anything listed in `not_documented` or left null refuses
  dispatch with `COST_LEDGER_PROVIDER_CONTRACT_INCOMPLETE`, so an incomplete
  contract cannot spend money;
- provider, endpoint, model and both rates must match the configured values,
  otherwise `COST_LEDGER_PROVIDER_UNSUPPORTED` / `COST_LEDGER_MODEL_MISMATCH` /
  `COST_LEDGER_RATE`;
- the ledger authorization is written as version 3 with `provider_id`,
  `endpoint` and the contract file digest; the smoke entry refuses a ledger
  whose v3 identity differs, and refuses any unknown authorization version;
- rates in the contract are CNY per 1,000,000 tokens (the providers' published
  unit) and are converted to per-1,000 for the ledger; the reservation uses the
  higher of the input/cached and output/reasoning rates;
- a response whose `model` is outside `response_model_ids`, or a usage object
  that lacks a declared field (or reports no tokens at all), settles the full
  reservation as unknown and fails closed instead of billing zero;
- gaps and identity are checked whenever a contract is configured, not only in
  acceptance mode, so enabling a ledger alone cannot bypass an incomplete
  contract;
- both loaders (backend and `scripts/run_mvp_smoke.py`) reject the same files:
  closed key sets, a closed `not_documented` vocabulary, an HTTPS-only evidence
  list, and a chat path ending in `/chat/completions`.

Without the variable the previous official-OpenAI path is unchanged. The same
frozen file is what `scripts/run_mvp_smoke.py` validates offline.

## Controlled single-turn smoke entry (R2)

`scripts/run_mvp_smoke.py` is the explicit, controlled smoke entry for the real
model gate. It exists because the ten-game runner cannot honestly be pointed at
a single turn: this entry has exactly one turn path, no retry loop and no second
idempotency key.

```bash
# Preflight only: validate the frozen contract and the shared ledger headroom.
backend/.venv/bin/python scripts/run_mvp_smoke.py --contract /private/provider-contract.json \
    --ledger /private/cost-ledger.json --budget-yuan 100 --dry-run
# One real turn (only after R0B closes and R2 replaces the OpenAI-only gate):
backend/.venv/bin/python scripts/run_mvp_smoke.py --contract /private/provider-contract.json \
    --ledger /private/cost-ledger.json --budget-yuan 100 --execute \
    --expected-backend-ledger /private/cost-ledger.json \
    --base-url http://127.0.0.1:8000 --credentials-file /private/smoke-credentials.json \
    --story-package-id qingyun_trial_mvp --version-id <published-version-uuid> \
    --evidence-dir <run-dir>/smoke
```

- The contract is a credential-free JSON file frozen by R0B: provider id/display
  name/HTTPS base URL/chat path, exact API model id plus the accepted response
  model ids, context and max-output caps, all four CNY rates **per 1,000,000
  tokens** (`rates_yuan_per_million`, the provider's published unit), usage field
  names, thinking switch, rate-limit/idempotency facts, and the evidence sources
  with retrieval time and content hash. Unknown fields are rejected and every
  field is required; there is no default and no model substitution. Credentials,
  queries and fragments in the provider URL are rejected, and the backend URL
  must be a bare loopback origin.
- `--dry-run` validates structure, the dispatch facts and that the ledger can
  fund one worst-case turn (context cap at the highest rate + max output + any
  minimum charge). It never opens a socket.
- `--execute` additionally requires every dispatch-critical fact
  (`usage.*`, thinking switch, rate-limit/idempotency behaviour) to be
  documented, `--expected-backend-ledger` to name the backend's own shared
  ledger, that ledger to already carry a matching acceptance identity
  (model/provider/endpoint/rates), and the cumulative budget to be exactly
  100 CNY. A private empty ledger at another path is refused.
- The identity check reads `GET /game/sessions/{id}/turn-status`, whose `model`
  field is written by the turn itself: after narration the turn service stores
  the real response model inside the generation-checked `turn_result_v1` snapshot
  of that turn's `player_turn` event. The endpoint only accepts a snapshot whose
  `transaction_id` and `generation` match the committed claim, so a reclaimed
  attempt cannot inherit an earlier generation's evidence and failed calls never
  contribute a model. A committed receipt without that value fails as
  `identity-unverified` instead of passing.
- The turn key is written to `<evidence-dir>/smoke-key.json` (0600) **before**
  the POST; a later run with a persisted key refuses to start a new turn and
  must reconcile the original key instead. Any error after preflight is
  reported as unresolved (exit 3), never as a preflight refusal.
- It submits exactly one turn, polls the receipt by that key, and fails
  verification when the receipt is not committed, does not name the dispatched
  model, leaves a reservation unsettled, spends above the frozen worst case, or
  reports a model outside the frozen mapping.
- Exit codes: `0` ok, `2` preflight refusal, `3` unresolved (unknown/pending
  receipt or a transport failure after the turn may have been accepted),
  `4` post-turn verification failure. Until R0B supplies the contract, only
  `--dry-run` can run and `--execute` stays blocked.
