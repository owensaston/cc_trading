export type ApiError = { error: { code: string; summary: string; details: unknown } };

function cookie(name: string): string {
  const found = document.cookie.split("; ").find((item) => item.startsWith(`${name}=`));
  return found ? decodeURIComponent(found.split("=").slice(1).join("=")) : "";
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  if (init.method && !["GET", "HEAD"].includes(init.method)) headers.set("X-CSRF-Token", cookie("quant_csrf"));
  const response = await fetch(`/api/v1${path}`, { ...init, headers, credentials: "same-origin" });
  if (!response.ok) {
    const body = (await response.json()) as ApiError;
    throw new Error(body.error?.summary || `HTTP ${response.status}`);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export type Task = { task_id: string; task_type?: string; status: string; phase: string; progress: number; experiment_id?: string; created_at_utc: string; error?: { summary: string } };
export type Strategy = { strategy_id: string; name: string; description: string; archived: boolean; current_version_id?: string; updated_at_utc: string };
export type Experiment = { experiment_id: string; metrics: Record<string, string>; deterministic_result_hash: string; benchmark_instrument_id: string; created_at_utc: string; producer_git_sha?: string; producer_code_hash?: string; environment_lock_sha256?: string; engine_version?: string; archive?: ArchiveAttempt | null };
export type ArchiveAttempt = { archive_attempt_id: string; status: string; target: string; created_at_utc: string };
export type ReplayRecord = { replay_id: string; task_id: string; engine_version: string; expected_hash: string; replay_hash: string; hash_matched: boolean; ran_at_utc: string };
export type Bar = { trade_date: string; open: string; high: string; low: string; close: string; prev_close: string | null; volume: number; turnover: string | null; trading_status: string; upper_limit: string | null; lower_limit: string | null; limit_hit: string; is_st: boolean; adjustment_factor: string | null; adjustment_policy: string | null };
export type BarsResponse = { instrument: { instrument_id: string; exchange: string; local_code: string; name: string; asset_type: string; is_st: boolean } | null; price: string; coverage: { start_date: string; end_date: string }; items: Bar[] };
export type Comparison = { experiments: { experiment_id: string; deterministic_result_hash: string; benchmark_instrument_id: string; metrics: Record<string, string>; created_at_utc: string }[]; dates: string[]; series: Record<string, (string | null)[]> };

export type Lifecycle = { strategy_version_id: string; status: string; state_revision: number; latest_evaluation_id?: string | null; reason: string; updated_at_utc: string };
export type LifecycleEvent = { event_id: string; strategy_version_id: string; from_status: string; to_status: string; state_revision: number; actor_type: string; actor_id: string; evaluation_id?: string | null; portfolio_version_id?: string | null; reason: string; occurred_at_utc: string };
export type StrategyVersion = Strategy & { strategy_version_id?: string; version_number?: number; source?: string; source_sha256?: string; execution_mode?: string; parameter_schema?: Record<string, unknown>; default_parameters?: Record<string, unknown>; parent_strategy_version_id?: string | null; lineage_kind?: string; created_at_utc?: string };
export type Evaluation = { evaluation_id: string; strategy_version_id: string; policy_version: string; calculator_version: string; input_sha256: string; metrics: Record<string, any>; gates: Array<Record<string, any>>; score?: string | null; score_components?: Record<string, any>; verdict: string; status: string; runs?: Array<Record<string, any>>; created_at_utc?: string };
export type PortfolioMember = { strategy_version_id: string; mode: "shadow" | "paper"; target_weight: string | number; min_weight: string | number; max_weight: string | number; required: boolean };
export type PortfolioVersion = { portfolio_version_id: string; portfolio_id: string; version_number: number; mode: "draft" | "active" | "retired"; allocator: Record<string, any>; risk_config: Record<string, any>; execution_rule_version: string; fee_version: string; config_sha256: string; members: PortfolioMember[]; created_at_utc?: string };
export type Portfolio = { portfolio_id: string; name: string; description: string; status: string; current_version_id?: string | null; current_version?: PortfolioVersion | null; paper_account_id?: string | null; updated_at_utc?: string };
export type PortfolioRun = { portfolio_run_id: string; portfolio_id: string; portfolio_version_id: string; task_id?: string; data_snapshot_id: string; mode: "shadow" | "paper"; start_date: string; end_date: string; status: string; risk_decision?: string; block_reason?: string | null; input_sha256?: string; output_sha256?: string; account_reconciled?: boolean; paper_account?: Record<string, any>; allocations?: Array<Record<string, any>>; risk_events?: Array<Record<string, any>>; created_at_utc?: string };

export async function idempotent<T>(path: string, key: string): Promise<T> {
  return api<T>(path, { method: "POST", headers: { "Idempotency-Key": key } });
}

export function replayKey(experimentId: string): string {
  return `replay:${experimentId}`;
}

export function archiveKey(experimentId: string): string {
  return `archive:${experimentId}`;
}
