export type ApiError = { error: { code: string; summary: string; details: unknown } };

function cookie(name: string): string {
  const found = document.cookie.split("; ").find((item) => item.startsWith(`${name}=`));
  return found ? decodeURIComponent(found.split("=").slice(1).join("=")) : "";
}

async function errorSummary(response: Response): Promise<string> {
  const body = await response.text();
  if (!body.trim()) return `HTTP ${response.status}`;
  try {
    const parsed = JSON.parse(body) as ApiError & { detail?: unknown; message?: unknown };
    if (typeof parsed.error?.summary === "string") return parsed.error.summary;
    if (typeof parsed.detail === "string") return parsed.detail;
    if (typeof parsed.message === "string") return parsed.message;
  } catch {
    // Development proxies and upstream 500 responses may be plain text.
  }
  return body.trim().slice(0, 240);
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (init.method && !["GET", "HEAD"].includes(init.method)) headers.set("X-CSRF-Token", cookie("quant_csrf"));
  const response = await fetch(`/api/v1${path}`, { ...init, headers, credentials: "same-origin" });
  if (!response.ok) {
    throw new Error(await errorSummary(response));
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export type Task = { task_id: string; task_type?: string; status: string; phase: string; progress: number; experiment_id?: string; created_at_utc: string; error?: { summary: string } };
export type Strategy = { strategy_id: string; name: string; description: string; archived: boolean; current_version_id?: string; updated_at_utc: string };
export type Experiment = { experiment_id: string; task_id?: string; strategy_version_id?: string; data_snapshot_id: string; metrics: Record<string, string>; deterministic_result_hash: string; benchmark_instrument_id: string; created_at_utc: string; producer_git_sha?: string; producer_code_hash?: string; environment_lock_sha256?: string; engine_version?: string; archive?: ArchiveAttempt | null };
export type TradePoint = { instrument_id: string; event_type: "signal" | "execution" | "rejection"; event_date: string; signal_date: string | null; execution_date: string | null; side: "buy" | "sell" | null; action: "open" | "add" | "reduce" | "close" | "buy" | "sell" | "unknown"; price: string | null; quantity: number | null; order_id: string | null; fill_id: string | null; order_status: string | null; rejection_code: string | null; position_before: string | null; position_after: string | null };
export type TradePointInstrument = { instrument_id: string; point_count: number; first_date: string; last_date: string };
export type TradePointsResponse = { experiment_id: string; data_snapshot_id: string; total: number; instruments: TradePointInstrument[]; items: TradePoint[] };
export type ArchiveAttempt = { archive_attempt_id: string; status: string; target: string; created_at_utc: string };
export type ReplayRecord = { replay_id: string; task_id: string; engine_version: string; expected_hash: string; replay_hash: string; hash_matched: boolean; ran_at_utc: string };
export type Bar = { trade_date: string; open: string; high: string; low: string; close: string; prev_close: string | null; volume: number; turnover: string | null; trading_status: string; upper_limit: string | null; lower_limit: string | null; limit_hit: string; is_st: boolean; adjustment_factor: string | null; adjustment_policy: string | null };
export type BarsResponse = { instrument: { instrument_id: string; exchange: string; local_code: string; name: string; asset_type: string; is_st: boolean } | null; price: string; coverage: { start_date: string; end_date: string }; items: Bar[] };
export type Comparison = { experiments: { experiment_id: string; deterministic_result_hash: string; benchmark_instrument_id: string; metrics: Record<string, string>; created_at_utc: string }[]; dates: string[]; series: Record<string, (string | null)[]> };

export type Lifecycle = { strategy_version_id: string; status: string; state_revision: number; latest_evaluation_id?: string | null; reason: string; updated_at_utc: string };
export type LifecycleEvent = { event_id: string; strategy_version_id: string; from_status: string; to_status: string; state_revision: number; actor_type: string; actor_id: string; evaluation_id?: string | null; portfolio_version_id?: string | null; reason: string; occurred_at_utc: string };
export type StrategyVersion = Strategy & { strategy_version_id?: string; version_number?: number; source?: string; source_sha256?: string; execution_mode?: string; parameter_schema?: Record<string, unknown>; default_parameters?: Record<string, unknown>; parent_strategy_version_id?: string | null; lineage_kind?: string; created_at_utc?: string };
export type Evaluation = { evaluation_id: string; strategy_version_id: string; policy_version: string; calculator_version: string; input_sha256: string; metrics: Record<string, any>; gates: Array<Record<string, any>>; score?: string | null; score_components?: Record<string, any>; verdict: string; status: string; runs?: Array<Record<string, any>>; created_at_utc?: string };
export type PortfolioMember = { strategy_version_id: string; mode: "shadow" | "paper"; target_weight: string | number; min_weight: string | number; max_weight: string | number; required: boolean; source_experiment_id?: string | null; data_snapshot_id?: string | null; target_artifact_sha256?: string | null };
export type PortfolioVersion = { portfolio_version_id: string; portfolio_id: string; version_number: number; mode: "draft" | "active" | "retired"; allocator: Record<string, any>; risk_config: Record<string, any>; execution_rule_version: string; fee_version: string; config_sha256: string; members: PortfolioMember[]; created_at_utc?: string };
export type Portfolio = { portfolio_id: string; name: string; description: string; status: string; current_version_id?: string | null; current_version?: PortfolioVersion | null; paper_account_id?: string | null; updated_at_utc?: string };
export type PortfolioRun = { portfolio_run_id: string; portfolio_id: string; portfolio_version_id: string; task_id?: string; data_snapshot_id: string; mode: "shadow" | "paper"; start_date: string; end_date: string; status: string; risk_decision?: string; block_reason?: string | null; input_sha256?: string; output_sha256?: string; account_reconciled?: boolean; paper_account?: Record<string, any>; allocations?: Array<Record<string, any>>; risk_events?: Array<Record<string, any>>; created_at_utc?: string };
export type PaperAccount = { account_id: string; owner_id: string; status: string; portfolio_id?: string | null; initial_cash: string; cash: string; available_cash: string; current_trade_date?: string | null; updated_at_utc: string };
export type PaperFact = Record<string, any>;
export type PaperSchedule = { account_id: string; enabled: boolean; run_time: string; timezone: string; last_scheduled_trade_date?: string | null };
export type SnapshotQuality = { data_snapshot_id: string; quality_status: string; reconciliation_status: string; critical_conflict_count: number; warning_count: number; quality_report_hash?: string | null; paper_allowed: boolean };
export type DataReconciliationFinding = { finding_id: string; reconciliation_id: string; row_key: string; field: string; severity: "critical" | "warning"; primary_value?: string | null; secondary_value?: string | null; message: string };
export type DataReconciliation = { reconciliation_id: string; dataset: string; start_date: string; end_date: string; primary_version_id: string; secondary_version_id: string; primary_manifest_sha256: string; secondary_manifest_sha256: string; rules_version: string; compared_row_count: number; critical_conflict_count: number; warning_count: number; result_sha256: string; status: string; created_at_utc: string; findings?: DataReconciliationFinding[] };

export function currentPaperAccount(): Promise<PaperAccount> { return api<PaperAccount>("/paper/accounts/current"); }
export function paperFacts(accountId: string, fact: "snapshots" | "positions" | "orders" | "fills" | "ledger" | "reconciliations"): Promise<{ items: PaperFact[] }> { return api(`/paper/accounts/${accountId}/${fact}`); }
export function paperSchedule(accountId: string): Promise<PaperSchedule> { return api(`/paper/accounts/${accountId}/schedule`); }
export function updatePaperSchedule(accountId: string, payload: Omit<PaperSchedule, "account_id" | "last_scheduled_trade_date">): Promise<PaperSchedule> { return api(`/paper/accounts/${accountId}/schedule`, { method: "PUT", body: JSON.stringify(payload) }); }
export function reconcilePaperAccount(accountId: string, tradeDate: string): Promise<PaperFact> { return api(`/paper/accounts/${accountId}/reconcile`, { method: "POST", body: JSON.stringify({ trade_date: tradeDate }) }); }
export function snapshotQuality(snapshotId: string): Promise<SnapshotQuality> { return api(`/data/snapshots/${snapshotId}/quality`); }
export function dataReconciliations(): Promise<{ items: DataReconciliation[] }> { return api("/data/reconciliations"); }
export function dataReconciliation(reconciliationId: string): Promise<DataReconciliation> { return api(`/data/reconciliations/${reconciliationId}`); }
export function experimentTradePoints(experimentId: string): Promise<TradePointsResponse> { return api(`/experiments/${experimentId}/trade-points`); }

export async function idempotent<T>(path: string, key: string): Promise<T> {
  return api<T>(path, { method: "POST", headers: { "Idempotency-Key": key } });
}

export function replayKey(experimentId: string): string {
  return `replay:${experimentId}`;
}

export function archiveKey(experimentId: string): string {
  return `archive:${experimentId}`;
}
