"""Main asyncio trading bot loop.

Entry point for the trading engine. Polls OANDA every 15 minutes,
evaluates all active strategies, checks risk, and executes valid signals.
"""
from __future__ import annotations

import asyncio
import os
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import structlog
from dotenv import load_dotenv

# Ensure project root is on sys.path
_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from config import SETTINGS
from db import init_db, get_session
from db.models import Strategy as StrategyModel
from log_setup import setup_logging, get_logger
from strategies.base import BaseStrategy
from engine.data_collector import OandaDataCollector
from engine.signal_generator import SignalGenerator
from engine.risk_checker import RiskChecker
from engine.order_manager import OrderManager
from engine.portfolio_executor import PortfolioExecutor

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
POLL_INTERVAL = SETTINGS.get("oanda", {}).get("poll_interval_seconds", 900)
GRANULARITY = SETTINGS.get("oanda", {}).get("granularity", "M15")
LOOKBACK_CANDLES = 200  # enough for most indicator calculations

log: structlog.stdlib.BoundLogger = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Strategy loading
# ---------------------------------------------------------------------------

def _load_active_strategies() -> list[BaseStrategy]:
    """Load strategies in 'demo_testing' or 'live_ready' from the database.

    Each DB row has a name, parameters JSON, and pairs JSON. We attempt
    to import the strategy class from strategies/<name>.py and instantiate
    it with the stored parameters and pairs.
    """
    session = get_session()
    strategies: list[BaseStrategy] = []
    try:
        rows = (
            session.query(StrategyModel)
            .filter(StrategyModel.lifecycle_stage.in_(["demo_testing", "live_ready"]))
            .filter(StrategyModel.retired_at.is_(None))
            .all()
        )
        for row in rows:
            try:
                strategy = _instantiate_strategy(row)
                if strategy is not None:
                    strategies.append(strategy)
            except Exception:
                log.exception("strategy_load_failed", name=row.name)
    finally:
        session.close()

    log.info("strategies_loaded", count=len(strategies),
             names=[s.name for s in strategies])
    return strategies


def _instantiate_strategy(row: StrategyModel) -> BaseStrategy | None:
    """Dynamically import and instantiate a strategy from its DB record."""
    import importlib

    name = row.name
    params = row.get_parameters()
    pairs = row.get_pairs()

    # Try importing strategies.<name>
    # Convention: module strategies/<name>.py contains a class whose .name == name
    try:
        mod = importlib.import_module(f"strategies.{name}")
    except ModuleNotFoundError:
        log.warning("strategy_module_not_found", name=name)
        return None

    # Find the BaseStrategy subclass in the module
    for attr_name in dir(mod):
        obj = getattr(mod, attr_name)
        if (
            isinstance(obj, type)
            and issubclass(obj, BaseStrategy)
            and obj is not BaseStrategy
        ):
            instance = obj(parameters=params, pairs=pairs)
            # Load per-pair optimised parameters from DB
            instance.pair_params = row.get_all_pair_parameters()
            log.info("strategy_instantiated", name=instance.name,
                     version=instance.version, pairs=pairs,
                     pair_params_count=len(instance.pair_params))
            return instance

    log.warning("no_strategy_class_in_module", module=f"strategies.{name}")
    return None


# ---------------------------------------------------------------------------
# Candle alignment
# ---------------------------------------------------------------------------

def _seconds_until_next_bar(interval_seconds: int) -> float:
    """Calculate seconds until the next bar boundary + small buffer."""
    now = datetime.now(timezone.utc)
    epoch = now.timestamp()
    remainder = epoch % interval_seconds
    if remainder == 0:
        return 5.0  # just past the boundary, wait a tiny bit for candle to close
    wait = interval_seconds - remainder + 5.0  # 5s buffer for OANDA to finalise
    return wait


# ---------------------------------------------------------------------------
# Core loop
# ---------------------------------------------------------------------------

async def _trading_cycle(
    loop: asyncio.AbstractEventLoop,
    collector: OandaDataCollector,
    signal_gen: SignalGenerator,
    executor: PortfolioExecutor,
    strategies: list[BaseStrategy],
    pairs_universe: list[str],
) -> None:
    """Execute one complete trading cycle.

    All blocking OANDA/DB calls are dispatched to a thread pool via
    ``loop.run_in_executor`` so the asyncio event loop is never blocked.
    """
    cycle_start = datetime.now(timezone.utc)
    log.info("cycle_start", timestamp=cycle_start.isoformat())

    # 1. Get account state (blocking I/O -> thread pool)
    try:
        account_summary = await loop.run_in_executor(
            None, collector.get_account_summary)
        open_trades = await loop.run_in_executor(
            None, collector.get_open_trades)
        open_positions = await loop.run_in_executor(
            None, collector.get_open_positions)
    except Exception:
        log.exception("account_data_fetch_failed")
        return

    log.info("account_state",
             balance=account_summary.get("balance"),
             nav=account_summary.get("NAV"),
             open_trades=len(open_trades),
             unrealized_pl=account_summary.get("unrealizedPL"))

    # 2. Sync closed trades
    oanda_open_ids = {t.get("id", "") for t in open_trades}
    await loop.run_in_executor(
        None, executor.sync_closed_trades, oanda_open_ids)

    # 3. Determine which pairs we need data for
    needed_pairs: set[str] = set()
    for strategy in strategies:
        needed_pairs.update(strategy.pairs)
    # Also include universe pairs for monitoring
    needed_pairs.update(pairs_universe)

    # 4. Fetch latest candles for each pair
    candle_data: dict[str, Any] = {}
    for pair in needed_pairs:
        try:
            df = await loop.run_in_executor(
                None,
                lambda p=pair: collector.fetch_candles(
                    pair=p,
                    granularity=GRANULARITY,
                    count=LOOKBACK_CANDLES,
                ),
            )
            if not df.empty:
                candle_data[pair] = df
                # Store to DB
                await loop.run_in_executor(
                    None,
                    lambda d=df, p=pair: collector.store_candles(
                        d.tail(10), p, GRANULARITY),
                )
        except Exception:
            log.exception("candle_fetch_failed", pair=pair)

    log.info("candles_fetched", pairs=len(candle_data))

    if not candle_data:
        log.warning("no_candle_data_available")
        return

    # 5. Evaluate all strategies
    signals = await loop.run_in_executor(
        None, signal_gen.evaluate_all_strategies, candle_data, strategies)

    if not signals:
        log.info("no_actionable_signals")
        return

    # 6. Execute valid signals (places orders -> blocking I/O)
    results = await loop.run_in_executor(
        None, executor.execute_signals,
        signals, account_summary, open_trades, open_positions,
    )

    # 7. Log results summary
    executed = sum(1 for r in results if r.get("status") == "executed")
    rejected = sum(1 for r in results if r.get("status") == "rejected")
    skipped = sum(1 for r in results if r.get("status") == "skipped")
    errors = sum(1 for r in results if r.get("status") == "error")

    log.info("cycle_complete",
             duration_s=(datetime.now(timezone.utc) - cycle_start).total_seconds(),
             signals=len(signals),
             executed=executed,
             rejected=rejected,
             skipped=skipped,
             errors=errors)


async def _main_loop(
    collector: OandaDataCollector,
    signal_gen: SignalGenerator,
    executor: PortfolioExecutor,
    pairs_universe: list[str],
    sd_notifier: Any,
    shutdown_event: asyncio.Event,
) -> None:
    """Main polling loop aligned to 15-minute boundaries."""
    loop = asyncio.get_running_loop()
    consecutive_errors = 0
    max_backoff = 300  # 5 minutes max backoff

    while not shutdown_event.is_set():
        # Notify systemd watchdog
        if sd_notifier:
            sd_notifier.notify("WATCHDOG=1")

        # Load strategies fresh each cycle (picks up promotions/retirements)
        # DB query -> run in executor to avoid blocking the loop
        strategies = await loop.run_in_executor(None, _load_active_strategies)

        if not strategies:
            log.warning("no_active_strategies", sleep=POLL_INTERVAL)
            # Sleep in 60s chunks to keep watchdog alive
            remaining = POLL_INTERVAL
            while remaining > 0 and not shutdown_event.is_set():
                chunk = min(60, remaining)
                try:
                    await asyncio.wait_for(shutdown_event.wait(), timeout=chunk)
                except asyncio.TimeoutError:
                    pass
                remaining -= chunk
                if sd_notifier:
                    sd_notifier.notify("WATCHDOG=1")
            continue

        try:
            await _trading_cycle(
                loop, collector, signal_gen, executor, strategies, pairs_universe,
            )
            consecutive_errors = 0
        except Exception:
            consecutive_errors += 1
            backoff = min(2 ** consecutive_errors, max_backoff)
            log.exception("cycle_error", consecutive_errors=consecutive_errors,
                          backoff=backoff)
            try:
                await asyncio.wait_for(
                    shutdown_event.wait(), timeout=backoff
                )
            except asyncio.TimeoutError:
                pass
            continue

        # Wait until next bar boundary, sending watchdog heartbeats
        wait_seconds = _seconds_until_next_bar(POLL_INTERVAL)
        log.info("waiting_for_next_cycle", wait_seconds=round(wait_seconds, 1))

        remaining = wait_seconds
        while remaining > 0 and not shutdown_event.is_set():
            chunk = min(60, remaining)
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=chunk)
            except asyncio.TimeoutError:
                pass
            remaining -= chunk
            if sd_notifier:
                sd_notifier.notify("WATCHDOG=1")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    """Initialize all components and start the async event loop."""
    # Load environment
    env_path = os.path.join(_PROJECT_ROOT, ".env")
    load_dotenv(env_path)

    # Logging
    log_level = SETTINGS.get("logging", {}).get("level", "INFO")
    setup_logging(level=log_level)

    global log
    log = get_logger("trading_bot")
    log.info("bot_starting", pid=os.getpid(), project_root=_PROJECT_ROOT)

    # Database
    init_db()

    # OANDA credentials
    access_token = os.environ.get("OANDA_ACCESS_TOKEN", "")
    environment = os.environ.get("OANDA_ENVIRONMENT", "demo")

    account_id = os.environ.get("OANDA_ACCOUNT_ID", "")

    if not access_token or not account_id:
        log.error("missing_credentials",
                  has_token=bool(access_token),
                  has_account=bool(account_id))
        sys.exit(1)

    # Pairs universe from config
    pairs_universe = SETTINGS.get("pairs", {}).get("universe", [])

    # Initialize components
    collector = OandaDataCollector(
        access_token=access_token,
        account_id=account_id,
        environment=environment,
    )
    signal_gen = SignalGenerator()
    risk_checker = RiskChecker()
    order_manager = OrderManager(
        client=collector.client,
        account_id=account_id,
    )
    executor = PortfolioExecutor(
        order_manager=order_manager,
        risk_checker=risk_checker,
    )

    # Load existing open trades from DB
    executor.load_active_trades()

    # systemd notification
    sd_notifier = None
    try:
        import sdnotify
        sd_notifier = sdnotify.SystemdNotifier()
        sd_notifier.notify("READY=1")
        log.info("systemd_notified_ready")
    except (ImportError, Exception):
        log.info("sdnotify_not_available")

    # Run main loop via a wrapper that creates shutdown_event inside the loop
    async def _run() -> None:
        shutdown_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        def _handle_shutdown(signum: int, frame: Any) -> None:
            sig_name = signal.Signals(signum).name
            log.info("shutdown_signal_received", signal=sig_name)
            loop.call_soon_threadsafe(shutdown_event.set)
            if sd_notifier:
                sd_notifier.notify("STOPPING=1")

        signal.signal(signal.SIGTERM, _handle_shutdown)
        signal.signal(signal.SIGINT, _handle_shutdown)

        log.info("bot_started",
                 environment=environment,
                 account_id=account_id,
                 pairs=pairs_universe,
                 poll_interval=POLL_INTERVAL,
                 granularity=GRANULARITY)

        await _main_loop(
            collector=collector,
            signal_gen=signal_gen,
            executor=executor,
            pairs_universe=pairs_universe,
            sd_notifier=sd_notifier,
            shutdown_event=shutdown_event,
        )

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        log.info("keyboard_interrupt")
    finally:
        log.info("bot_stopped")
        if sd_notifier:
            sd_notifier.notify("STOPPING=1")


if __name__ == "__main__":
    main()
