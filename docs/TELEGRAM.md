# Telegram Bot

The Telegram bot provides a two-way interface for monitoring and controlling the trading system. It runs as an always-on systemd service and supports 14 commands. Code is in `telegram_bot/bot.py`.

## Setup

### Prerequisites

1. Create a Telegram bot via [@BotFather](https://t.me/BotFather) and get the API token
2. Send a message to your bot to start a conversation
3. Get your chat ID (the bot displays it on `/start`)

### Environment Variables

```bash
# In .env
BOT_API=your_telegram_bot_token
TELEGRAM_CHAT_ID=your_chat_id
```

### Running

```bash
# Direct
python telegram_bot/bot.py

# Via systemd
sudo systemctl start telegram-bot
```

## Commands

### Monitoring Commands

| Command | Description |
|---|---|
| `/start` | Show chat ID and register for notifications |
| `/help` | List all available commands |
| `/status` | Account summary: balance, NAV, unrealised P&L, margin used, open trades count |
| `/positions` | Open positions with instrument, units, direction, and current P&L |
| `/portfolio` | Strategies grouped by lifecycle stage with counts |
| `/pairs` | Instrument scores and currently active trading pairs |
| `/risk` | Risk metrics: portfolio exposure, drawdown, margin utilisation |
| `/report` | On-demand performance report (P&L, Sharpe, win rate) |

### Strategy Management Commands

| Command | Description |
|---|---|
| `/strategy <name>` | Detailed strategy status: lifecycle stage, backtest metrics, live metrics, parameters |
| `/promote <name>` | Manually promote a strategy to its next lifecycle stage |
| `/retire <name>` | Retire a strategy with optional reason |
| `/research` | View research queue: pending directions, in-progress work, recent discoveries |

### Control Commands

| Command | Description |
|---|---|
| `/pause` | Pause all trading (creates a pause flag file; engine checks on each cycle) |
| `/resume` | Resume trading (removes the pause flag file) |

## Notification Types

The system sends proactive notifications for important events:

### Trade Notifications
- New trade opened (strategy, pair, direction, entry, SL, TP, units)
- Trade closed (strategy, pair, direction, P&L, hold time)
- Trade modified (SL/TP update)

### Portfolio Notifications
- Strategy promoted (from stage → to stage)
- Strategy retired (name, reason)
- Research discovery (new candidate found)

### Risk Alerts
- Drawdown warning (10% threshold)
- Drawdown critical (15% threshold, trading paused)
- Pair exposure warning (approaching 50% limit)
- Margin warning (approaching maintenance margin)

### System Alerts
- Engine started/stopped
- Health check failure (API down, stuck trades, DB issues)
- Daily summary (end-of-day portfolio report)

## Message Formatting

Messages use HTML formatting for readability:

```
📊 <b>Daily Summary</b>

<b>Account:</b> £10,234.56 (+£45.23 today)
<b>Open trades:</b> 3
<b>Drawdown:</b> 2.1%

<b>Portfolio:</b>
• Backtest: 12 strategies
• Optimise: 5 strategies
• Demo: 0 strategies

<b>Today's trades:</b>
✅ EUR_USD long +£12.50 (ema_crossover)
❌ GBP_JPY short -£8.30 (mean_reversion)
```

## Authorisation

Only the chat ID specified in `TELEGRAM_CHAT_ID` can issue commands. Messages from other chat IDs are silently ignored. This prevents unauthorised control of the trading system.

## Troubleshooting

### "Conflict: terminated by other getUpdates request"

This means multiple bot instances are running simultaneously. Only one process can poll for updates at a time.

**Fix:** Stop all instances and restart only one:
```bash
# Check for multiple processes
ps aux | grep telegram
# Stop duplicate instances
sudo systemctl stop telegram-bot
pkill -f "telegram_bot/bot.py"
# Restart single instance
sudo systemctl start telegram-bot
```

### Bot not responding

1. Check the service is running: `systemctl status telegram-bot`
2. Check logs: `journalctl -u telegram-bot -n 50`
3. Verify the `BOT_API` token is correct in `.env`
4. Verify `TELEGRAM_CHAT_ID` matches your chat
