# Risk Management

## Risk Limits Summary

| Risk Control | Limit | Action on Breach |
|---|---|---|
| Per-trade risk | 2% of balance | Trade rejected |
| Total portfolio risk | 6% of balance | New trades rejected |
| Max drawdown | 15% | Auto-pause all trading |
| Single pair exposure | 50% of total exposure | Trade rejected |
| Drawdown warning | 10% | Telegram alert sent |

All limits are configured in `config/settings.yaml` under the `risk:` section.

---

## Position Sizing

**File**: `engine/risk_checker.py` -- `RiskChecker.calculate_position_size()`

### Formula

```
risk_amount = account_balance * (risk_pct / 100)
sl_pips = sl_distance / pip_size
pip_value = pip_value_per_unit_in_account_currency(pair)
units = risk_amount / (sl_pips * pip_value)
```

### Step-by-Step Example (EUR_USD Long)

```
Account balance: 10,000 GBP
Risk per trade: 2%
Entry price: 1.08500
Stop loss: 1.08200
SL distance: 0.00300
Pip size (EUR_USD): 0.0001
SL in pips: 30

Risk amount: 10,000 * 0.02 = 200 GBP
Pip value per unit (EUR_USD, quote=USD): 0.0001 USD per unit
Convert to GBP: 0.0001 * 0.79 = 0.000079 GBP per pip per unit

Units: 200 / (30 * 0.000079) = 84,388 units
```

### Pip Value Conversion for GBP Account

The system handles pip value conversion for all instrument types via `_pip_value_in_account_currency()`. Since the account is denominated in GBP, each instrument's pip value must be converted.

**Forex pairs with USD as quote currency** (EUR_USD, GBP_USD, AUD_USD, NZD_USD):
```
pip_value_per_unit = pip_size * GBP_per_USD
                   = 0.0001 * 0.79
```

**Forex pairs with GBP as quote currency** (EUR_GBP):
```
pip_value_per_unit = pip_size * 1.0  (already in GBP)
                   = 0.0001
```

**JPY pairs** (USD_JPY, EUR_JPY, GBP_JPY, etc.):
```
pip_size = 0.01
pip_value_per_unit = 0.01 * GBP_per_JPY
                   = 0.01 * 0.0053
```

**Gold (XAU_USD)**:
```
pip_size = 0.01
pip_value_per_unit = 0.01 * GBP_per_USD
                   = 0.01 * 0.79
```

**Silver (XAG_USD)**:
```
pip_size = 0.001
pip_value_per_unit = 0.001 * GBP_per_USD
```

**Indices** (US30_USD, SPX500_USD, NAS100_USD, JP225_USD):
```
pip_size = 1.0
pip_value_per_unit = 1.0 * GBP_per_quote_currency
```

**Oil** (BCO_USD, WTICO_USD):
```
pip_size = 0.01
pip_value_per_unit = 0.01 * GBP_per_USD
```

**Bonds** (USB10Y_USD, UK10YB_GBP):
```
pip_size = 0.01
pip_value_per_unit = 0.01 * GBP_per_quote_currency
```

### Fallback Exchange Rates

When live prices are unavailable, hardcoded fallback rates are used:

| Currency | Approx GBP Value |
|---|---|
| USD | 0.79 |
| EUR | 0.86 |
| JPY | 0.0053 |
| CHF | 0.89 |
| AUD | 0.52 |
| CAD | 0.58 |
| NZD | 0.47 |
| GBP | 1.00 |

---

## Order Safety Caps

The `PortfolioExecutor` enforces maximum order sizes as a safety net:

| Instrument Type | Max Units |
|---|---|
| Forex | 1,000 |
| Indices | 1 |
| Metals | 1 |
| Commodities | 1 |
| Bonds | 1 |

These caps are intentionally conservative for a demo account. They prevent accidental large orders from bugs in position sizing logic.

---

## Pre-Trade Risk Checks

Every signal passes through `RiskChecker.check_trade()` which validates six conditions in order:

### 1. Drawdown Check

```python
drawdown_pct = max(0, (balance - NAV) / balance * 100)
if drawdown_pct >= 15.0:
    reject("max_drawdown_exceeded")
```

If drawdown exceeds 15%, a `.trading_paused` flag file is created and all trading halts.

### 2. Stop Loss Required

```python
if signal.stop_loss == 0:
    reject("no_stop_loss")
```

Every order must have a stop loss. There are no exceptions.

### 3. Per-Trade Risk

```python
sl_distance = abs(entry_price - stop_loss)
trade_risk_pct = calculate_risk_percentage(balance, sl_distance, pair)
if trade_risk_pct > 2.0:
    reject("per_trade_risk_exceeded")
```

### 4. Total Portfolio Risk

```python
current_risk = sum of risk from all open trades
projected_risk = current_risk + new_trade_risk
if projected_risk > 6.0:
    reject("total_risk_exceeded")
```

### 5. Pair Exposure

```python
pair_units = sum of units for this pair across all positions
if pair_units / total_units > 0.50:
    reject("pair_exposure_exceeded")
```

### 6. Correlation Check

The system groups pairs by shared currencies:

| Group | Pairs |
|---|---|
| USD_majors | EUR_USD, GBP_USD, AUD_USD, NZD_USD |
| USD_counter | USD_JPY, USD_CHF, USD_CAD |
| EUR_crosses | EUR_USD, EUR_GBP, EUR_JPY, EUR_AUD, EUR_CAD, EUR_NZD |
| GBP_crosses | GBP_USD, GBP_JPY, GBP_AUD, GBP_CAD, GBP_NZD |
| JPY_crosses | USD_JPY, EUR_JPY, GBP_JPY, AUD_JPY, NZD_JPY, CAD_JPY, CHF_JPY |
| AUD_crosses | AUD_USD, AUD_JPY, AUD_NZD, AUD_CAD, EUR_AUD, GBP_AUD |
| commodity | AUD_USD, NZD_USD, USD_CAD |

If too many positions are open in the same correlation group, new trades in that group are rejected.

---

## OANDA API Safety

### SL/TP Mandatory

The `OrderManager.place_market_order()` requires both `sl` and `tp`:

```python
def place_market_order(self, pair, units, sl, tp):
    if units == 0: raise ValueError("units cannot be zero")
    if sl <= 0:    raise ValueError("stop_loss must be positive")
    if tp <= 0:    raise ValueError("take_profit must be positive")
```

### Environment Checks

The system verifies it is connected to the practice (demo) environment:

```yaml
oanda:
  environment: demo
```

The `CLAUDE.md` agent rules explicitly forbid live trading:
> "NEVER execute trades on the live account -- demo only"

### Order Retries

The `OrderManager` retries failed API calls up to 3 times with exponential backoff:

```python
MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 2.0  # 2s, 4s, 8s
```

---

## Human Approval Gates

The following actions require human approval via Telegram:

| Action | Approval Method |
|---|---|
| Promote to demo_testing | Telegram `/promote` command |
| Promote to live_ready | Telegram `/promote` command |
| Strategy logic changes (demo/live) | Review via Telegram notification |
| Risk parameter modifications | Manual config edit |
| Demo/live retirements | Telegram `/retire` command |
| Resume after auto-pause | Telegram `/resume` command |

### Auto-Pause Mechanism

When drawdown exceeds 15%, the risk check creates a flag file:

```python
pause_flag = ".trading_paused"
with open(pause_flag, "w") as f:
    f.write(f"auto_pause_drawdown_{drawdown:.1f}")
```

The trading engine checks for this file at the start of each cycle and skips trading if it exists. Resuming requires human action via `/resume`.

---

## Monitoring

### Hourly Risk Check (supervisor.py --mode risk)

Runs every hour via `trading-risk-check.timer`:
1. Get account summary (balance, NAV, margin)
2. Check drawdown against 15% limit
3. Check pair exposure for each open position against 50% limit
4. Send Telegram alert if any threshold is breached

### Health Check (supervisor.py --mode health)

Runs every 5 minutes via `trading-health.timer`:
1. Verify OANDA API connectivity
2. Verify database accessibility
3. Check for stuck trades
4. Send Telegram alert on any failure
