# Operations Guide

## systemd Services

The system runs as three always-on services and three timer-triggered oneshot services.

### Always-On Services

#### trading-bot.service

The core trading engine. Polls OANDA every 15 minutes, evaluates strategies, and places orders.

```ini
[Service]
Type=notify
ExecStart=.../venv/bin/python -u engine/bot.py
Restart=on-failure
RestartSec=10
WatchdogSec=300        # 5 min watchdog
MemoryMax=1G
```

#### strategy-research.service

The always-on research engine. Continuously explores and validates new strategies.

```ini
[Service]
Type=notify
ExecStart=.../venv/bin/python -u supervisor.py --mode research
Restart=on-failure
RestartSec=30
WatchdogSec=600        # 10 min watchdog
MemoryMax=2G
```

#### telegram-bot.service

Two-way Telegram interface for monitoring and control.

```ini
[Service]
Type=simple
ExecStart=.../venv/bin/python -u telegram_bot/bot.py
Restart=on-failure
RestartSec=10
```

### Timer-Triggered Services

#### trading-health.timer / trading-health.service

Health check every 5 minutes:
- OANDA API connectivity
- Database accessibility
- Stuck trade detection
- Margin level verification

```ini
[Timer]
OnBootSec=60           # First run 60s after boot
OnUnitActiveSec=300    # Then every 5 min
```

#### trading-risk-check.timer / trading-risk-check.service

Hourly risk assessment:
- Portfolio drawdown check (auto-pause at 15%)
- Pair exposure limits (50% max)
- Position concentration warnings

```ini
[Timer]
OnBootSec=300          # First run 5 min after boot
OnUnitActiveSec=3600   # Then every hour
```

#### trading-supervisor.timer / trading-supervisor.service

Daily improvement cycle at 22:00 UTC:
- Performance analysis across all strategies
- Promotion and retirement decisions
- Parameter reoptimisation
- Research queue updates
- Portfolio risk review
- Telegram summary

```ini
[Timer]
OnCalendar=*-*-* 22:00:00 UTC
Persistent=true        # Catch up if missed
```

### Resource Management

| Service | MemoryMax | CPUQuota | Nice |
|---|---|---|---|
| trading-bot | 1G | (default) | (default) |
| strategy-research | 2G | 800% (8 cores) | 10 (lower priority) |
| telegram-bot | (default) | (default) | (default) |

The research engine uses `MAX_WORKERS=6` for parallel backtesting, leaving CPU headroom for the trading engine and system processes.

---

## Managing Services

### Start/Stop/Restart

```bash
# Start all services
sudo systemctl start trading-bot strategy-research telegram-bot

# Enable at boot
sudo systemctl enable trading-bot strategy-research telegram-bot
sudo systemctl enable trading-health.timer trading-risk-check.timer trading-supervisor.timer

# Restart a specific service
sudo systemctl restart trading-bot

# Stop all
sudo systemctl stop trading-bot strategy-research telegram-bot
```

### Check Status

```bash
# Service status
sudo systemctl status trading-bot
sudo systemctl status strategy-research
sudo systemctl status telegram-bot

# Timer status
sudo systemctl list-timers trading-*

# Recent logs
sudo journalctl -u trading-bot --since "1 hour ago" -f
sudo journalctl -u strategy-research --since "1 hour ago"
```

### Install Services

```bash
# Copy unit files
sudo cp /home/david/oanda_self_improvement/systemd/*.service /etc/systemd/system/
sudo cp /home/david/oanda_self_improvement/systemd/*.timer /etc/systemd/system/

# Reload systemd
sudo systemctl daemon-reload

# Enable and start
sudo systemctl enable --now trading-bot strategy-research telegram-bot
sudo systemctl enable --now trading-health.timer trading-risk-check.timer trading-supervisor.timer
```

---

## Log Files

All logging uses structlog in JSON format with rotating file handlers.

| Log File | Purpose | Max Size | Backups |
|---|---|---|---|
| `logs/trades.log` | Trade execution records | 10 MB | 5 |
| `logs/errors.log` | Error events | 10 MB | 5 |
| `logs/performance.log` | Performance metrics | 10 MB | 5 |
| `logs/system.log` | General system events | 10 MB | 5 |

### Viewing Logs

```bash
# Real-time trade log
tail -f logs/trades.log | python -m json.tool

# Recent errors
tail -50 logs/errors.log | python -m json.tool

# System events for a specific strategy
grep "ema_crossover" logs/system.log | python -m json.tool

# journalctl for systemd output
sudo journalctl -u trading-bot -f
```

---

## Telegram Commands

The Telegram bot provides 14 commands for monitoring and control:

### Monitoring Commands

| Command | Description |
|---|---|
| `/start` | Connect bot, display chat ID |
| `/help` | List all available commands |
| `/status` | Account summary: balance, NAV, margin, unrealised P&L, open trade count |
| `/positions` | Open positions with direction, units, and unrealised P&L per instrument |
| `/portfolio` | Strategy portfolio grouped by lifecycle stage with metrics |
| `/strategy <name>` | Detailed strategy info: family, stage, pairs, parameters, backtest and live metrics |
| `/research` | Research queue (pending items) and recent discoveries |
| `/report` | On-demand daily performance report: trades, wins, losses, win rate, P&L |
| `/risk` | Risk metrics: balance, NAV, drawdown, margin used/available, closeout percentage |
| `/pairs` | Full instrument universe listing |

### Control Commands

| Command | Description |
|---|---|
| `/pause` | Pause all trading immediately (creates `.trading_paused` flag) |
| `/resume` | Resume trading (removes `.trading_paused` flag) |
| `/promote <name>` | Manually promote a strategy to the next lifecycle stage |
| `/retire <name>` | Manually retire a strategy |

### Security

- All commands except `/start` check the `TELEGRAM_CHAT_ID` environment variable
- Only messages from the authorized chat ID are processed
- The chat ID is displayed on first `/start` for easy setup

### Automatic Alerts

The system sends alerts automatically:

| Trigger | Alert |
|---|---|
| Health check failure | OANDA API or DB connectivity issues |
| Drawdown > 10% | Warning: drawdown approaching limit |
| Drawdown > 15% | CRITICAL: trading auto-paused |
| Pair exposure > 50% | Single pair concentration warning |
| Daily cycle complete | Portfolio status, promotions, retirements, P&L summary |

---

## Troubleshooting

### Trading Engine Not Starting

```bash
# Check service status
sudo systemctl status trading-bot

# Check for .env file
ls -la /home/david/oanda_self_improvement/.env

# Verify OANDA credentials
python -c "
import os
from dotenv import load_dotenv
load_dotenv()
print('Token set:', bool(os.getenv('OANDA_ACCESS_TOKEN')))
print('Account set:', bool(os.getenv('OANDA_ACCOUNT_ID')))
print('Environment:', os.getenv('OANDA_ENVIRONMENT'))
"

# Test OANDA connectivity
python -c "
import oandapyV20, os
from dotenv import load_dotenv
load_dotenv()
client = oandapyV20.API(
    access_token=os.getenv('OANDA_ACCESS_TOKEN'),
    environment=os.getenv('OANDA_ENVIRONMENT', 'practice')
)
import oandapyV20.endpoints.accounts as accounts
r = accounts.AccountSummary(os.getenv('OANDA_ACCOUNT_ID'))
client.request(r)
print('Connected! Balance:', r.response['account']['balance'])
"
```

### No Strategies Active

```bash
# Check for strategies in demo_testing or live_ready stages
python -c "
from db import init_db, get_session
from db.models import Strategy
init_db()
session = get_session()
for s in session.query(Strategy).all():
    print(f'{s.name}: {s.lifecycle_stage}')
session.close()
"

# Promote a strategy manually (or use /promote via Telegram)
```

### Trading Paused

```bash
# Check for pause flag
ls -la /home/david/oanda_self_improvement/.trading_paused

# View pause reason
cat /home/david/oanda_self_improvement/.trading_paused

# Resume (or use /resume via Telegram)
rm /home/david/oanda_self_improvement/.trading_paused
```

### Database Issues

```bash
# Check database file
ls -la /home/david/oanda_self_improvement/trading.db

# Test database
python -c "
from db import init_db, get_session
from db.models import Strategy, Trade, Candle
init_db()
session = get_session()
print('Strategies:', session.query(Strategy).count())
print('Trades:', session.query(Trade).count())
print('Candles:', session.query(Candle).count())
session.close()
"

# Reinitialise (creates tables if missing)
python -c "from db import init_db; init_db()"
```

### Research Engine Using Too Much CPU

```bash
# Check resource usage
top -p $(pgrep -f "supervisor.py --mode research")

# The research engine limits itself to MAX_WORKERS=6
# If still too much, reduce in analysis/parameter_explorer.py and analysis/monte_carlo.py

# Restart with lower priority
sudo systemctl restart strategy-research
```

### Telegram Bot Not Responding

```bash
# Check service
sudo systemctl status telegram-bot

# Verify bot token
python -c "
import os
from dotenv import load_dotenv
load_dotenv()
print('BOT_API set:', bool(os.getenv('BOT_API')))
print('CHAT_ID set:', bool(os.getenv('TELEGRAM_CHAT_ID')))
"

# Test send
python -c "
import asyncio
from telegram_bot.bot import *
# Check if bot starts without error
"
```

### Missing Historical Data

```bash
# Check candle count
python -c "
from db import init_db, get_session
from db.models import Candle
init_db()
session = get_session()
from sqlalchemy import func
counts = session.query(Candle.pair, func.count()).group_by(Candle.pair).all()
for pair, count in sorted(counts, key=lambda x: -x[1]):
    print(f'{pair}: {count:,} candles')
session.close()
"

# Backfill if needed
python scripts/backfill_10yr.py
```

---

## Environment Variables

Required in `/home/david/oanda_self_improvement/.env`:

| Variable | Description |
|---|---|
| `OANDA_ACCESS_TOKEN` | OANDA API v20 access token |
| `OANDA_ACCOUNT_ID` | OANDA account ID (e.g., `101-004-XXXXXXX-001`) |
| `OANDA_ENVIRONMENT` | `practice` for demo, `live` for production |
| `BOT_API` | Telegram bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | Your Telegram chat ID for authorization |
