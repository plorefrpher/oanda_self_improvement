"""Pre-trade risk validation and position sizing."""
from __future__ import annotations

from typing import Any

import structlog

from config import SETTINGS
from strategies.base import Signal, Direction
from engine.signal_generator import AnnotatedSignal

log = structlog.get_logger(__name__)

# Correlation groups: pairs that share a currency tend to move together
_CORRELATION_GROUPS: dict[str, list[str]] = {
    "USD_majors": ["EUR_USD", "GBP_USD", "AUD_USD", "NZD_USD"],
    "USD_counter": ["USD_JPY", "USD_CHF", "USD_CAD"],
    "EUR_crosses": ["EUR_USD", "EUR_GBP", "EUR_JPY", "EUR_AUD", "EUR_CAD", "EUR_NZD"],
    "GBP_crosses": ["GBP_USD", "GBP_JPY", "GBP_AUD", "GBP_CAD", "GBP_NZD"],
    "JPY_crosses": ["USD_JPY", "EUR_JPY", "GBP_JPY", "AUD_JPY", "NZD_JPY", "CAD_JPY", "CHF_JPY"],
    "AUD_crosses": ["AUD_USD", "AUD_JPY", "AUD_NZD", "AUD_CAD", "EUR_AUD", "GBP_AUD"],
    "commodity": ["AUD_USD", "NZD_USD", "USD_CAD"],
}

# JPY pairs have pip = 0.01; others pip = 0.0001.
_JPY_PAIRS = {
    "USD_JPY", "EUR_JPY", "GBP_JPY", "AUD_JPY",
    "NZD_JPY", "CHF_JPY", "CAD_JPY",
}


def _instrument_info(pair: str) -> tuple[float, int]:
    """Return (pip_size, price_precision) for any instrument.

    Covers forex, metals, indices, oil, natural gas, agricultural
    commodities, and bonds.
    """
    p = pair.upper()

    # Gold (XAU)
    if p.startswith("XAU"):
        return 0.01, 3

    # Silver (XAG)
    if p.startswith("XAG"):
        return 0.001, 4

    # Indices
    for prefix in ("US30", "SPX500", "NAS100", "JP225", "UK100",
                    "DE30", "AU200", "FR40", "EU50"):
        if p.startswith(prefix):
            return 1.0, 1

    # Oil (Brent, WTI)
    if p.startswith("BCO") or p.startswith("WTICO"):
        return 0.01, 3

    # Natural gas
    if p.startswith("NATGAS"):
        return 0.001, 4

    # Agricultural commodities
    for prefix in ("SOYBN", "CORN", "WHEAT", "SUGAR"):
        if p.startswith(prefix):
            return 0.01, 4

    # Bonds
    if p.startswith("USB10Y") or p.startswith("UK10YB"):
        return 0.01, 3

    # JPY forex pairs
    if p in _JPY_PAIRS:
        return 0.01, 3

    # Standard forex
    return 0.0001, 5

# Approximate exchange rates used as fallbacks when no live price is available.
# These map quote currencies to their approximate GBP value.
# Updated periodically; the live price parameter should always be preferred.
_FALLBACK_RATES_VS_GBP: dict[str, float] = {
    "USD": 0.79,   # GBP/USD ~ 1.27 => 1 USD ~ 0.79 GBP
    "EUR": 0.86,   # EUR/GBP ~ 0.86
    "JPY": 0.0053, # GBP/JPY ~ 190 => 1 JPY ~ 0.0053 GBP
    "CHF": 0.89,   # GBP/CHF ~ 1.12 => 1 CHF ~ 0.89 GBP
    "AUD": 0.52,   # GBP/AUD ~ 1.93 => 1 AUD ~ 0.52 GBP
    "CAD": 0.58,   # GBP/CAD ~ 1.72 => 1 CAD ~ 0.58 GBP
    "NZD": 0.47,   # GBP/NZD ~ 2.12 => 1 NZD ~ 0.47 GBP
    "GBP": 1.0,
}


class RiskChecker:
    """Validates proposed trades against portfolio risk constraints."""

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        risk_cfg = (settings or SETTINGS).get("risk", {})
        self.max_risk_per_trade_pct: float = risk_cfg.get("max_risk_per_trade_pct", 2.0)
        self.max_total_risk_pct: float = risk_cfg.get("max_total_risk_pct", 6.0)
        self.max_drawdown_pct: float = risk_cfg.get("max_drawdown_pct", 15.0)
        self.max_pair_exposure_pct: float = risk_cfg.get("max_single_pair_exposure_pct", 50.0)
        self.account_currency: str = risk_cfg.get("account_currency", "GBP")
        self._log = log.bind(component="risk_checker")

    # ------------------------------------------------------------------
    # Main check
    # ------------------------------------------------------------------

    def check_trade(
        self,
        annotated_signal: AnnotatedSignal,
        account_summary: dict[str, Any],
        open_trades: list[dict[str, Any]],
        open_positions: list[dict[str, Any]],
    ) -> tuple[bool, str]:
        """Validate a proposed trade against all risk rules.

        Returns
        -------
        (approved: bool, reason: str)
            reason is empty string when approved, otherwise describes the rejection.
        """
        signal = annotated_signal.signal
        pair = annotated_signal.pair
        balance = float(account_summary.get("balance", 0))
        nav = float(account_summary.get("NAV", account_summary.get("nav", balance)))
        unrealized_pl = float(account_summary.get("unrealizedPL", 0))

        if balance <= 0:
            return False, "account_balance_zero"

        # 1. Drawdown check
        dd_pct = self._current_drawdown_pct(balance, nav, unrealized_pl)
        if dd_pct >= self.max_drawdown_pct:
            self._log.warning("drawdown_limit_hit", dd_pct=dd_pct,
                              max=self.max_drawdown_pct)
            return False, f"max_drawdown_exceeded:{dd_pct:.1f}%"

        # 2. SL must be set
        if signal.stop_loss == 0:
            return False, "no_stop_loss"

        # 3. Per-trade risk
        sl_distance = abs(signal.entry_price - signal.stop_loss)
        if sl_distance == 0:
            return False, "zero_sl_distance"

        trade_risk_pct = self._trade_risk_pct(balance, sl_distance, signal.entry_price, pair)
        if trade_risk_pct > self.max_risk_per_trade_pct:
            return False, f"per_trade_risk_exceeded:{trade_risk_pct:.2f}%"

        # 4. Total portfolio risk
        total_risk = self._total_open_risk_pct(open_trades, balance)
        projected_total = total_risk + trade_risk_pct
        if projected_total > self.max_total_risk_pct:
            self._log.warning("total_risk_limit", current=total_risk,
                              projected=projected_total,
                              max=self.max_total_risk_pct)
            return False, f"total_risk_exceeded:{projected_total:.1f}%"

        # 5. Pair exposure
        if not self.check_portfolio_exposure(open_positions, pair, nav=nav):
            return False, f"pair_exposure_exceeded:{pair}"

        # 6. Correlation
        if not self.check_correlation(open_positions, pair):
            return False, f"correlation_limit:{pair}"

        self._log.info("trade_approved", pair=pair,
                       direction=signal.direction.value,
                       trade_risk_pct=trade_risk_pct,
                       total_risk_pct=projected_total)
        return True, ""

    # ------------------------------------------------------------------
    # Position sizing
    # ------------------------------------------------------------------

    def calculate_position_size(
        self,
        account_balance: float,
        risk_pct: float,
        sl_distance: float,
        pair: str,
        current_price: float = 0.0,
    ) -> int:
        """Calculate position size in units for a given risk percentage.

        Parameters
        ----------
        account_balance : account balance in account currency (GBP)
        risk_pct : risk as percentage of balance (e.g. 2.0 for 2%)
        sl_distance : absolute price distance to stop loss
        pair : instrument name
        current_price : current mid price of the pair

        Returns
        -------
        int : number of units (positive). Caller applies sign for direction.
        """
        if sl_distance <= 0 or account_balance <= 0:
            return 0

        risk_amount = account_balance * (risk_pct / 100.0)
        pip_size, _ = _instrument_info(pair)
        sl_pips = sl_distance / pip_size

        if sl_pips <= 0:
            return 0

        pip_value_per_unit = self._pip_value_in_account_currency(
            pair, current_price, self.account_currency
        )

        units = risk_amount / (sl_pips * pip_value_per_unit)
        # Round down to nearest whole unit
        units = int(units)
        # Clamp to reasonable bounds
        units = max(0, min(units, 10_000_000))
        return units

    # ------------------------------------------------------------------
    # Exposure checks
    # ------------------------------------------------------------------

    def check_portfolio_exposure(
        self,
        open_positions: list[dict[str, Any]],
        new_pair: str,
        nav: float = 0.0,
    ) -> bool:
        """Check that adding a trade on new_pair doesn't exceed pair exposure limit."""
        if nav <= 0:
            return True

        for pos in open_positions:
            instrument = pos.get("instrument", "")
            if instrument != new_pair:
                continue

            long_units = abs(int(pos.get("long", {}).get("units", 0)))
            short_units = abs(int(pos.get("short", {}).get("units", 0)))
            total_units = long_units + short_units

            if total_units > 0:
                # Estimate position value using unrealizedPL and average price
                avg_price = float(pos.get("long", {}).get("averagePrice", 0) or
                                  pos.get("short", {}).get("averagePrice", 0) or 0)
                position_value_quote = total_units * avg_price if avg_price > 0 else 0.0
                # Convert from quote currency to account currency (GBP)
                _, quote_ccy = (instrument.split("_") if "_" in instrument else ("", ""))
                quote_to_gbp = _FALLBACK_RATES_VS_GBP.get(quote_ccy, 0.8)
                position_value = position_value_quote * quote_to_gbp
                exposure_pct = (position_value / nav) * 100.0

                if exposure_pct >= self.max_pair_exposure_pct:
                    self._log.warning("pair_exposure_limit_hit",
                                      pair=new_pair,
                                      exposure_pct=exposure_pct,
                                      max=self.max_pair_exposure_pct)
                    return False

                self._log.info("existing_position", pair=new_pair,
                               units=total_units, exposure_pct=exposure_pct)

        return True

    def check_correlation(
        self,
        open_positions: list[dict[str, Any]],
        new_pair: str,
    ) -> bool:
        """Check that the new pair doesn't create excessive correlated exposure.

        Rule: max 3 positions from the same correlation group.
        """
        open_instruments: set[str] = set()
        for pos in open_positions:
            instrument = pos.get("instrument", "")
            long_units = int(pos.get("long", {}).get("units", 0))
            short_units = int(pos.get("short", {}).get("units", 0))
            if long_units != 0 or short_units != 0:
                open_instruments.add(instrument)

        for group_name, group_pairs in _CORRELATION_GROUPS.items():
            if new_pair not in group_pairs:
                continue

            correlated_count = sum(
                1 for p in group_pairs if p in open_instruments
            )
            if correlated_count >= 3:
                self._log.warning("correlation_limit_hit",
                                  pair=new_pair, group=group_name,
                                  count=correlated_count)
                return False

        return True

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _pip_value_in_account_currency(
        pair: str,
        current_price: float = 0.0,
        account_currency: str = "GBP",
    ) -> float:
        """Return pip value per unit in account currency.

        Handles three cases:

        1. **Quote currency IS the account currency** (e.g. EUR_GBP when account is GBP):
           pip_value = pip_size (0.0001 or 0.01 for JPY pairs)
           Each pip of movement per unit is directly 1 pip_size in GBP.

        2. **Base currency IS the account currency** (e.g. GBP_USD, GBP_JPY):
           pip_value = pip_size / current_price
           We divide by the pair's price to convert from quote currency to GBP.

        3. **Account currency is NOT in the pair** (e.g. EUR_USD, AUD_JPY):
           pip_value = pip_size * (quote_ccy_rate_in_account_ccy)
           We need the value of 1 unit of quote currency in account currency.
           For EUR_USD: pip is in USD, so pip_value = 0.0001 * (USD/GBP rate)
           For AUD_JPY: pip is in JPY, so pip_value = 0.01 * (JPY/GBP rate)

        Parameters
        ----------
        pair : instrument name, e.g. "EUR_USD"
        current_price : current mid price of the pair (used for case 2)
        account_currency : account currency code, default "GBP"

        Returns
        -------
        float : pip value per 1 unit in account currency
        """
        base_ccy, quote_ccy = pair.split("_") if "_" in pair else ("", "")
        pip_size, _ = _instrument_info(pair)

        # Case 1: Quote currency is the account currency
        # e.g. EUR_GBP, USD_GBP -- each pip = pip_size in GBP directly
        if quote_ccy == account_currency:
            return pip_size

        # Case 2: Base currency is the account currency
        # e.g. GBP_USD, GBP_JPY -- pip value in quote ccy / price = value in base (GBP)
        if base_ccy == account_currency:
            if current_price > 0:
                return pip_size / current_price
            # Fallback: use approximate rate for quote currency
            quote_rate = _FALLBACK_RATES_VS_GBP.get(quote_ccy, 0.8)
            # For GBP_XXX, current_price ~ 1/quote_rate
            approx_price = 1.0 / quote_rate if quote_rate > 0 else 1.0
            return pip_size / approx_price

        # Case 3: Account currency is not in the pair
        # e.g. EUR_USD, AUD_JPY, EUR_CAD, AUD_NZD
        # pip value is in quote currency; convert to account currency
        quote_to_account = _FALLBACK_RATES_VS_GBP.get(quote_ccy, 0.8)
        return pip_size * quote_to_account

    @staticmethod
    def _current_drawdown_pct(
        balance: float, nav: float, unrealized_pl: float
    ) -> float:
        """Estimate current drawdown from peak (approximated as balance)."""
        if balance <= 0:
            return 100.0
        # Use the larger of balance and nav as the high-water mark
        hwm = max(balance, nav - unrealized_pl)
        current_equity = nav
        if hwm <= 0:
            return 0.0
        dd = (hwm - current_equity) / hwm * 100.0
        return max(0.0, dd)

    def _trade_risk_pct(
        self, balance: float, sl_distance: float, entry_price: float, pair: str
    ) -> float:
        """Calculate the actual risk percentage of balance for a max-risk-sized trade.

        Computes the position size that *would* be used, then derives the
        true risk percentage from that.  This catches cases where rounding
        or pip-value estimation pushes the effective risk above the cap.
        """
        if entry_price == 0 or balance == 0 or sl_distance == 0:
            return 100.0

        # SL distance sanity: should be < 5% of price
        price_risk_pct = (sl_distance / entry_price) * 100.0
        if price_risk_pct > 5.0:
            return price_risk_pct

        # Compute units that *would* be allocated at max risk
        units = self.calculate_position_size(
            balance, self.max_risk_per_trade_pct, sl_distance, pair, entry_price,
        )
        if units == 0:
            return 0.0

        # Actual risk = units * sl_pips * pip_value_per_unit
        pip_size, _ = _instrument_info(pair)
        pip_value_per_unit = self._pip_value_in_account_currency(
            pair, entry_price, self.account_currency
        )
        sl_pips = sl_distance / pip_size
        actual_risk = units * sl_pips * pip_value_per_unit
        return (actual_risk / balance) * 100.0

    def _total_open_risk_pct(
        self, open_trades: list[dict[str, Any]], balance: float
    ) -> float:
        """Estimate total portfolio risk from open trades with stop losses."""
        if balance <= 0:
            return 100.0

        total_risk = 0.0
        for trade in open_trades:
            current_units = abs(int(trade.get("currentUnits", 0)))
            if current_units == 0:
                continue

            instrument = trade.get("instrument", "")
            open_price = float(trade.get("price", 0))
            # Look for stop loss in stopLossOrder
            sl_order = trade.get("stopLossOrder")
            if not sl_order:
                # No stop loss = unknown risk; assume max per-trade risk
                total_risk += 2.0
                continue

            sl_price = float(sl_order.get("price", 0))
            if sl_price == 0 or open_price == 0:
                total_risk += 2.0
                continue

            # Risk = units * sl_pips * pip_value_in_account_currency
            sl_distance = abs(open_price - sl_price)
            pip_size, _ = _instrument_info(instrument)
            sl_pips = sl_distance / pip_size if pip_size > 0 else 0.0
            pip_value = self._pip_value_in_account_currency(
                instrument, open_price, self.account_currency
            )
            trade_risk = current_units * sl_pips * pip_value
            risk_pct = (trade_risk / balance) * 100.0
            total_risk += risk_pct

        return total_risk
