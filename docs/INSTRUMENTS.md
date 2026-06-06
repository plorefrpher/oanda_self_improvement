# Instrument Coverage

## Universe Overview

The system trades 35 instruments across 6 asset classes, all available on OANDA's practice environment.

| Asset Class | Count | Instruments |
|---|---|---|
| Forex Majors | 7 | EUR_USD, GBP_USD, USD_JPY, USD_CHF, AUD_USD, USD_CAD, NZD_USD |
| Forex Crosses | 15 | EUR_GBP, EUR_JPY, GBP_JPY, EUR_AUD, EUR_CAD, EUR_NZD, GBP_AUD, GBP_CAD, GBP_NZD, AUD_JPY, NZD_JPY, CAD_JPY, CHF_JPY, AUD_NZD, AUD_CAD |
| Metals | 2 | XAU_USD (gold), XAG_USD (silver) |
| Indices | 6 | UK100_GBP, US30_USD, SPX500_USD, NAS100_USD, DE30_EUR, JP225_USD |
| Commodities | 3 | BCO_USD (Brent), WTICO_USD (WTI), NATGAS_USD |
| Bonds | 2 | USB10Y_USD, UK10YB_GBP |
| **Total** | **35** | |

---

## Forex Majors

| Instrument | Description | Pip Size | Precision | Typical Spread | Active Sessions |
|---|---|---|---|---|---|
| EUR_USD | Euro / US Dollar | 0.0001 | 5 | 0.6-1.0 pips | London, New York |
| GBP_USD | British Pound / US Dollar | 0.0001 | 5 | 0.9-1.5 pips | London, New York |
| USD_JPY | US Dollar / Japanese Yen | 0.01 | 3 | 0.7-1.2 pips | London, New York, Asian |
| USD_CHF | US Dollar / Swiss Franc | 0.0001 | 5 | 1.0-1.8 pips | London, New York |
| AUD_USD | Australian Dollar / US Dollar | 0.0001 | 5 | 0.8-1.4 pips | Asian, London |
| USD_CAD | US Dollar / Canadian Dollar | 0.0001 | 5 | 1.0-1.8 pips | New York |
| NZD_USD | New Zealand Dollar / US Dollar | 0.0001 | 5 | 1.2-2.0 pips | Asian |

---

## Forex Crosses

| Instrument | Description | Pip Size | Precision | Typical Spread |
|---|---|---|---|---|
| EUR_GBP | Euro / British Pound | 0.0001 | 5 | 0.9-1.5 pips |
| EUR_JPY | Euro / Japanese Yen | 0.01 | 3 | 1.0-1.8 pips |
| GBP_JPY | Pound / Japanese Yen | 0.01 | 3 | 1.5-3.0 pips |
| EUR_AUD | Euro / Australian Dollar | 0.0001 | 5 | 1.5-2.5 pips |
| EUR_CAD | Euro / Canadian Dollar | 0.0001 | 5 | 1.5-2.5 pips |
| EUR_NZD | Euro / New Zealand Dollar | 0.0001 | 5 | 2.0-3.5 pips |
| GBP_AUD | Pound / Australian Dollar | 0.0001 | 5 | 2.0-3.5 pips |
| GBP_CAD | Pound / Canadian Dollar | 0.0001 | 5 | 2.0-3.5 pips |
| GBP_NZD | Pound / New Zealand Dollar | 0.0001 | 5 | 3.0-5.0 pips |
| AUD_JPY | Australian Dollar / Yen | 0.01 | 3 | 1.2-2.0 pips |
| NZD_JPY | New Zealand Dollar / Yen | 0.01 | 3 | 1.5-2.5 pips |
| CAD_JPY | Canadian Dollar / Yen | 0.01 | 3 | 1.5-2.5 pips |
| CHF_JPY | Swiss Franc / Yen | 0.01 | 3 | 1.5-2.5 pips |
| AUD_NZD | Australian / New Zealand Dollar | 0.0001 | 5 | 1.5-2.5 pips |
| AUD_CAD | Australian / Canadian Dollar | 0.0001 | 5 | 1.5-2.5 pips |

---

## Metals

| Instrument | Description | Pip Size | Precision | Typical Spread | Notes |
|---|---|---|---|---|---|
| XAU_USD | Gold / US Dollar | 0.01 | 3 | 0.20-0.40 USD | 1 unit = 1 troy oz |
| XAG_USD | Silver / US Dollar | 0.001 | 4 | 0.02-0.04 USD | 1 unit = 1 troy oz |

Gold trades with wider ATR multipliers (default 2.0x SL, 3.0x TP) due to its higher volatility. The `gold_momentum` strategy is specifically designed for XAU_USD.

---

## Indices

| Instrument | Description | Pip Size | Precision | Typical Spread | Notes |
|---|---|---|---|---|---|
| UK100_GBP | FTSE 100 | 1.0 | 1 | 1.0-2.0 pts | GBP-denominated |
| US30_USD | Dow Jones 30 | 1.0 | 1 | 2.0-4.0 pts | |
| SPX500_USD | S&P 500 | 1.0 | 1 | 0.4-0.8 pts | |
| NAS100_USD | Nasdaq 100 | 1.0 | 1 | 1.0-2.0 pts | |
| DE30_EUR | DAX 30 | 1.0 | 1 | 1.0-2.0 pts | EUR-denominated |
| JP225_USD | Nikkei 225 | 1.0 | 1 | 6.0-10.0 pts | |

The `index_trend` strategy targets US30_USD, SPX500_USD, NAS100_USD, and UK100_GBP.

---

## Commodities

| Instrument | Description | Pip Size | Precision | Typical Spread | Notes |
|---|---|---|---|---|---|
| BCO_USD | Brent Crude Oil | 0.01 | 3 | 0.03-0.05 USD | |
| WTICO_USD | WTI Crude Oil | 0.01 | 3 | 0.03-0.05 USD | |
| NATGAS_USD | Natural Gas | 0.001 | 4 | 0.005-0.010 USD | Higher volatility |

The `oil_breakout` strategy targets BCO_USD and WTICO_USD.

---

## Bonds

| Instrument | Description | Pip Size | Precision | Typical Spread | Notes |
|---|---|---|---|---|---|
| USB10Y_USD | US 10-Year Treasury | 0.01 | 3 | 0.03-0.06 | |
| UK10YB_GBP | UK 10-Year Gilt | 0.01 | 3 | 0.03-0.06 | GBP-denominated |

---

## Pip Size Reference

The `_instrument_info()` function in `engine/risk_checker.py` determines pip size and price precision for any instrument:

| Instrument Type | Pip Size | Price Precision (decimal places) |
|---|---|---|
| Standard forex | 0.0001 | 5 |
| JPY pairs | 0.01 | 3 |
| Gold (XAU) | 0.01 | 3 |
| Silver (XAG) | 0.001 | 4 |
| Indices | 1.0 | 1 |
| Oil (BCO, WTICO) | 0.01 | 3 |
| Natural Gas | 0.001 | 4 |
| Bonds | 0.01 | 3 |

---

## Trading Sessions

The system defines four session windows in UTC:

| Session | Start UTC | End UTC | Key Markets |
|---|---|---|---|
| London | 07:00 | 16:00 | EUR, GBP, CHF pairs |
| New York | 12:00 | 21:00 | USD pairs, indices |
| Overlap | 12:00 | 16:00 | Highest liquidity |
| Asian | 00:00 | 09:00 | JPY, AUD, NZD pairs |

Each strategy specifies its own `session_hours` based on which sessions suit its logic:
- Breakout strategies: often only trade the first hour of London (07-08)
- Trend following: London + New York (07-21)
- Mean reversion: London + New York (07-21)

---

## Position Sizing Examples

### Forex (EUR_USD)
```
Balance: 10,000 GBP, Risk: 2%, SL: 30 pips
Risk amount: 200 GBP
Pip value: 0.0001 * 0.79 = 0.000079 GBP/pip/unit
Units: 200 / (30 * 0.000079) = ~84,388 units
Capped at: 1,000 units (safety cap)
```

### Gold (XAU_USD)
```
Balance: 10,000 GBP, Risk: 2%, SL: 200 pips (= $2.00)
Risk amount: 200 GBP
Pip value: 0.01 * 0.79 = 0.0079 GBP/pip/unit
Units: 200 / (200 * 0.0079) = ~126 units
Capped at: 1 unit (safety cap)
```

### Index (US30_USD)
```
Balance: 10,000 GBP, Risk: 2%, SL: 100 points
Risk amount: 200 GBP
Pip value: 1.0 * 0.79 = 0.79 GBP/pip/unit
Units: 200 / (100 * 0.79) = ~2.5 units
Capped at: 1 unit (safety cap)
```

### Oil (WTICO_USD)
```
Balance: 10,000 GBP, Risk: 2%, SL: 50 pips (= $0.50)
Risk amount: 200 GBP
Pip value: 0.01 * 0.79 = 0.0079 GBP/pip/unit
Units: 200 / (50 * 0.0079) = ~506 units
Capped at: 1 unit (safety cap)
```

Note: Safety caps are deliberately conservative for the demo account. In production, these would be adjusted based on actual account size and risk appetite.

---

## Instrument Scoring

The system scores instruments using four weighted criteria (from `config/settings.yaml`):

| Criterion | Weight | Description |
|---|---|---|
| Spread-to-ATR ratio | 0.4 | Lower is better -- measures cost efficiency |
| ADX strength | 0.2 | Higher is better -- measures trendiness |
| Hurst exponent | 0.2 | Measures persistence (> 0.5 = trending, < 0.5 = mean-reverting) |
| Volatility | 0.2 | Moderate volatility preferred |

Scores are computed by `analysis/instrument_scorer.py` with a minimum observation period of 2 weeks.
