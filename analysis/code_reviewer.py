"""Static-analysis code reviewer for backtesting correctness.

Runs a suite of checks against strategy source code and the backtester
implementation to detect look-ahead bias, spread-handling errors,
walk-forward leakage, and other common backtest pitfalls.
"""

from __future__ import annotations

import ast
import inspect
import importlib
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import structlog

log = structlog.get_logger(service="code_reviewer")


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ReviewFinding:
    check_id: str          # e.g. "LOOK_AHEAD_001"
    severity: str          # "critical", "warning", "info"
    category: str
    message: str
    location: str          # file:line
    suggestion: str


@dataclass
class CodeReviewReport:
    strategy_name: str
    timestamp: str = ""
    findings: list[ReviewFinding] = field(default_factory=list)
    checks_passed: int = 0
    checks_failed: int = 0
    checks_warned: int = 0
    overall_verdict: str = "PASS"  # PASS, WARN, FAIL

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_type": "code_review",
            "strategy_name": self.strategy_name,
            "timestamp": self.timestamp,
            "overall_verdict": self.overall_verdict,
            "summary": {
                "checks_run": self.checks_passed + self.checks_failed + self.checks_warned,
                "passed": self.checks_passed,
                "warnings": self.checks_warned,
                "failures": self.checks_failed,
            },
            "findings": [
                {
                    "check_id": f.check_id,
                    "severity": f.severity,
                    "category": f.category,
                    "message": f.message,
                    "location": f.location,
                    "suggestion": f.suggestion,
                }
                for f in self.findings
            ],
        }

    def to_human_readable(self) -> str:
        lines = [
            f"=== Code Review: {self.strategy_name} ===",
            f"Verdict: {self.overall_verdict}",
            f"Passed: {self.checks_passed} | Warnings: {self.checks_warned} | Failures: {self.checks_failed}",
            "",
        ]
        for f in self.findings:
            icon = {"critical": "X", "warning": "!", "info": "i"}[f.severity]
            lines.append(f"[{icon}] {f.check_id} ({f.severity}): {f.message}")
            lines.append(f"    Location: {f.location}")
            lines.append(f"    Suggestion: {f.suggestion}")
            lines.append("")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Reviewer
# ---------------------------------------------------------------------------

class BacktestCodeReviewer:
    """Static analysis reviewer for backtesting code correctness."""

    def __init__(self, strategy_name: str) -> None:
        self.strategy_name = strategy_name
        self._project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run_all_checks(self) -> CodeReviewReport:
        report = CodeReviewReport(
            strategy_name=self.strategy_name,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        checks = [
            self.check_look_ahead_bias,
            self.check_spread_handling,
            self.check_position_sizing,
            self.check_sl_tp_logic,
            self.check_mfe_mae_tracking,
            self.check_pnl_calculation,
            self.check_equity_curve,
            self.check_sharpe_calculation,
            self.check_walk_forward_leakage,
            self.check_timezone_consistency,
            self.check_edge_cases,
        ]

        for check_fn in checks:
            try:
                findings = check_fn()
                report.findings.extend(findings)
            except Exception as exc:
                log.warning("check_execution_error", check=check_fn.__name__, error=str(exc))
                report.findings.append(ReviewFinding(
                    check_id=f"{check_fn.__name__}_ERROR",
                    severity="warning",
                    category="review_error",
                    message=f"Check failed to execute: {exc}",
                    location="code_reviewer.py",
                    suggestion="Investigate check implementation",
                ))

        # Tally results
        for f in report.findings:
            if f.severity == "critical":
                report.checks_failed += 1
            elif f.severity == "warning":
                report.checks_warned += 1
            else:
                report.checks_passed += 1

        # Count passed checks (checks that found no issues)
        total_checks = len(checks)
        checks_with_issues = len(set(
            f.check_id.split("_")[0] + "_" + f.check_id.split("_")[1]
            for f in report.findings
            if f.severity in ("critical", "warning")
        ))
        report.checks_passed = total_checks - checks_with_issues

        if report.checks_failed > 0:
            report.overall_verdict = "FAIL"
        elif report.checks_warned > 0:
            report.overall_verdict = "WARN"
        else:
            report.overall_verdict = "PASS"

        log.info(
            "code_review_complete",
            strategy=self.strategy_name,
            verdict=report.overall_verdict,
            passed=report.checks_passed,
            warnings=report.checks_warned,
            failures=report.checks_failed,
        )
        return report

    # ------------------------------------------------------------------
    # Helper: read file safely
    # ------------------------------------------------------------------

    def _read_file(self, path: str) -> str | None:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return f.read()

    def _read_file_lines(self, path: str) -> list[str] | None:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return f.readlines()

    def _get_strategy_source(self) -> tuple[str | None, str | None]:
        """Return (source, file_path) for the strategy."""
        strat_path = os.path.join(self._project_root, "strategies", f"{self.strategy_name}.py")
        if os.path.exists(strat_path):
            with open(strat_path) as f:
                return f.read(), strat_path

        # Fall back to the strategy registry
        try:
            from strategies.registry import StrategyRegistry
            registry = StrategyRegistry()
            strat = registry.get_strategy(self.strategy_name)
            if strat:
                source = inspect.getsource(type(strat))
                file_path = inspect.getfile(type(strat))
                return source, file_path
        except Exception:
            pass

        return None, None

    # ------------------------------------------------------------------
    # Individual checks
    # ------------------------------------------------------------------

    def check_look_ahead_bias(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []

        source, strat_path = self._get_strategy_source()
        if source and strat_path:
            try:
                tree = ast.parse(source)
            except SyntaxError:
                return findings

            for node in ast.walk(tree):
                # Check for .shift(-N) with negative values
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Attribute) and node.func.attr == "shift":
                        for arg in node.args:
                            if isinstance(arg, ast.UnaryOp) and isinstance(arg.op, ast.USub):
                                if isinstance(arg.operand, ast.Constant):
                                    findings.append(ReviewFinding(
                                        check_id="LOOK_AHEAD_001",
                                        severity="critical",
                                        category="look_ahead_bias",
                                        message=f"Forward-looking .shift(-{arg.operand.value}) found in strategy code",
                                        location=f"{strat_path}:{node.lineno}",
                                        suggestion="Use only .shift(N) with N >= 0 in signal generation",
                                    ))

        # Check backtester slicing pattern
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        bt_source = self._read_file(bt_path)
        if bt_source:
            has_bounded_slice = any(
                pattern in bt_source
                for pattern in [
                    "df.iloc[: i + 1]",
                    "df.iloc[:i+1]",
                    "df.iloc[:i + 1]",
                    "df.iloc[max(0",
                    "df.iloc[window_start",
                ]
            )
            if not has_bounded_slice:
                findings.append(ReviewFinding(
                    check_id="LOOK_AHEAD_002",
                    severity="critical",
                    category="look_ahead_bias",
                    message="Backtester signal call may not properly bound DataFrame slice",
                    location=bt_path,
                    suggestion="Ensure generate_signal receives df.iloc[:i+1] or a fixed window",
                ))

        return findings

    def check_spread_handling(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        lines = self._read_file_lines(bt_path)
        if not lines:
            return findings

        source = "".join(lines)

        # Check entry pricing: longs should enter at ask, shorts at bid.
        # Works for both the old _open_trade method and inlined entry logic.
        has_long_at_ask = False
        has_short_at_bid = False
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            # Pattern: entry_price = ask_c[i] or entry_price = row["ask_close"]
            if "entry_price" in stripped and "ask" in stripped:
                has_long_at_ask = True
            if "entry_price" in stripped and "bid" in stripped:
                has_short_at_bid = True
        if not has_long_at_ask:
            findings.append(ReviewFinding(
                check_id="SPREAD_001",
                severity="critical",
                category="spread_handling",
                message="Long entry may not use ask price for fill",
                location=bt_path,
                suggestion="Long entries should fill at ask_close, short at bid_close",
            ))
        if not has_short_at_bid:
            findings.append(ReviewFinding(
                check_id="SPREAD_003",
                severity="critical",
                category="spread_handling",
                message="Short entry may not use bid price for fill",
                location=bt_path,
                suggestion="Short entries should fill at bid_close",
            ))

        # Check that spread_cost is computed
        if "spread_cost" not in source and "spread" not in source:
            findings.append(ReviewFinding(
                check_id="SPREAD_002",
                severity="critical",
                category="spread_handling",
                message="No spread cost tracking found in backtester",
                location=bt_path,
                suggestion="Track spread_cost = (ask - bid) * units at entry",
            ))

        return findings

    def check_position_sizing(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        source = self._read_file(bt_path)
        if not source:
            return findings

        # Check for division safety in position sizing
        if "risk_per_unit" in source:
            after_risk = source.split("risk_per_unit")[1][:200]
            if "max(" not in after_risk and "pip" not in after_risk:
                findings.append(ReviewFinding(
                    check_id="SIZING_001",
                    severity="warning",
                    category="position_sizing",
                    message="No safety floor found for risk_per_unit (could divide by near-zero)",
                    location=bt_path,
                    suggestion="Use max(risk_per_unit, pip) to prevent extreme position sizes",
                ))

        return findings

    def check_sl_tp_logic(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        source = self._read_file(bt_path)
        if not source:
            return findings

        # Check intra-bar heuristic exists
        if "sl_touched and tp_touched" not in source and "sl_hit and tp_hit" not in source:
            findings.append(ReviewFinding(
                check_id="SLTP_001",
                severity="critical",
                category="sl_tp_logic",
                message="No intra-bar SL/TP disambiguation found - when both hit same bar, execution is ambiguous",
                location=bt_path,
                suggestion="Add heuristic: when both SL and TP touched, trigger whichever is closer to bar open",
            ))

        # Check long SL uses bid_low
        if not ("bid_low" in source and "stop_loss" in source):
            findings.append(ReviewFinding(
                check_id="SLTP_002",
                severity="warning",
                category="sl_tp_logic",
                message="Cannot confirm SL check uses bid_low for longs",
                location=bt_path,
                suggestion="Long SL should trigger when bid_low <= stop_loss",
            ))

        return findings

    def check_mfe_mae_tracking(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        source = self._read_file(bt_path)
        if not source:
            return findings

        # MFE for longs should use bid_high, MAE should use bid_low
        # MFE for shorts should use ask_low, MAE should use ask_high
        if "bid_high" not in source or "bid_low" not in source:
            findings.append(ReviewFinding(
                check_id="MFE_MAE_001",
                severity="warning",
                category="mfe_mae_tracking",
                message="Cannot confirm MFE/MAE uses bid_high/bid_low for long trades",
                location=bt_path,
                suggestion="Long MFE = max(bid_high), Long MAE = min(bid_low) during trade",
            ))

        if "ask_low" not in source or "ask_high" not in source:
            findings.append(ReviewFinding(
                check_id="MFE_MAE_002",
                severity="warning",
                category="mfe_mae_tracking",
                message="Cannot confirm MFE/MAE uses ask_low/ask_high for short trades",
                location=bt_path,
                suggestion="Short MFE = min(ask_low), Short MAE = max(ask_high) during trade",
            ))

        return findings

    def check_pnl_calculation(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        source = self._read_file(bt_path)
        if not source:
            return findings

        normalized = source.replace(" ", "")
        has_pnl_formula = (
            "exit_price-entry_price" in normalized
            or ("exit_price" in source and "entry_price" in source)
        )
        if not has_pnl_formula:
            findings.append(ReviewFinding(
                check_id="PNL_001",
                severity="critical",
                category="pnl_calculation",
                message="Cannot verify PnL calculation formula",
                location=bt_path,
                suggestion="Long PnL = (exit - entry) * units, Short PnL = (entry - exit) * units",
            ))

        return findings

    def check_equity_curve(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        source = self._read_file(bt_path)
        if not source:
            return findings

        if not ("initial_balance" in source and "cumsum" in source):
            findings.append(ReviewFinding(
                check_id="EQUITY_001",
                severity="warning",
                category="equity_curve",
                message="Cannot verify equity curve starts at initial_balance with cumulative PnL",
                location=bt_path,
                suggestion="Equity should be: initial_balance + cumsum(pnls)",
            ))

        return findings

    def check_sharpe_calculation(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []

        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        perf_path = os.path.join(self._project_root, "analysis", "performance.py")
        mc_path = os.path.join(self._project_root, "analysis", "monte_carlo.py")

        annualizations: dict[str, str] = {}
        for path, name in [(bt_path, "backtester"), (perf_path, "performance"), (mc_path, "monte_carlo")]:
            source = self._read_file(path)
            if source:
                if "252 * 4" in source or "1008" in source:
                    annualizations[name] = "252*4 (trades/year)"
                elif "252" in source:
                    annualizations[name] = "252 (trading days)"

        unique_values = set(annualizations.values())
        if len(unique_values) > 1:
            findings.append(ReviewFinding(
                check_id="SHARPE_001",
                severity="warning",
                category="sharpe_calculation",
                message=f"Inconsistent Sharpe annualization: {annualizations}",
                location="multiple files",
                suggestion="Standardize annualization factor across backtester, performance, and monte_carlo modules",
            ))

        # Check ddof=1 usage
        bt_source = self._read_file(bt_path)
        if bt_source and "ddof=1" not in bt_source:
            findings.append(ReviewFinding(
                check_id="SHARPE_002",
                severity="warning",
                category="sharpe_calculation",
                message="Sharpe ratio may not use Bessel correction (ddof=1)",
                location=bt_path,
                suggestion="Use std(ddof=1) for unbiased standard deviation in Sharpe calculation",
            ))

        return findings

    def check_walk_forward_leakage(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []

        # Check backtest_server.py for IS/OOS boundary overlap
        bs_path = os.path.join(self._project_root, "mcp_servers", "backtest_server.py")
        bs_source = self._read_file(bs_path)
        if bs_source:
            if ".loc[" in bs_source and "is_end" in bs_source and "oos_start" in bs_source:
                if "Timedelta" not in bs_source and "timedelta" not in bs_source:
                    findings.append(ReviewFinding(
                        check_id="WF_LEAK_001",
                        severity="critical",
                        category="walk_forward_leakage",
                        message="IS/OOS boundary bar may be included in both windows (pandas .loc is inclusive)",
                        location=bs_path,
                        suggestion="Add gap: oos_start = is_end + pd.Timedelta(minutes=15)",
                    ))

        # Check walk_forward.py similarly
        wf_path = os.path.join(self._project_root, "analysis", "walk_forward.py")
        wf_source = self._read_file(wf_path)
        if wf_source:
            if ".loc[" in wf_source or "loc[" in wf_source:
                if "microsecond" not in wf_source and "Timedelta" not in wf_source:
                    findings.append(ReviewFinding(
                        check_id="WF_LEAK_002",
                        severity="warning",
                        category="walk_forward_leakage",
                        message="Walk-forward optimizer may have IS/OOS boundary overlap",
                        location=wf_path,
                        suggestion="Ensure purge/gap between in-sample and out-of-sample windows",
                    ))

        return findings

    def check_timezone_consistency(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        source = self._read_file(bt_path)
        if not source:
            return findings

        # Check for naive datetime usage
        if "datetime.now()" in source:
            # Look at the context around the call
            idx = source.index("datetime.now()")
            context_before = source[max(0, idx - 100) : idx]
            if "timezone.utc" not in context_before:
                findings.append(ReviewFinding(
                    check_id="TZ_001",
                    severity="warning",
                    category="timezone_consistency",
                    message="datetime.now() without timezone may produce naive datetimes",
                    location=bt_path,
                    suggestion="Use datetime.now(timezone.utc) for consistent UTC timestamps",
                ))

        # Verify timestamps are converted to UTC in _prepare_df
        if "utc=True" not in source:
            findings.append(ReviewFinding(
                check_id="TZ_002",
                severity="warning",
                category="timezone_consistency",
                message="Candle timestamps may not be converted to UTC",
                location=bt_path,
                suggestion="Use pd.to_datetime(df['timestamp'], utc=True) in _prepare_df",
            ))

        return findings

    def check_edge_cases(self) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        bt_path = os.path.join(self._project_root, "analysis", "backtester.py")
        source = self._read_file(bt_path)
        if not source:
            return findings

        # Check for empty data guard
        if "len(df) < 50" not in source and "df.empty" not in source:
            findings.append(ReviewFinding(
                check_id="EDGE_001",
                severity="warning",
                category="edge_cases",
                message="No minimum data length check before simulation",
                location=bt_path,
                suggestion="Skip pairs with fewer than 50 bars (warmup period)",
            ))

        # Check for zero std guard in Sharpe
        if "std(ddof=1) > 0" not in source and "std(ddof=1) >" not in source:
            findings.append(ReviewFinding(
                check_id="EDGE_002",
                severity="warning",
                category="edge_cases",
                message="No zero-volatility guard in Sharpe calculation",
                location=bt_path,
                suggestion="Check returns.std(ddof=1) > 0 before dividing",
            ))

        return findings
