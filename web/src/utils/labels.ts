const UI_LABELS: Record<string, string> = {
  active: "启用",
  add: "加仓",
  accepted: "已接受",
  archived: "已归档",
  backtest: "回测",
  blocked: "已阻断",
  cancelled: "已取消",
  close: "平仓",
  check: "需检查",
  control_plane: "控制平面",
  completed: "已完成",
  critical: "关键冲突",
  degraded: "已降级",
  draft: "草稿",
  error: "错误",
  fail: "未通过",
  failed: "失败",
  idea: "构想",
  inactive: "未启用",
  live: "实盘（不可用）",
  local: "本地",
  loading: "加载中",
  matched: "匹配",
  mismatch: "不匹配",
  not_applicable: "不适用",
  open: "开仓",
  paper: "Paper",
  pass: "通过",
  passed: "通过",
  pending: "等待中",
  queued: "排队中",
  ready: "就绪",
  rejected: "已拒绝",
  reduce: "减仓",
  research: "研究中",
  required: "必选",
  retired: "已退役",
  running: "运行中",
  shadow: "Shadow",
  success: "成功",
  warning: "告警",
  validated: "已验证",
  unknown: "未知",
};

const TASK_TYPE_LABELS: Record<string, string> = {
  archive: "实验归档",
  backtest: "回测",
  evaluation: "策略评估",
  portfolio_run: "组合运行",
  replay: "实验重放",
};

const LINEAGE_LABELS: Record<string, string> = {
  manual: "手工创建",
  mutation: "基于旧版本修改",
  derived: "派生版本",
};

const FACT_LABELS: Record<string, string> = {
  account_id: "账户 ID",
  acquired_today: "当日新增",
  actual_cash: "实际现金",
  available_cash: "可用资金",
  cash: "现金",
  cash_delta: "现金变动",
  cash_difference: "现金差额",
  code: "账本代码",
  commission: "佣金",
  created_at_utc: "创建时间",
  data_snapshot_id: "数据快照 ID",
  details: "差异详情",
  entry_id: "账本分录 ID",
  expected_cash: "预期现金",
  fill_id: "成交 ID",
  filled_quantity: "已成交数量",
  input_sha256: "输入哈希",
  instrument_id: "证券 ID",
  ledger_entry_id: "账本分录 ID",
  market_price: "市价",
  market_value: "市值",
  mode: "运行模式",
  notional: "成交金额",
  order_id: "订单 ID",
  output_sha256: "输出哈希",
  paper_account_id: "Paper 账户 ID",
  portfolio_run_id: "组合运行 ID",
  position_difference_count: "持仓差异数",
  price: "成交价格",
  quantity: "数量",
  quantity_delta: "数量变动",
  reconciliation_id: "对账 ID",
  result_sha256: "对账结果哈希",
  side: "方向",
  stamp_tax: "印花税",
  status: "状态",
  terminal_code: "终止原因",
  total_equity: "总资产",
  total_quantity: "总数量",
  total: "总数量",
  trade_date: "交易日",
  transfer_fee: "过户费",
  sellable: "可卖数量",
};

const METRIC_LABELS: Record<string, string> = {
  annual_return: "年化收益",
  annualized_return: "年化收益",
  annualized_volatility: "年化波动率",
  cumulative_return: "累计收益",
  fees: "费用",
  maximum_drawdown: "最大回撤",
  observations: "观察数",
  rejection_rate: "拒单率",
  sharpe: "Sharpe",
  sortino: "Sortino",
  total_fees: "总费用",
  turnover: "换手率",
  volatility: "波动率",
};

const ARTIFACT_LABELS: Record<string, string> = {
  fills: "成交",
  journal: "运行日志",
  ledger: "账本",
  orders: "订单",
  positions: "持仓",
  rejections: "拒单",
};

const PERCENT_METRICS = new Set([
  "annual_return",
  "annualized_return",
  "annualized_volatility",
  "cumulative_return",
  "current_drawdown",
  "downside_volatility",
  "max_drawdown",
  "maximum_drawdown",
  "rejection_rate",
  "total_return",
  "turnover",
  "volatility",
  "win_rate",
]);

const MONEY_METRICS = new Set(["fees", "slippage_cost", "total_fees"]);
const COUNT_METRICS = new Set(["max_drawdown_days", "observations", "positions"]);

export function uiLabel(value: unknown): string {
  const normalized = String(value ?? "").trim();
  if (!normalized) return "未知";
  return UI_LABELS[normalized.toLowerCase()] ?? normalized;
}

export function lifecycleLabel(value: unknown): string {
  return uiLabel(value);
}

export function taskTypeLabel(value: unknown): string {
  const normalized = String(value ?? "").trim().toLowerCase();
  return TASK_TYPE_LABELS[normalized] ?? uiLabel(value);
}

export function lineageLabel(value: unknown): string {
  const normalized = String(value ?? "").trim().toLowerCase();
  return LINEAGE_LABELS[normalized] ?? uiLabel(value);
}

export function factLabel(value: string): string {
  const normalized = value.trim().toLowerCase();
  return FACT_LABELS[normalized] ?? uiLabel(value.replaceAll("_", " "));
}

export function formatFactValue(key: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (["status", "side", "mode", "decision", "risk_decision"].includes(key)) {
    return uiLabel(value);
  }
  return String(value);
}

export function metricLabel(value: string): string {
  return METRIC_LABELS[value.trim().toLowerCase()] ?? uiLabel(value.replaceAll("_", " "));
}

export function artifactLabel(value: string): string {
  return ARTIFACT_LABELS[value.trim().toLowerCase()] ?? uiLabel(value.replaceAll("_", " "));
}

function metricNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

export function formatMetricValue(key: string, value: unknown): string {
  const normalized = key.trim().toLowerCase();
  const parsed = metricNumber(value);
  if (parsed === null) return "暂无";
  if (PERCENT_METRICS.has(normalized)) {
    return `${new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(parsed * 100)}%`;
  }
  if (MONEY_METRICS.has(normalized)) {
    return `¥${new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(parsed)}`;
  }
  if (COUNT_METRICS.has(normalized)) {
    return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 }).format(parsed);
  }
  if (["sharpe", "sortino", "calmar", "information_ratio"].includes(normalized)) {
    return new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(parsed);
  }
  return String(value);
}
