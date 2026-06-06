# Developer Guide

## How to Add a New Strategy

### Step 1: Create the Strategy File

Create a new file in `strategies/` (e.g., `strategies/my_strategy.py`):

```python
"""Description of your strategy."""
from __future__ import annotations
from typing import Any

import pandas as pd
import ta
import structlog

from strategies.base import BaseStrategy, Direction, Signal, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger(__name__)


@register
class MyStrategy(BaseStrategy):
    """Docstring describing the strategy logic."""

    # Identity
    name = "my_strategy"          # Must be unique
    family = "trend_following"    # trend_following | mean_reversion | breakout
    version = "1.0.0"

    # Regime compatibility
    compatible_regimes: list[str] = ["trending_up", "trending_down"]

    # Default parameters
    parameters: dict[str, Any] = {
        "fast_ema": 10,
        "slow_ema": 50,
        "atr_period": 14,
        "atr_sl_mult": 1.5,
        "atr_tp_mult": 2.5,
    }

    # Bounds for Optuna optimisation
    parameter_bounds: dict[str, tuple[float, float]] = {
        "fast_ema": (5, 20),
        "slow_ema": (30, 80),
        "atr_period": (10, 21),
        "atr_sl_mult": (0.8, 2.5),
        "atr_tp_mult": (1.5, 4.0),
    }

    # Target pairs
    pairs: list[str] = ["EUR_USD", "GBP_USD"]

    # Trading sessions (UTC hours)
    session_hours: list[tuple[int, int]] = [(7, 16), (12, 21)]

    def required_indicators(self) -> list[str]:
        return ["EMA(fast)", "EMA(slow)", "ATR"]

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        fast = int(self.param("fast_ema"))
        slow = int(self.param("slow_ema"))
        atr_p = int(self.param("atr_period"))

        df["fast_ema"] = ta.trend.EMAIndicator(df["close"], window=fast).ema_indicator()
        df["slow_ema"] = ta.trend.EMAIndicator(df["close"], window=slow).ema_indicator()
        df["atr"] = ta.volatility.AverageTrueRange(
            df["high"], df["low"], df["close"], window=atr_p
        ).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str,
                        regime: str | None = None) -> Signal:
        if len(df) < 2 or df["atr"].iloc[-1] is None:
            return HOLD_SIGNAL

        # Session filter
        utc_hour = df.index[-1].hour if hasattr(df.index[-1], 'hour') else 12
        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        # Regime filter
        if regime and regime not in self.compatible_regimes:
            return HOLD_SIGNAL

        close = df["close"].iloc[-1]
        atr = df["atr"].iloc[-1]
        fast = df["fast_ema"].iloc[-1]
        slow = df["slow_ema"].iloc[-1]
        prev_fast = df["fast_ema"].iloc[-2]
        prev_slow = df["slow_ema"].iloc[-2]

        sl_mult = self.param("atr_sl_mult")
        tp_mult = self.param("atr_tp_mult")

        # BUY: fast EMA crosses above slow EMA
        if prev_fast <= prev_slow and fast > slow:
            return Signal(
                direction=Direction.BUY,
                entry_price=close,
                stop_loss=close - atr * sl_mult,
                take_profit=close + atr * tp_mult,
                confidence=0.6,
                reason="fast_ema_cross_above_slow",
            )

        # SELL: fast EMA crosses below slow EMA
        if prev_fast >= prev_slow and fast < slow:
            return Signal(
                direction=Direction.SELL,
                entry_price=close,
                stop_loss=close + atr * sl_mult,
                take_profit=close - atr * tp_mult,
                confidence=0.6,
                reason="fast_ema_cross_below_slow",
            )

        return HOLD_SIGNAL
```

### Step 2: Register in Database

The strategy is auto-discovered at import time via the `@register` decorator. To add it to the database:

```python
from db import init_db, get_session
from db.models import Strategy

init_db()
session = get_session()
s = Strategy(
    name="my_strategy",
    family="trend_following",
    lifecycle_stage="research",
)
s.set_pairs(["EUR_USD", "GBP_USD"])
s.set_parameters({"fast_ema": 10, "slow_ema": 50, "atr_period": 14,
                   "atr_sl_mult": 1.5, "atr_tp_mult": 2.5})
session.add(s)
session.commit()
session.close()
```

### Step 3: Backtest

The research engine will automatically pick up the new strategy and run it through the validation pipeline. To manually trigger:

```python
from strategies.registry import StrategyRegistry
from analysis.backtester import Backtester

registry = StrategyRegistry()
strategy = registry.get_strategy("my_strategy")
bt = Backtester(account_balance=10000.0, risk_pct=2.0)
# Provide pairs_data: dict[str, pd.DataFrame] with OHLCV data
result = bt.run(strategy, pairs_data)
print(result.summary())
```

### Checklist

- [ ] Extends `BaseStrategy`
- [ ] Has `@register` decorator
- [ ] Unique `name` attribute
- [ ] Valid `family` (trend_following, mean_reversion, breakout)
- [ ] `parameter_bounds` defined for all tuneable parameters
- [ ] `compatible_regimes` set appropriately
- [ ] `session_hours` reflect when the strategy should trade
- [ ] `calculate_indicators()` uses `self.param()` for all parameters
- [ ] `generate_signal()` checks session and regime filters
- [ ] Stop loss and take profit always set on actionable signals
- [ ] Uses ATR for dynamic SL/TP

---

## How to Add a New Instrument

### Step 1: Add to Configuration

Edit `config/settings.yaml`:

```yaml
pairs:
  # Add to the appropriate category
  commodities:
    - BCO_USD
    - WTICO_USD
    - NATGAS_USD
    - NEW_INSTRUMENT    # Add here

  # Also add to the universe list
  universe:
    # ...existing instruments...
    - NEW_INSTRUMENT
```

### Step 2: Add Pip Info

If the instrument has a non-standard pip size, add it to `engine/risk_checker.py` in the `_instrument_info()` function:

```python
def _instrument_info(pair: str) -> tuple[float, int]:
    p = pair.upper()
    # Add new instrument type
    if p.startswith("NEW"):
        return 0.01, 3  # (pip_size, price_precision)
    # ... existing logic ...
```

### Step 3: Backfill Data

```bash
# The backfill script fetches 10 years of M15 candles
python scripts/backfill_10yr.py
# Or fetch specific instruments
python scripts/fetch_cross_pairs.py
```

### Step 4: Assign to Strategies

Either edit strategy files to include the new pair, or use:

```bash
python scripts/update_strategy_pairs.py
```

---

## How to Modify the Research Pipeline

### Adding a New Exploration Dimension

Edit `analysis/parameter_explorer.py` and add your dimension to the `broad_exploration()` method:

1. Define the dimension values (e.g., new filter types)
2. Add to the job generation loop
3. Include in the backtest worker args

### Adding a New Validation Method

1. Create a new file in `analysis/` (e.g., `analysis/my_validation.py`)
2. Define result dataclass and validation logic
3. Integrate into the research loop in `supervisor.py`
4. Add promotion gate thresholds to `config/thresholds.yaml`

### Modifying Promotion Gates

Edit `config/thresholds.yaml`:

```yaml
promotion_gates:
  backtest_to_optimise:
    min_profit_factor: 1.0
    min_trades: 30
    min_sharpe: 0.0
  optimise_to_demo:
    min_wfe: 0.5
    sensitivity_tolerance_pct: 20
    min_sharpe: 0.5
```

---

## Testing

### Running Tests

```bash
# Activate virtual environment
source venv/bin/activate

# Run all tests
python -m pytest tests/ -v

# Run with coverage
python -m pytest tests/ -v --cov=. --cov-report=term-missing

# Run specific test
python -m pytest tests/test_core.py -v -k "test_name"
```

### Test Structure

Tests are in `tests/test_core.py` and cover:
- Strategy instantiation and signal generation
- Risk checker validation logic
- Position sizing calculations
- Database model operations
- Backtester correctness
- Configuration loading

### Writing Tests

```python
import pytest
from strategies.registry import StrategyRegistry
from strategies.base import Direction

def test_my_strategy_generates_signal():
    registry = StrategyRegistry()
    strategy = registry.get_strategy("my_strategy")

    # Create test data
    import pandas as pd
    import numpy as np
    dates = pd.date_range("2024-01-01", periods=100, freq="15min")
    df = pd.DataFrame({
        "open": np.random.randn(100).cumsum() + 100,
        "high": np.random.randn(100).cumsum() + 101,
        "low": np.random.randn(100).cumsum() + 99,
        "close": np.random.randn(100).cumsum() + 100,
        "volume": np.random.randint(100, 1000, 100),
    }, index=dates)

    df = strategy.calculate_indicators(df)
    signal = strategy.generate_signal(df, "EUR_USD")
    assert signal.direction in (Direction.BUY, Direction.SELL, Direction.HOLD)
```

### pytest Configuration

From `pyproject.toml`:

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

---

## Code Standards

### Type Hints

All public functions must have type hints:

```python
def calculate_position_size(
    self,
    account_balance: float,
    risk_pct: float,
    sl_distance: float,
    pair: str,
    current_price: float = 0.0,
) -> int:
```

### Logging

Use structlog with JSON format:

```python
import structlog
log = structlog.get_logger(__name__)

log.info("trade_executed", pair="EUR_USD", units=1000, direction="BUY")
log.warning("risk_limit_approaching", drawdown_pct=12.5)
log.error("api_error", error=str(e), pair="GBP_USD")
```

### Configuration

All configuration lives in YAML files, never hardcoded:

```python
from config import SETTINGS
risk_pct = SETTINGS["risk"]["max_risk_per_trade_pct"]
```

### Strategy Parameters

Always use `self.param()` to access parameters (supports per-pair overrides):

```python
# Good
fast = int(self.param("fast_ema"))

# Bad - bypasses per-pair parameter system
fast = self.parameters["fast_ema"]
```

---

## Key Design Decisions and Trade-offs

### Why M15 Timeframe?

- Short enough for meaningful trade frequency (multiple signals per day)
- Long enough to avoid noise and spread impact
- OANDA provides reliable M15 candle data with low latency
- 10 years of M15 data gives ~8.9M candles for robust backtesting

### Why SQLite?

- Zero configuration, no separate database process
- Sufficient for a single-user trading system
- File-based: easy to backup, copy, inspect
- Trade-off: write contention under high load (mitigated by asyncio thread pool)

### Why Separate Processes (Not Threads)?

- Trading engine and research engine have different resource profiles
- Research engine can crash or hang without affecting trading
- systemd provides automatic restart, watchdog, and resource limits
- Trade-off: slightly higher memory usage than a single process

### Why Per-Pair Parameters?

- Different instruments have different volatility characteristics
- A single parameter set cannot be optimal across all pairs
- Per-pair optimisation captures instrument-specific behaviour
- Trade-off: more parameters to maintain, risk of overfitting per pair

### Why Multiple Validation Methods?

- No single method catches all forms of overfitting
- WFO catches temporal overfitting
- CPCV catches data-snooping bias
- Monte Carlo catches fragile strategies
- Trade-off: slower promotion pipeline, but much higher confidence in promoted strategies

### Why Demo Only?

- Safety first: the system is in active development
- Demo provides realistic execution with zero financial risk
- The `CLAUDE.md` agent rules enforce this at the code generation level
- Transition to live requires explicit human decision and code changes
