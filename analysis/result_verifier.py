"""Backtest result verification and statistical validation.

Validates backtest results against known properties, statistical tests,
and cross-checks between different analysis methods.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
import structlog
from scipy import stats

log = structlog.get_logger(service="result_verifier")


@dataclass
class VerificationFinding:
    check_id: str          # e.g. "SANITY_001"
    severity: str          # "critical", "warning", "info"
    category: str
    message: str
    expected: str
    actual: str
    passed: bool


@dataclass
class VerificationReport:
    strategy_name: str
    timestamp: str = ""
    findings: list[VerificationFinding] = field(default_factory=list)
    checks_passed: int = 0
    checks_failed: int = 0
    overall_verdict: str = "VERIFIED"  # VERIFIED, SUSPICIOUS, FAILED

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_type": "result_verification",
            "strategy_name": self.strategy_name,
            "timestamp": self.timestamp,
            "overall_verdict": self.overall_verdict,
            "summary": {
                "checks_run": self.checks_passed + self.checks_failed,
                "passed": self.checks_passed,
                "failed": self.checks_failed,
            },
            "findings": [
                {
                    "check_id": f.check_id,
                    "severity": f.severity,
                    "category": f.category,
                    "message": f.message,
                    "expected": f.expected,
                    "actual": f.actual,
                    "passed": f.passed,
                }
                for f in self.findings
            ],
        }

    def to_human_readable(self) -> str:
        lines = [
            f"=== Result Verification: {self.strategy_name} ===",
            f"Verdict: {self.overall_verdict}",
            f"Passed: {self.checks_passed} | Failed: {self.checks_failed}",
            "",
        ]
        for f in self.findings:
            status = "PASS" if f.passed else "FAIL"
            lines.append(f"[{status}] {f.check_id}: {f.message}")
            if not f.passed:
                lines.append(f"    Expected: {f.expected}")
                lines.append(f"    Actual: {f.actual}")
            lines.append("")
        return "\n".join(lines)


class BacktestResultVerifier:
    """Validates backtest results against statistical tests and sanity checks."""

    def __init__(self, strategy_name: str, session: Any | None = None) -> None:
        self.strategy_name = strategy_name
        self.session = session

    def verify_all(
        self,
        result: Any,  # BacktestResult
        wf_result: Any | None = None,
        mc_result: dict[str, Any] | None = None,
        cpcv_result: dict[str, Any] | None = None,
    ) -> VerificationReport:
        report = VerificationReport(
            strategy_name=self.strategy_name,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        checks = [
            ("verify_metric_sanity", result),
            ("verify_trade_consistency", result),
            ("verify_pnl_reconciliation", result),
            ("verify_equity_curve", result),
            ("verify_statistical_significance", result),
        ]

        if wf_result is not None:
            checks.append(("verify_overfitting", wf_result))
        if mc_result is not None:
            checks.append(("verify_monte_carlo", mc_result))
        if cpcv_result is not None:
            checks.append(("verify_cpcv", cpcv_result))

        for method_name, data in checks:
            try:
                method = getattr(self, method_name)
                findings = method(data)
                report.findings.extend(findings)
            except Exception as exc:
                report.findings.append(VerificationFinding(
                    check_id=f"{method_name.upper()}_ERROR",
                    severity="warning",
                    category="verification_error",
                    message=f"Check failed: {exc}",
                    expected="Check completes",
                    actual=str(exc),
                    passed=False,
                ))

        for f in report.findings:
            if f.passed:
                report.checks_passed += 1
            else:
                report.checks_failed += 1

        if any(f.severity == "critical" and not f.passed for f in report.findings):
            report.overall_verdict = "FAILED"
        elif report.checks_failed > 0:
            report.overall_verdict = "SUSPICIOUS"
        else:
            report.overall_verdict = "VERIFIED"

        return report

    def verify_all_from_db(self, strat: Any) -> VerificationReport:
        """Convenience wrapper that builds a lightweight result from DB fields."""
        from analysis.backtester import BacktestResult
        result = BacktestResult(
            sharpe_ratio=getattr(strat, "backtest_sharpe", 0.0) or 0.0,
            profit_factor=getattr(strat, "backtest_pf", 0.0) or 0.0,
            win_rate=0.0,
            trade_count=0,
        )
        mc = None
        if getattr(strat, "mc_prob_profit", None) is not None:
            mc = {
                "prob_profit": strat.mc_prob_profit,
                "risk_of_ruin": getattr(strat, "mc_risk_of_ruin", 1.0) or 1.0,
            }
        wf = None
        if getattr(strat, "backtest_wfe", None) is not None:
            wf = {"wfe": strat.backtest_wfe}
        cpcv = None
        if getattr(strat, "cpcv_deflated_sharpe", None) is not None:
            cpcv = {
                "deflated_sharpe": strat.cpcv_deflated_sharpe,
                "prob_of_loss": getattr(strat, "cpcv_prob_of_loss", 1.0) or 1.0,
            }
        return self.verify_all(result, wf_result=wf, mc_result=mc, cpcv_result=cpcv)

    # ------------------------------------------------------------------
    # Individual verification methods
    # ------------------------------------------------------------------

    def verify_metric_sanity(self, result: Any) -> list[VerificationFinding]:
        findings = []

        # Sharpe ratio in reasonable range
        sharpe = getattr(result, "sharpe_ratio", 0.0)
        in_range = -5.0 <= sharpe <= 10.0
        findings.append(VerificationFinding(
            check_id="SANITY_001",
            severity="critical" if not in_range else "info",
            category="metric_sanity",
            message=f"Sharpe ratio: {sharpe:.4f}",
            expected="[-5.0, 10.0]",
            actual=f"{sharpe:.4f}",
            passed=in_range,
        ))

        # Profit factor > 0
        pf = getattr(result, "profit_factor", 0.0)
        pf_valid = pf >= 0 or pf == float("inf")
        findings.append(VerificationFinding(
            check_id="SANITY_002",
            severity="critical" if not pf_valid else "info",
            category="metric_sanity",
            message=f"Profit factor: {pf:.4f}" if pf != float("inf") else "Profit factor: inf (no losses)",
            expected=">= 0",
            actual=f"{pf}",
            passed=pf_valid,
        ))

        # Win rate in [0, 1]
        wr = getattr(result, "win_rate", 0.0)
        wr_valid = 0.0 <= wr <= 1.0
        findings.append(VerificationFinding(
            check_id="SANITY_003",
            severity="critical" if not wr_valid else "info",
            category="metric_sanity",
            message=f"Win rate: {wr:.4f}",
            expected="[0.0, 1.0]",
            actual=f"{wr:.4f}",
            passed=wr_valid,
        ))

        # Trade count >= 30 for statistical significance
        tc = getattr(result, "trade_count", 0)
        tc_valid = tc >= 30
        findings.append(VerificationFinding(
            check_id="SANITY_004",
            severity="warning" if not tc_valid else "info",
            category="metric_sanity",
            message=f"Trade count: {tc}",
            expected=">= 30",
            actual=str(tc),
            passed=tc_valid,
        ))

        # Suspiciously high Sharpe
        if 4.0 < sharpe <= 10.0:
            findings.append(VerificationFinding(
                check_id="SANITY_005",
                severity="warning",
                category="metric_sanity",
                message=f"Unusually high Sharpe ratio ({sharpe:.2f}) - possible overfitting",
                expected="< 4.0 for realistic strategies",
                actual=f"{sharpe:.4f}",
                passed=False,
            ))

        return findings

    def verify_trade_consistency(self, result: Any) -> list[VerificationFinding]:
        findings = []
        trades = getattr(result, "trades", [])

        if not trades:
            findings.append(VerificationFinding(
                check_id="TRADE_001",
                severity="warning",
                category="trade_consistency",
                message="No trades to verify",
                expected="At least 1 trade",
                actual="0",
                passed=False,
            ))
            return findings

        bad_timing = 0
        bad_sl_tp = 0
        bad_units = 0

        for t in trades:
            entry = getattr(t, "entry_time", None)
            exit_t = getattr(t, "exit_time", None)
            if entry and exit_t and exit_t < entry:
                bad_timing += 1

            direction = getattr(t, "direction", "")
            sl = getattr(t, "stop_loss", 0.0)
            tp = getattr(t, "take_profit", 0.0)
            ep = getattr(t, "entry_price", 0.0)

            if ep > 0 and sl > 0 and tp > 0:
                if direction == "long":
                    if not (sl < ep < tp):
                        bad_sl_tp += 1
                elif direction == "short":
                    if not (tp < ep < sl):
                        bad_sl_tp += 1

            units = getattr(t, "units", 0.0)
            if units <= 0:
                bad_units += 1

        findings.append(VerificationFinding(
            check_id="TRADE_002",
            severity="critical" if bad_timing > 0 else "info",
            category="trade_consistency",
            message=f"Trades with exit before entry: {bad_timing}/{len(trades)}",
            expected="0",
            actual=str(bad_timing),
            passed=bad_timing == 0,
        ))

        findings.append(VerificationFinding(
            check_id="TRADE_003",
            severity="warning" if bad_sl_tp > 0 else "info",
            category="trade_consistency",
            message=f"Trades with SL/TP on wrong side of entry: {bad_sl_tp}/{len(trades)}",
            expected="0",
            actual=str(bad_sl_tp),
            passed=bad_sl_tp == 0,
        ))

        findings.append(VerificationFinding(
            check_id="TRADE_004",
            severity="critical" if bad_units > 0 else "info",
            category="trade_consistency",
            message=f"Trades with zero/negative units: {bad_units}/{len(trades)}",
            expected="0",
            actual=str(bad_units),
            passed=bad_units == 0,
        ))

        return findings

    def verify_pnl_reconciliation(self, result: Any) -> list[VerificationFinding]:
        findings = []
        trades = getattr(result, "trades", [])
        total_pnl = getattr(result, "total_pnl", 0.0)
        equity = getattr(result, "equity_curve", pd.Series(dtype=float))

        if not trades:
            return findings

        # Check 1: sum of trade PnLs = total_pnl
        trade_sum = sum(getattr(t, "pnl", 0.0) for t in trades)
        tol = 1e-6
        match = abs(trade_sum - total_pnl) < tol
        findings.append(VerificationFinding(
            check_id="PNL_RECON_001",
            severity="critical" if not match else "info",
            category="pnl_reconciliation",
            message="Sum of trade PnLs vs total_pnl",
            expected=f"{total_pnl:.6f}",
            actual=f"{trade_sum:.6f}",
            passed=match,
        ))

        # Check 2: equity endpoint matches
        if len(equity) > 0:
            eq_start = equity.iloc[0]
            eq_end = equity.iloc[-1]
            eq_pnl = eq_end - eq_start
            eq_match = abs(eq_pnl - total_pnl) < tol
            findings.append(VerificationFinding(
                check_id="PNL_RECON_002",
                severity="critical" if not eq_match else "info",
                category="pnl_reconciliation",
                message="Equity curve endpoint vs total_pnl",
                expected=f"{total_pnl:.6f}",
                actual=f"{eq_pnl:.6f}",
                passed=eq_match,
            ))

        # Check 3: Per-trade PnL recomputation
        bad_pnl = 0
        for t in trades:
            direction = getattr(t, "direction", "")
            entry = getattr(t, "entry_price", 0.0)
            exit_p = getattr(t, "exit_price", 0.0)
            units = getattr(t, "units", 0.0)
            pnl = getattr(t, "pnl", 0.0)

            if direction == "long":
                expected_pnl = (exit_p - entry) * units
            elif direction == "short":
                expected_pnl = (entry - exit_p) * units
            else:
                continue

            if abs(expected_pnl - pnl) > 0.01:
                bad_pnl += 1

        findings.append(VerificationFinding(
            check_id="PNL_RECON_003",
            severity="critical" if bad_pnl > 0 else "info",
            category="pnl_reconciliation",
            message=f"Trades with PnL mismatch on recomputation: {bad_pnl}/{len(trades)}",
            expected="0",
            actual=str(bad_pnl),
            passed=bad_pnl == 0,
        ))

        return findings

    def verify_equity_curve(self, result: Any) -> list[VerificationFinding]:
        findings = []
        equity = getattr(result, "equity_curve", pd.Series(dtype=float))
        max_dd = getattr(result, "max_drawdown", 0.0)
        trades = getattr(result, "trades", [])

        if len(equity) == 0:
            return findings

        # Recompute max drawdown
        peak = equity.cummax()
        drawdown = equity - peak
        recomputed_dd = float(drawdown.min())
        dd_match = abs(recomputed_dd - max_dd) < 0.01
        findings.append(VerificationFinding(
            check_id="EQUITY_001",
            severity="critical" if not dd_match else "info",
            category="equity_curve",
            message="Max drawdown recomputation",
            expected=f"{max_dd:.4f}",
            actual=f"{recomputed_dd:.4f}",
            passed=dd_match,
        ))

        # Check for perfectly monotonic (suspicious)
        if len(equity) > 2:
            diffs = equity.diff().dropna()
            if (diffs >= 0).all() and len(trades) > 5:
                findings.append(VerificationFinding(
                    check_id="EQUITY_002",
                    severity="warning",
                    category="equity_curve",
                    message="Equity curve is perfectly monotonically increasing (100% win rate)",
                    expected="Some drawdowns expected",
                    actual="No drawdowns",
                    passed=False,
                ))

        return findings

    def verify_statistical_significance(self, result: Any) -> list[VerificationFinding]:
        findings = []
        trades = getattr(result, "trades", [])

        if len(trades) < 5:
            findings.append(VerificationFinding(
                check_id="STAT_001",
                severity="warning",
                category="statistical_significance",
                message="Too few trades for statistical testing",
                expected=">= 5 trades",
                actual=str(len(trades)),
                passed=False,
            ))
            return findings

        pnls = np.array([getattr(t, "pnl", 0.0) for t in trades])

        # T-test: H0 = mean return is zero
        t_stat, p_value = stats.ttest_1samp(pnls, 0.0)
        significant = p_value < 0.05

        findings.append(VerificationFinding(
            check_id="STAT_002",
            severity="warning" if not significant else "info",
            category="statistical_significance",
            message=f"T-test on trade PnLs: t={t_stat:.3f}, p={p_value:.4f}",
            expected="p < 0.05",
            actual=f"p = {p_value:.4f}",
            passed=significant,
        ))

        # Standard error of Sharpe
        n = len(pnls)
        sharpe_se = 1.0 / np.sqrt(n)
        sharpe = getattr(result, "sharpe_ratio", 0.0)
        # Quick annualized SE approximation
        ci_lower = sharpe - 1.96 * sharpe_se * np.sqrt(252 * 4)

        findings.append(VerificationFinding(
            check_id="STAT_003",
            severity="info",
            category="statistical_significance",
            message=f"Sharpe 95% CI lower bound: {ci_lower:.4f} (SE={sharpe_se:.4f})",
            expected="CI lower > 0",
            actual=f"{ci_lower:.4f}",
            passed=ci_lower > 0,
        ))

        return findings

    def verify_overfitting(self, wf_result: Any) -> list[VerificationFinding]:
        findings = []

        # Check WFE (walk-forward efficiency)
        wfe = getattr(wf_result, "wfe", None)
        if wfe is None:
            # Try dict access
            if isinstance(wf_result, dict):
                wfe = wf_result.get("wfe") or wf_result.get("avg_wfe")

        if wfe is not None:
            wfe_ok = wfe > 0.5
            findings.append(VerificationFinding(
                check_id="OVERFIT_001",
                severity="warning" if not wfe_ok else "info",
                category="overfitting",
                message=f"Walk-forward efficiency: {wfe:.4f}",
                expected="> 0.5",
                actual=f"{wfe:.4f}",
                passed=wfe_ok,
            ))

            if wfe < 0.3:
                findings.append(VerificationFinding(
                    check_id="OVERFIT_002",
                    severity="critical",
                    category="overfitting",
                    message=f"Very low WFE ({wfe:.3f}) indicates likely overfitting",
                    expected="> 0.3 minimum",
                    actual=f"{wfe:.4f}",
                    passed=False,
                ))

        # Check IS vs OOS degradation
        is_sharpe = None
        oos_sharpe = None
        if isinstance(wf_result, dict):
            is_sharpe = wf_result.get("is_sharpe") or wf_result.get("avg_is_sharpe")
            oos_sharpe = wf_result.get("oos_sharpe") or wf_result.get("avg_oos_sharpe")
        else:
            is_sharpe = getattr(wf_result, "avg_is_sharpe", None)
            oos_sharpe = getattr(wf_result, "avg_oos_sharpe", None)

        if is_sharpe is not None and oos_sharpe is not None and is_sharpe > 0:
            degradation = oos_sharpe / is_sharpe
            deg_ok = degradation > 0.5
            findings.append(VerificationFinding(
                check_id="OVERFIT_003",
                severity="warning" if not deg_ok else "info",
                category="overfitting",
                message=f"OOS/IS Sharpe ratio: {degradation:.3f} (IS={is_sharpe:.3f}, OOS={oos_sharpe:.3f})",
                expected="> 0.5",
                actual=f"{degradation:.3f}",
                passed=deg_ok,
            ))

        return findings

    def verify_monte_carlo(self, mc_result: dict[str, Any]) -> list[VerificationFinding]:
        findings = []

        prob_profit = mc_result.get("overall_prob_of_profit") or mc_result.get("prob_profit", 0.0)
        risk_of_ruin = mc_result.get("risk_of_ruin", 1.0)

        pp_ok = prob_profit > 0.5
        findings.append(VerificationFinding(
            check_id="MC_001",
            severity="warning" if not pp_ok else "info",
            category="monte_carlo",
            message=f"MC probability of profit: {prob_profit:.4f}",
            expected="> 0.5",
            actual=f"{prob_profit:.4f}",
            passed=pp_ok,
        ))

        ror_ok = risk_of_ruin < 0.15
        findings.append(VerificationFinding(
            check_id="MC_002",
            severity="warning" if not ror_ok else "info",
            category="monte_carlo",
            message=f"MC risk of ruin: {risk_of_ruin:.4f}",
            expected="< 0.15",
            actual=f"{risk_of_ruin:.4f}",
            passed=ror_ok,
        ))

        return findings

    def verify_cpcv(self, cpcv_result: dict[str, Any]) -> list[VerificationFinding]:
        findings = []

        prob_loss = cpcv_result.get("prob_of_loss", 1.0)
        deflated_sharpe = cpcv_result.get("deflated_sharpe", 0.0)

        pl_ok = prob_loss < 0.5
        findings.append(VerificationFinding(
            check_id="CPCV_001",
            severity="warning" if not pl_ok else "info",
            category="cpcv",
            message=f"CPCV probability of loss: {prob_loss:.4f}",
            expected="< 0.5",
            actual=f"{prob_loss:.4f}",
            passed=pl_ok,
        ))

        ds_ok = deflated_sharpe > 0
        findings.append(VerificationFinding(
            check_id="CPCV_002",
            severity="warning" if not ds_ok else "info",
            category="cpcv",
            message=f"Deflated Sharpe ratio: {deflated_sharpe:.4f}",
            expected="> 0",
            actual=f"{deflated_sharpe:.4f}",
            passed=ds_ok,
        ))

        return findings
