# Glossary

Key terms and abbreviations used throughout the trading system.

## Strategy Lifecycle Stages

| Stage | Description |
|---|---|
| **RESEARCH** | Early exploration; agent is investigating a strategy idea |
| **BUILD** | Strategy code has been generated and passes basic structure checks |
| **BACKTEST** | Historical validation; strategy must pass PF > 1.0, 30+ trades, Sharpe > 0 |
| **OPTIMISE** | Walk-forward optimisation; strategy must achieve WFE > 0.5 |
| **DEMO TESTING** | Live trading on OANDA demo account; requires human approval to enter |
| **LIVE READY** | Approved for live trading after 2+ weeks of demo; requires human approval |
| **RETIRED** | No longer active; poor performance, overfitting, or regime change |

## Strategy Families

| Family | Description | Examples |
|---|---|---|
| **Trend-following** | Trade in the direction of the prevailing trend | EMA crossover, MACD composite, multi-TF pullback |
| **Mean-reversion** | Trade against extremes, expecting a return to the mean | Bollinger Band + RSI, RSI divergence, Williams %R |
| **Breakout** | Trade on momentum when price breaks through a level | ADX breakout, Bollinger squeeze, London breakout |

## Performance Metrics

| Metric | Abbreviation | Description |
|---|---|---|
| **Profit Factor** | PF | Gross wins / gross losses. PF > 1.0 means profitable |
| **Sharpe Ratio** | — | Risk-adjusted return: mean return / std deviation (annualised) |
| **Sortino Ratio** | — | Like Sharpe but only penalises downside volatility |
| **Walk-Forward Efficiency** | WFE | OOS Sharpe / IS Sharpe. Measures overfitting (> 0.5 is acceptable) |
| **Max Drawdown** | DD | Largest peak-to-trough decline in equity |
| **Win Rate** | — | Percentage of trades that were profitable |
| **Expectancy** | — | Expected P&L per trade: (avg_win * win%) - (avg_loss * loss%) |
| **Max Favourable Excursion** | MFE | Best unrealised P&L during a trade before exit |
| **Max Adverse Excursion** | MAE | Worst unrealised P&L during a trade before exit |
| **Risk of Ruin** | — | Monte Carlo probability of hitting max drawdown |

## Technical Indicators

| Indicator | Description |
|---|---|
| **EMA** | Exponential Moving Average (weighted towards recent prices) |
| **MACD** | Moving Average Convergence Divergence (trend momentum) |
| **RSI** | Relative Strength Index (overbought/oversold oscillator, 0-100) |
| **ATR** | Average True Range (volatility measure in price units) |
| **ADX** | Average Directional Index (trend strength, 0-100) |
| **Bollinger Bands** | Volatility bands around a moving average (mean +-2 std dev) |
| **Keltner Channel** | Volatility bands using ATR instead of standard deviation |
| **Stochastic** | Momentum oscillator comparing close to high-low range |
| **Williams %R** | Momentum oscillator similar to stochastic (inverted scale) |
| **CCI** | Commodity Channel Index (deviation from statistical mean) |
| **SAR** | Parabolic Stop and Reverse (trend-following trailing stop) |

## Validation Methods

| Method | Abbreviation | Description |
|---|---|---|
| **Walk-Forward Optimisation** | WFO | Rolling in-sample optimisation + out-of-sample testing |
| **Combinatorial Purged Cross-Validation** | CPCV | Time-series CV with look-ahead bias prevention |
| **Deflated Sharpe Ratio** | DSR | Sharpe ratio corrected for multiple testing |
| **Monte Carlo Simulation** | MC | Random resampling of trades to estimate confidence intervals |

## Market Regimes

| Regime | Description | Detected by |
|---|---|---|
| **trending_up** | Sustained upward price movement | HMM + GARCH + Wasserstein ensemble |
| **trending_down** | Sustained downward price movement | HMM + GARCH + Wasserstein ensemble |
| **ranging** | Price oscillating without clear direction | HMM + GARCH + Wasserstein ensemble |
| **high_vol** | Elevated volatility, no clear trend | HMM + GARCH + Wasserstein ensemble |

## System Components

| Term | Description |
|---|---|
| **Agent** | A Claude AI instance with a specialised system prompt and tool access |
| **Supervisor** | The master agent that orchestrates all other agents |
| **MCP Server** | Model Context Protocol server; exposes tools for agents to call |
| **Trading Engine** | The always-on asyncio loop that executes the trading cycle |
| **Research Engine** | The always-on agent that discovers and validates new strategies |
| **Promotion Gate** | Thresholds a strategy must pass to advance to the next lifecycle stage |
| **Auto-approve** | Actions the system can take without human confirmation |
| **Human approval** | Actions that require explicit operator confirmation |

## Instrument Types

| Type | Examples | Pip size |
|---|---|---|
| **Forex major** | EUR_USD, GBP_USD, USD_JPY | 0.0001 (0.01 for JPY) |
| **Forex cross** | EUR_GBP, GBP_JPY, EUR_AUD | 0.0001 (0.01 for JPY) |
| **Metal** | XAU_USD (gold), XAG_USD (silver) | 0.01 / 0.001 |
| **Index** | SPX500_USD, NAS100_USD, UK100_GBP | 1.0 |
| **Commodity** | BCO_USD (Brent), WTICO_USD (WTI), NATGAS_USD | 0.01 / 0.001 |
| **Bond** | USB10Y_USD, UK10YB_GBP | 0.01 |

## Abbreviations

| Abbreviation | Meaning |
|---|---|
| ATR | Average True Range |
| DD | Drawdown |
| EMA | Exponential Moving Average |
| HMM | Hidden Markov Model |
| IS | In-Sample (training data in WFO) |
| M15 | 15-minute candle timeframe |
| MFE / MAE | Max Favourable / Adverse Excursion |
| NAV | Net Asset Value |
| OOS | Out-of-Sample (test data in WFO) |
| PF | Profit Factor |
| SL | Stop-Loss |
| TP | Take-Profit |
| WFE | Walk-Forward Efficiency |
| WFO | Walk-Forward Optimisation |
