"""Two-way Telegram bot for the trading system."""
import os
import sys
import json
import asyncio
import signal
from datetime import datetime, timezone

from dotenv import load_dotenv
from telegram import Update, BotCommand
from telegram.ext import (
    Application, CommandHandler, ContextTypes, MessageHandler, filters
)

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from log_setup import setup_logging, get_logger
from db import get_session, init_db
from db.models import Strategy, Trade, Performance, ResearchQueue
from sqlalchemy import func, desc

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))

setup_logging()
log = get_logger("telegram_bot")

BOT_TOKEN = os.getenv("BOT_API", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# Pause flag file
PAUSE_FLAG = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".trading_paused")


def is_authorized(update: Update) -> bool:
    """Check if the message is from the authorized chat."""
    if not CHAT_ID:
        return True  # No chat ID configured, allow all (first-time setup)
    return str(update.effective_chat.id) == CHAT_ID


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command — show welcome and save chat ID."""
    chat_id = update.effective_chat.id
    log.info("telegram_start", chat_id=chat_id)
    await update.message.reply_text(
        f"Trading Bot connected.\n"
        f"Your Chat ID: <code>{chat_id}</code>\n"
        f"Add this to your .env as TELEGRAM_CHAT_ID if not set.\n\n"
        f"Use /help for available commands.",
        parse_mode="HTML"
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List available commands."""
    if not is_authorized(update):
        return
    help_text = (
        "<b>Trading Bot Commands</b>\n\n"
        "/status — Account summary & today's P&L\n"
        "/positions — Open positions with unrealised P&L\n"
        "/portfolio — Strategy portfolio by lifecycle stage\n"
        "/strategy &lt;name&gt; — Detailed strategy status\n"
        "/promote &lt;name&gt; — Manually promote a strategy\n"
        "/retire &lt;name&gt; — Manually retire a strategy\n"
        "/research — Research queue & recent discoveries\n"
        "/pause — Pause all trading\n"
        "/resume — Resume trading\n"
        "/report — On-demand performance report\n"
        "/pairs — Current instrument scores & active pairs\n"
        "/risk — Risk metrics: exposure, drawdown, margin\n"
        "/help — This message"
    )
    await update.message.reply_text(help_text, parse_mode="HTML")


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Account summary and today's P&L."""
    if not is_authorized(update):
        return
    try:
        import oandapyV20
        import oandapyV20.endpoints.accounts as accounts

        client = oandapyV20.API(
            access_token=os.getenv("OANDA_ACCESS_TOKEN"),
            environment=os.getenv("OANDA_ENVIRONMENT", "practice")
        )
        account_id = os.getenv("OANDA_ACCOUNT_ID")
        r = accounts.AccountSummary(account_id)
        client.request(r)
        summary = r.response.get("account", {})

        paused = os.path.exists(PAUSE_FLAG)
        status_emoji = "PAUSED" if paused else "ACTIVE"

        text = (
            f"<b>Account Status: {status_emoji}</b>\n\n"
            f"Balance: {float(summary.get('balance', 0)):.2f}\n"
            f"NAV: {float(summary.get('NAV', 0)):.2f}\n"
            f"Unrealised P&L: {float(summary.get('unrealizedPL', 0)):.2f}\n"
            f"Margin Used: {float(summary.get('marginUsed', 0)):.2f}\n"
            f"Margin Available: {float(summary.get('marginAvailable', 0)):.2f}\n"
            f"Open Trades: {summary.get('openTradeCount', 0)}\n"
            f"Open Positions: {summary.get('openPositionCount', 0)}"
        )
        await update.message.reply_text(text, parse_mode="HTML")
    except Exception as e:
        log.error("status_error", error=str(e))
        await update.message.reply_text(f"Error fetching status: {e}")


async def cmd_positions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List open positions."""
    if not is_authorized(update):
        return
    try:
        import oandapyV20
        import oandapyV20.endpoints.positions as positions

        client = oandapyV20.API(
            access_token=os.getenv("OANDA_ACCESS_TOKEN"),
            environment=os.getenv("OANDA_ENVIRONMENT", "practice")
        )
        account_id = os.getenv("OANDA_ACCOUNT_ID")
        r = positions.OpenPositions(account_id)
        client.request(r)
        pos_list = r.response.get("positions", [])

        if not pos_list:
            await update.message.reply_text("No open positions.")
            return

        lines = ["<b>Open Positions</b>\n"]
        for p in pos_list:
            instrument = p["instrument"]
            long_units = float(p["long"]["units"])
            short_units = float(p["short"]["units"])
            unrealised = float(p.get("unrealizedPL", 0))
            direction = "LONG" if long_units > 0 else "SHORT"
            units = long_units if long_units > 0 else short_units
            lines.append(
                f"{instrument}: {direction} {abs(units):.0f} units, "
                f"P&L: {unrealised:+.2f}"
            )
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
    except Exception as e:
        log.error("positions_error", error=str(e))
        await update.message.reply_text(f"Error: {e}")


async def cmd_portfolio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show strategy portfolio by lifecycle stage."""
    if not is_authorized(update):
        return
    session = get_session()
    try:
        strategies = session.query(Strategy).order_by(Strategy.lifecycle_stage).all()
        if not strategies:
            await update.message.reply_text("No strategies in portfolio yet.")
            return

        stages = {}
        for s in strategies:
            stages.setdefault(s.lifecycle_stage, []).append(s)

        lines = ["<b>Strategy Portfolio</b>\n"]
        stage_order = ["live_ready", "demo_testing", "optimise", "backtest", "build", "research", "retired"]
        for stage in stage_order:
            if stage in stages:
                lines.append(f"\n<b>{stage.upper()}</b>")
                for s in stages[stage]:
                    metrics = ""
                    if s.backtest_pf:
                        metrics += f" PF:{s.backtest_pf:.2f}"
                    if s.backtest_sharpe:
                        metrics += f" Sharpe:{s.backtest_sharpe:.2f}"
                    if s.backtest_wfe:
                        metrics += f" WFE:{s.backtest_wfe:.2f}"
                    lines.append(f"  {s.name} ({s.family}){metrics}")

        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
    finally:
        session.close()


async def cmd_strategy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Detailed status of a specific strategy."""
    if not is_authorized(update):
        return
    if not context.args:
        await update.message.reply_text("Usage: /strategy <name>")
        return

    name = " ".join(context.args)
    session = get_session()
    try:
        s = session.query(Strategy).filter(Strategy.name == name).first()
        if not s:
            await update.message.reply_text(f"Strategy '{name}' not found.")
            return

        params = s.get_parameters()
        pairs = s.get_pairs()
        text = (
            f"<b>{s.name}</b>\n\n"
            f"Family: {s.family}\n"
            f"Stage: {s.lifecycle_stage}\n"
            f"Pairs: {', '.join(pairs) if pairs else 'None'}\n"
            f"Parameters: {json.dumps(params, indent=2)}\n\n"
            f"<b>Backtest Metrics</b>\n"
            f"Sharpe: {s.backtest_sharpe or 'N/A'}\n"
            f"Profit Factor: {s.backtest_pf or 'N/A'}\n"
            f"WFE: {s.backtest_wfe or 'N/A'}\n\n"
            f"<b>Live Metrics</b>\n"
            f"Sharpe: {s.live_sharpe or 'N/A'}\n"
            f"Profit Factor: {s.live_pf or 'N/A'}\n\n"
            f"Created: {s.created_at}\n"
            f"Updated: {s.updated_at}"
        )
        await update.message.reply_text(text, parse_mode="HTML")
    finally:
        session.close()


async def cmd_research(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show research queue and recent discoveries."""
    if not is_authorized(update):
        return
    session = get_session()
    try:
        queue = (session.query(ResearchQueue)
                 .filter(ResearchQueue.status.in_(["pending", "in_progress"]))
                 .order_by(ResearchQueue.priority)
                 .limit(10)
                 .all())

        recent = (session.query(ResearchQueue)
                  .filter(ResearchQueue.status == "completed")
                  .order_by(desc(ResearchQueue.completed_at))
                  .limit(5)
                  .all())

        lines = ["<b>Research Queue</b>\n"]
        if queue:
            for r in queue:
                lines.append(f"  [{r.priority}] {r.direction} ({r.status})")
        else:
            lines.append("  Queue is empty")

        lines.append("\n<b>Recent Discoveries</b>")
        if recent:
            for r in recent:
                lines.append(f"  {r.direction}: {r.result_notes or 'No notes'}")
        else:
            lines.append("  No recent discoveries")

        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
    finally:
        session.close()


async def cmd_pause(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Pause all trading."""
    if not is_authorized(update):
        return
    with open(PAUSE_FLAG, "w") as f:
        f.write(datetime.now(timezone.utc).isoformat())
    log.warning("trading_paused", by="telegram_command")
    await update.message.reply_text("Trading PAUSED. Use /resume to restart.")


async def cmd_resume(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Resume trading."""
    if not is_authorized(update):
        return
    if os.path.exists(PAUSE_FLAG):
        os.remove(PAUSE_FLAG)
    log.info("trading_resumed", by="telegram_command")
    await update.message.reply_text("Trading RESUMED.")


async def cmd_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Generate on-demand performance report."""
    if not is_authorized(update):
        return
    session = get_session()
    try:
        today = datetime.now(timezone.utc).date()
        trades_today = (session.query(Trade)
                        .filter(func.date(Trade.timestamp) == today)
                        .all())

        total_pnl = sum(t.pnl or 0 for t in trades_today)
        wins = sum(1 for t in trades_today if (t.pnl or 0) > 0)
        losses = sum(1 for t in trades_today if (t.pnl or 0) < 0)

        text = (
            f"<b>Daily Report — {today}</b>\n\n"
            f"Trades: {len(trades_today)}\n"
            f"Wins: {wins} | Losses: {losses}\n"
            f"Win Rate: {(wins/len(trades_today)*100) if trades_today else 0:.1f}%\n"
            f"Total P&L: {total_pnl:+.2f}\n"
        )
        await update.message.reply_text(text, parse_mode="HTML")
    finally:
        session.close()


async def cmd_risk(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show risk metrics."""
    if not is_authorized(update):
        return
    try:
        import oandapyV20
        import oandapyV20.endpoints.accounts as accounts

        client = oandapyV20.API(
            access_token=os.getenv("OANDA_ACCESS_TOKEN"),
            environment=os.getenv("OANDA_ENVIRONMENT", "practice")
        )
        account_id = os.getenv("OANDA_ACCOUNT_ID")
        r = accounts.AccountSummary(account_id)
        client.request(r)
        s = r.response.get("account", {})

        balance = float(s.get("balance", 0))
        nav = float(s.get("NAV", 0))
        drawdown = max(0, (balance - nav) / balance * 100) if balance > 0 else 0

        text = (
            f"<b>Risk Metrics</b>\n\n"
            f"Balance: {balance:.2f}\n"
            f"NAV: {nav:.2f}\n"
            f"Drawdown: {drawdown:.2f}%\n"
            f"Margin Used: {float(s.get('marginUsed', 0)):.2f}\n"
            f"Margin Available: {float(s.get('marginAvailable', 0)):.2f}\n"
            f"Margin Closeout %: {float(s.get('marginCloseoutPercent', 0))*100:.2f}%\n"
        )

        if drawdown > 15:
            text += "\nCRITICAL: Drawdown exceeds 15%!"
        elif drawdown > 10:
            text += "\nWARNING: Drawdown exceeds 10%"

        await update.message.reply_text(text, parse_mode="HTML")
    except Exception as e:
        log.error("risk_error", error=str(e))
        await update.message.reply_text(f"Error: {e}")


async def cmd_pairs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show active pairs and scores."""
    if not is_authorized(update):
        return
    # Show configured pairs from settings
    from config import SETTINGS
    pairs = SETTINGS.get("pairs", {}).get("universe", [])
    text = "<b>Pair Universe</b>\n\n" + "\n".join(f"  {p}" for p in pairs)
    await update.message.reply_text(text, parse_mode="HTML")


async def cmd_promote(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manually promote a strategy."""
    if not is_authorized(update):
        return
    if not context.args:
        await update.message.reply_text("Usage: /promote <strategy_name>")
        return

    name = " ".join(context.args)
    session = get_session()
    try:
        s = session.query(Strategy).filter(Strategy.name == name).first()
        if not s:
            await update.message.reply_text(f"Strategy '{name}' not found.")
            return

        stage_order = ["research", "build", "backtest", "optimise", "demo_testing", "live_ready"]
        if s.lifecycle_stage not in stage_order:
            await update.message.reply_text(f"Cannot promote from '{s.lifecycle_stage}'.")
            return

        current_idx = stage_order.index(s.lifecycle_stage)

        if current_idx >= len(stage_order) - 1:
            await update.message.reply_text(f"Cannot promote from '{s.lifecycle_stage}'.")
            return

        next_stage = stage_order[current_idx + 1]
        s.lifecycle_stage = next_stage
        s.promoted_at = datetime.now(timezone.utc)
        s.updated_at = datetime.now(timezone.utc)
        session.commit()

        log.info("strategy_promoted", name=name, from_stage=stage_order[current_idx], to_stage=next_stage, by="telegram")
        await update.message.reply_text(f"Strategy '{name}' promoted to {next_stage.upper()}.")
    finally:
        session.close()


async def cmd_retire(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manually retire a strategy."""
    if not is_authorized(update):
        return
    if not context.args:
        await update.message.reply_text("Usage: /retire <strategy_name>")
        return

    name = " ".join(context.args)
    session = get_session()
    try:
        s = session.query(Strategy).filter(Strategy.name == name).first()
        if not s:
            await update.message.reply_text(f"Strategy '{name}' not found.")
            return

        if s.lifecycle_stage == "retired":
            await update.message.reply_text(f"Strategy '{name}' is already retired.")
            return

        s.lifecycle_stage = "retired"
        s.retired_at = datetime.now(timezone.utc)
        s.retired_reason = "Manual retirement via Telegram"
        s.updated_at = datetime.now(timezone.utc)
        session.commit()

        log.info("strategy_retired", name=name, by="telegram")
        await update.message.reply_text(f"Strategy '{name}' has been retired.")
    finally:
        session.close()


def main():
    """Run the Telegram bot."""
    if not BOT_TOKEN:
        print("ERROR: BOT_API not set in .env")
        sys.exit(1)

    init_db()
    log.info("telegram_bot_starting")

    app = Application.builder().token(BOT_TOKEN).build()

    # Register command handlers
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("positions", cmd_positions))
    app.add_handler(CommandHandler("portfolio", cmd_portfolio))
    app.add_handler(CommandHandler("strategy", cmd_strategy))
    app.add_handler(CommandHandler("research", cmd_research))
    app.add_handler(CommandHandler("pause", cmd_pause))
    app.add_handler(CommandHandler("resume", cmd_resume))
    app.add_handler(CommandHandler("report", cmd_report))
    app.add_handler(CommandHandler("risk", cmd_risk))
    app.add_handler(CommandHandler("pairs", cmd_pairs))
    app.add_handler(CommandHandler("promote", cmd_promote))
    app.add_handler(CommandHandler("retire", cmd_retire))

    log.info("telegram_bot_started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
