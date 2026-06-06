# Troubleshooting

Common issues and their solutions.

## Trading Engine

### Engine not placing trades

**Symptoms:** Engine is running but no trades appear in the database or on OANDA.

**Possible causes:**

1. **No strategies in demo_testing or live_ready.**
   The engine only loads strategies in these stages. Check with:
   ```bash
   sqlite3 trading.db "SELECT name, lifecycle_stage FROM strategies WHERE lifecycle_stage IN ('demo_testing', 'live_ready');"
   ```
   If empty, strategies need to be promoted. Use `/promote <name>` in Telegram or wait for the daily supervisor cycle.

2. **Outside trading sessions.**
   Strategies only generate signals during their configured session hours. Check the current UTC time against strategy session windows (default: London 07-16, New York 12-21).

3. **Trading is paused.**
   A previous drawdown event or manual `/pause` may have created a pause flag:
   ```bash
   ls -la .trading_paused
   ```
   Remove with `/resume` in Telegram or delete the file.

4. **All signals filtered by risk checker.**
   Check engine logs for risk rejection reasons:
   ```bash
   grep "risk_check.*rejected\|risk_check.*denied" logs/engine.log | tail -20
   ```

5. **Duplicate trade prevention.**
   If a strategy already has an open trade on a pair, new signals are skipped. Check open trades:
   ```bash
   sqlite3 trading.db "SELECT strategy_id, pair, status FROM trades WHERE status='open';"
   ```

### Engine crashes on startup

**Check logs:**
```bash
journalctl -u trading-bot -n 100 --no-pager
# or
tail -100 logs/engine.log
```

**Common causes:**
- Missing `.env` values (OANDA_ACCESS_TOKEN, OANDA_ACCOUNT_ID)
- Database locked by another process
- Network connectivity to OANDA API
- Python import errors (missing dependencies)

### OANDA API errors

| Error | Meaning | Fix |
|---|---|---|
| `401 Unauthorized` | Invalid or expired API token | Regenerate token in OANDA dashboard |
| `403 Forbidden` | Wrong account ID or environment | Check OANDA_ACCOUNT_ID and OANDA_ENVIRONMENT |
| `429 Too Many Requests` | Rate limited | Engine retries automatically; reduce poll frequency if persistent |
| `5xx Server Error` | OANDA outage | Engine retries automatically; wait for OANDA to recover |

## Strategy Lifecycle

### Strategies stuck in BACKTEST

Strategies need to pass all gates to advance:
```bash
sqlite3 trading.db "SELECT name, backtest_pf, backtest_sharpe FROM strategies WHERE lifecycle_stage='backtest';"
```

**Requirements for promotion to OPTIMISE:**
- Profit factor > 1.0
- Trade count >= 30
- Sharpe ratio > 0.0

Strategies failing these thresholds will remain in BACKTEST until reoptimised or retired.

### Strategies stuck in OPTIMISE

These need WFE > 0.5 AND human approval to reach DEMO_TESTING:
```bash
sqlite3 trading.db "SELECT name, backtest_wfe FROM strategies WHERE lifecycle_stage='optimise';"
```

**To promote manually:**
1. Via Telegram: `/promote <strategy_name>`
2. Via database (emergency only):
   ```bash
   sqlite3 trading.db "UPDATE strategies SET lifecycle_stage='demo_testing', promoted_at=datetime('now') WHERE name='strategy_name';"
   ```

### WFE is 0 or NULL

Walk-forward optimisation may not have run yet. Trigger it via the supervisor:
```bash
python supervisor.py --mode daily
```

Or run backtests directly:
```bash
python -c "
from analysis.backtester import Backtester
from strategies.registry import StrategyRegistry
# ... run backtest
"
```

## Supervisor / Agent SDK

### Supervisor not running

```bash
systemctl status trading-supervisor.timer
journalctl -u trading-supervisor -n 50
```

The supervisor runs on a timer (daily at 22:00 UTC). Check the timer is active:
```bash
systemctl list-timers trading-*
```

### Agent SDK errors

**Common issues:**
- Missing `ANTHROPIC_API_KEY` environment variable (if using Claude API directly)
- Claude Agent SDK not installed: `pip install claude-agent-sdk`
- Rate limits on Claude API calls

### Research engine not discovering strategies

```bash
sqlite3 trading.db "SELECT status, COUNT(*) FROM research_queue GROUP BY status;"
```

If all directions are `completed` or `abandoned`, the research engine has exhausted its queue. New directions are added by the daily improvement cycle.

## Database

### Database locked

SQLite allows only one writer at a time. If the database is locked:

```bash
# Find processes using the database
fuser trading.db
# or
lsof trading.db
```

**Fix:** Usually caused by a crashed process holding a lock. Kill the stale process or wait for it to finish.

### Database is large (>2GB)

The candles table dominates database size (~8.9M rows). To check:
```bash
sqlite3 trading.db "SELECT COUNT(*) FROM candles;"
sqlite3 trading.db "SELECT pair, COUNT(*) FROM candles GROUP BY pair ORDER BY COUNT(*) DESC LIMIT 5;"
```

**To reduce size:**
```bash
# Remove old candles beyond 5 years (optional)
sqlite3 trading.db "DELETE FROM candles WHERE timestamp < datetime('now', '-5 years');"
sqlite3 trading.db "VACUUM;"  # Reclaim disk space
```

### Corrupt database

If SQLite reports corruption:
```bash
sqlite3 trading.db "PRAGMA integrity_check;"
```

**Recovery:**
```bash
# Attempt repair
sqlite3 trading.db ".dump" | sqlite3 trading_recovered.db
mv trading.db trading_corrupt.bak
mv trading_recovered.db trading.db
```

## Telegram Bot

### "Conflict: terminated by other getUpdates request"

Multiple bot instances polling simultaneously. See [Telegram docs](TELEGRAM.md#troubleshooting) for fix.

### Bot not responding to commands

1. Verify service: `systemctl status telegram-bot`
2. Check chat ID: `grep TELEGRAM_CHAT_ID .env`
3. Check token: `grep BOT_API .env`
4. View logs: `tail -50 logs/telegram.log`

## systemd Services

### Checking service status

```bash
# All trading services
systemctl list-units 'trading*' 'telegram*' 'strategy*'

# Detailed status
systemctl status trading-bot
journalctl -u trading-bot -f  # follow logs
```

### Restarting services

```bash
sudo systemctl restart trading-bot
sudo systemctl restart telegram-bot
sudo systemctl restart strategy-research
```

### Timer not firing

```bash
# Check timer status
systemctl list-timers trading-*

# Check if the service ran
journalctl -u trading-supervisor --since "today"
```

## Logs

### Log files are very large

The supervisor log can grow to several GB. Configure rotation in `config/settings.yaml`:
```yaml
logging:
  max_file_size_mb: 10    # rotate at 10 MB
  backup_count: 5          # keep 5 rotated files
```

**Manual cleanup:**
```bash
# Check log sizes
du -sh logs/*

# Truncate (keep service running)
truncate -s 0 logs/supervisor.log
```

### Finding specific events in logs

```bash
# Recent errors
grep '"level":"error"' logs/engine.log | tail -20

# Trade executions
grep '"event":"trade_placed"' logs/engine.log | tail -10

# Risk rejections
grep '"event":"risk_rejected"' logs/engine.log | tail -10

# Promotion events
grep '"event":"strategy_promoted"' logs/supervisor.log | tail -10
```

All logs are JSON-formatted (structlog), so you can pipe to `jq` for parsing:
```bash
tail -100 logs/engine.log | jq 'select(.level == "error")'
```

## Performance Issues

### High CPU usage

Usually caused by the research engine running many Optuna trials:
```bash
top -p $(pgrep -f "supervisor.py --mode research")
```

**Mitigation:** Reduce `optuna_trials` in `config/settings.yaml` (default 200).

### High memory usage

Large backtests on many pairs can consume significant memory:
```bash
ps aux --sort=-%mem | head -5
```

**Mitigation:** The systemd service files include memory limits. Adjust in `systemd/strategy-research.service`:
```ini
MemoryMax=2G
```

### Slow database queries

Add indexes if queries are slow:
```bash
sqlite3 trading.db "EXPLAIN QUERY PLAN SELECT * FROM candles WHERE pair='EUR_USD' AND timestamp > '2025-01-01';"
```

Existing indexes should cover common queries. If not, check `db/models.py` for index definitions.
