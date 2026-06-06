export interface AccountSummary {
  account_id: string | null;
  balance: number;
  nav: number;
  unrealised_pnl: number;
  margin_used: number;
  margin_available: number;
  open_trade_count: number;
  currency: string;
  drawdown_pct: number;
}

export interface Position {
  instrument: string;
  long_units: number;
  short_units: number;
  net_units: number;
  unrealised_pnl: number;
  pl: number;
}

export interface OpenTrade {
  trade_id: string;
  instrument: string;
  units: number;
  open_time: string;
  price: number;
  unrealised_pnl: number;
  stop_loss: number | null;
  take_profit: number | null;
}

export interface Strategy {
  id: number;
  name: string;
  family: string;
  lifecycle_stage: string;
  promoted_at: string | null;
  retired_at: string | null;
  retired_reason: string | null;
  backtest_sharpe: number | null;
  backtest_pf: number | null;
  backtest_wfe: number | null;
  backtest_sortino: number | null;
  live_sharpe: number | null;
  live_pf: number | null;
  live_sortino: number | null;
  mc_prob_profit: number | null;
  mc_risk_of_ruin: number | null;
  mc_mean_sharpe: number | null;
  cpcv_deflated_sharpe: number | null;
  cpcv_prob_of_loss: number | null;
  cpcv_mean_sharpe: number | null;
  best_overlay: string | null;
  overlay_results: Record<string, unknown> | null;
  meta_labeling_sharpe: number | null;
  pairs: string[];
  parameters: Record<string, unknown>;
  pair_parameters: Record<string, Record<string, unknown>>;
  pair_metrics: Record<string, { sharpe: number; pf: number; trades: number; pnl: number; win_rate: number }> | null;
  fitness_score: number | null;
  best_ever_fitness: number | null;
  fitness_history: Array<{ cycle: number; score: number; timestamp: string }> | null;
  enhancement_stage: string | null;
  stagnant_cycles: number | null;
  enhancements_applied: Array<{
    stage: string;
    cycle: number;
    fitness_before: number;
    fitness_after: number;
    kept: boolean;
    version: string;
  }> | null;
  best_session: Record<string, string> | null;
  best_days: Record<string, number[]> | null;
  version: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface PairBreakdown {
  pair: string;
  parameters: Record<string, unknown>;
  param_overrides: number;
  overridden_params: Record<string, unknown>;
  session: string | null;
  overlay: string | null;
  has_ml_model: boolean;
  sharpe: number | null;
  pf: number | null;
  trades: number | null;
  pnl: number | null;
  win_rate: number | null;
  fitness: number | null;
  fitness_stage: string | null;
  wfe: number | null;
  mc: { prob_profit: number; risk_of_ruin: number; mean_sharpe: number } | null;
  cpcv: { deflated_sharpe: number; prob_of_loss: number; mean_sharpe: number } | null;
}

export interface StrategyVersion {
  version: string;
  fitness_score: number | null;
  enhancement_stage: string | null;
  change_description: string | null;
  created_at: string | null;
}

export interface Trade {
  id: number;
  timestamp: string;
  pair: string;
  direction: string;
  entry_price: number;
  exit_price: number | null;
  stop_loss: number | null;
  take_profit: number | null;
  units: number;
  pnl: number | null;
  spread_at_entry: number | null;
  strategy_id: number | null;
  strategy_name: string | null;
  regime: string | null;
  mfe: number | null;
  mae: number | null;
  status: string;
  oanda_trade_id: string | null;
  closed_at: string | null;
}

export interface PerformanceRecord {
  id: number;
  date: string;
  strategy_id: number | null;
  pair: string | null;
  trades_count: number;
  wins: number;
  losses: number;
  gross_pnl: number;
  net_pnl: number;
  sharpe_ratio: number | null;
  profit_factor: number | null;
  max_drawdown: number | null;
  win_rate: number | null;
  avg_win: number | null;
  avg_loss: number | null;
  expectancy: number | null;
}

export interface ResearchItem {
  id: number;
  direction: string;
  priority: number;
  status: string;
  strategy_family: string | null;
  created_at: string;
  completed_at: string | null;
  result_notes: string | null;
}

export interface PairExposure {
  instrument: string;
  exposure: number;
}

export interface RiskMetrics {
  balance: number;
  nav: number;
  drawdown_pct: number;
  margin_used: number;
  margin_available: number;
  margin_utilization_pct: number;
  open_trade_count: number;
  pair_exposures: PairExposure[];
  total_unrealised_pnl: number;
  is_paused: boolean;
}

export interface ServiceStatus {
  name: string;
  display_name: string;
  unit_type: string;
  active_state: string;
  sub_state: string;
  uptime: string | null;
  memory_bytes: number | null;
}

export interface Notification {
  id: number;
  title: string;
  body: string | null;
  priority: string;
  category: string | null;
  read: boolean;
  created_at: string;
}

export interface ApprovalRequest {
  id: number;
  action_type: string;
  strategy_id: number;
  strategy_name: string;
  from_stage: string | null;
  to_stage: string | null;
  context_json: Record<string, unknown> | null;
  status: string;
  created_at: string;
  resolved_at: string | null;
  resolved_by: string | null;
}

export interface TradingStatus {
  is_paused: boolean;
  paused_since: string | null;
}

export interface PerformanceSummary {
  period: string;
  pair: string | null;
  strategy_id: number | null;
  total_trades: number;
  wins: number;
  losses: number;
  win_rate: number | null;
  gross_pnl: number;
  profit_factor: number | null;
  max_drawdown: number | null;
  avg_win: number | null;
  avg_loss: number | null;
  expectancy: number | null;
}

export interface WSEvent<T = unknown> {
  type: string;
  data: T;
  ts: string;
}
