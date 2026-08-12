# Milestone 6: strategy lifecycle, portfolios, Paper account and data quality

M6 closes the research-to-simulation control loop and establishes the Paper/data
quality implementation baseline. A strategy version is
evaluated as an immutable research asset, admitted through an explicit lifecycle
state machine, and can only enter an immutable portfolio version after the
server-side eligibility gates pass. Shadow and Paper are supported for local
simulation; LIVE remains explicitly unavailable.

## Delivered outcomes

### Strategy lifecycle and evaluation

- Lifecycle states: `IDEA`, `RESEARCH`, `BACKTEST`, `VALIDATED`, `SHADOW`,
  `PAPER`, `DEGRADED`, `REJECTED` and `RETIRED`.
- Lifecycle transitions are recorded as audit events and use an optimistic
  `state_revision` check. The API never accepts a direct status overwrite.
- Evaluation reports persist verdicts (`PASS`, `RESEARCH`, `REJECT`), role-level
  metrics, hard-gate results, missing-data explanations and reproducibility
  references. Missing metrics remain `null`/`N/A`, never zero.
- `VALIDATED`, `SHADOW` and `PAPER` transitions require the corresponding
  evaluation and approval evidence. Conflicts and failed gates return stable
  M6 error codes.

### Immutable multi-strategy portfolios

- `PortfolioVersion` stores the complete member set, target/min/max weights,
  required-member flags, cash reserve, allocator configuration, risk limits and
  rule versions. A change creates a new version; historical versions are not
  edited in place.
- The fixed-weight allocator produces strategy Sleeve targets, cash weight and
  eligibility decisions using decimal strings. Ineligible members fail closed.
- Portfolio runs persist input/output hashes, snapshot and portfolio-version
  references, risk decisions, blocking reasons, account reconciliation and
  per-member allocation results.
- `shadow` and `paper` runs are executed by the durable Worker through the
  existing task/SSE recovery path. No live broker adapter or order submission
  exists.

### Paper account and data quality baseline

- One owner has one active Paper account with fixed initial cash `200000.0000`;
  account facts, orders, fills, ledger entries and reconciliations are persisted
  append-only and are not stored in Redis.
- Paper members bind to a concrete strategy version, completed source experiment,
  data snapshot and target artifact hash. The Worker never resolves an implicit
  “latest experiment”.
- Multi-source reconciliation compares normalized exact values. Critical field
  conflicts block snapshot release and Paper readiness; non-critical differences
  remain warnings. Published snapshots are repaired by creating a new version.
- `GET /api/v1/experiments/{experiment_id}/trade-points` supports completed
  backtest/replay task detail. It returns signal, T+1 execution and rejection
  events, including position-based open/add/reduce/close semantics.

## Web workflow

The Vue workbench is organized as a research control plane:

1. Command Center summarizes lifecycle distribution, active/blocking tasks,
   snapshot health, evaluations and portfolio risk.
2. Strategy Center and Strategy Detail expose version lineage, lifecycle
   stepper, evaluation history and audit events. Transitions require a reason,
   evidence IDs and the current state revision.
3. Backtest Studio submits an idempotent task and links to the task/SSE detail.
4. Portfolio Center creates immutable versions and shows weight, cash and
   member-eligibility validation before submission.
5. Portfolio Run shows readiness, mode, hashes, allocations, risk events,
   account reconciliation and analysis availability.
6. Task Detail shows signal dates, T+1 execution dates, rejection reasons and
   open/add/reduce/close labels on the matching security's candlestick chart.

The UI is light-first with a dark-mode toggle. Shared status, metric, empty,
error, lifecycle, gate, audit and weight-editor components live under
`web/src/components`. The mobile breakpoint hides dangerous write operations
and keeps status/detail views readable.

## API additions

The M6 run/analysis surface is available under `/api/v1`:

```text
GET  /strategies/{strategy_id}/versions
GET  /strategies/{strategy_id}/lifecycle-events
GET  /strategy-versions/{strategy_version_id}/evaluations
GET  /portfolios/{portfolio_id}/runs
POST /portfolios/{portfolio_id}/runs
GET  /portfolios/{portfolio_id}/runs/{run_id}
GET  /portfolios/{portfolio_id}/runs/{run_id}/allocations
GET  /portfolios/{portfolio_id}/analytics
GET  /experiments/{experiment_id}/trade-points
```

All asynchronous writes return a task reference and use the existing
idempotency, owner check, CSRF and SSE recovery conventions. The M6 error codes
include `LIFECYCLE_GATE_FAILED`, `LIFECYCLE_REVISION_CONFLICT`,
`EVALUATION_INCOMPLETE`, `PORTFOLIO_VERSION_INVALID`,
`PORTFOLIO_MEMBER_NOT_ELIGIBLE`, `PORTFOLIO_RUN_BLOCKED`,
`PAPER_ACCOUNT_RECONCILIATION_FAILED` and `LIVE_EXECUTION_NOT_SUPPORTED`.

## Database and runtime changes

- `20260812_0007_m6_lifecycle_portfolio.py` adds lifecycle, evaluation and
  portfolio-version persistence.
- `20260812_0008_m6_evaluations.py` adds evaluation reports and gate details.
- `20260812_0009_m6_portfolio_runs.py` adds runs, allocations and risk events.
- `20260812_0010_paper_account.py` adds Paper account facts and reconciliation.
- `20260812_0011_data_quality.py` adds data reconciliation and snapshot quality.
- `quant.worker.service.WorkerService` handles `portfolio_run` tasks and stores
  fail-closed results when required inputs or reconciliation fail.
- OpenAPI and `web/src/generated/api.d.ts` are generated from the running API
  contract; do not hand-edit either file.

## Verification

From the repository root in PowerShell:

```powershell
& .\tools\check.ps1
```

Use `npm run check` for the Web type check, unit tests, build and generated API
type validation. Use `tools/check.ps1` for the full repository gate. Database
integration and browser E2E still require the local services and credentials
described in `AGENTS.md`.

## Known boundaries

- The Paper account is a deterministic local simulation account, not a broker
  account.
- LIVE is a reserved state only; no path creates an order or calls a broker.
- Portfolio analytics report `availability` and sample insufficiency rather than
  fabricating zeroes when data is unavailable.
- Legacy snapshots with `quality_status=unknown` remain readable for research and
  historical backtests, but cannot satisfy Paper readiness until reconciliation
  passes.
- Automatic scheduling, multi-user RBAC and AI strategy generation remain future
  milestones.
