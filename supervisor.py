"""Entry point for the Agent SDK supervisor.

Usage:
    python supervisor.py --mode daily     # Daily improvement cycle (22:00 UTC)
    python supervisor.py --mode research  # Always-on strategy research engine
    python supervisor.py --mode health    # Health check (every 5 min)
    python supervisor.py --mode risk      # Risk spot-check (hourly)
"""
import os
import sys
import argparse
import asyncio
import atexit
import json
import signal
from datetime import datetime, timezone

from dotenv import load_dotenv
load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import yaml

from log_setup import setup_logging, get_logger
from db import init_db, get_session
from db.models import Strategy, Trade, Performance, ResearchQueue

setup_logging()
log = get_logger("supervisor")

# Also log supervisor to a dedicated file for monitoring
import logging as _logging
_sup_fh = _logging.FileHandler(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "logs", "supervisor.log"))
_sup_fh.setFormatter(_logging.Formatter("%(message)s"))
_logging.getLogger().addHandler(_sup_fh)  # Root logger — structlog routes through it

PID_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")


def _pid_file(mode: str) -> str:
    return os.path.join(PID_DIR, f"supervisor-{mode}.pid")


def acquire_pid_lock(mode: str) -> None:
    """Ensure only one supervisor per mode runs at a time."""
    path = _pid_file(mode)
    if os.path.exists(path):
        try:
            old_pid = int(open(path).read().strip())
            os.kill(old_pid, 0)  # Check if alive
            # Verify it's actually a supervisor process, not a recycled PID
            try:
                cmdline = open(f"/proc/{old_pid}/cmdline").read()
                if "supervisor" in cmdline and mode in cmdline:
                    log.error("supervisor_already_running", mode=mode, pid=old_pid)
                    sys.exit(1)
            except (FileNotFoundError, PermissionError):
                pass
            # PID alive but not our supervisor — stale lock
            log.warning("removing_stale_pid_file", path=path, old_pid=old_pid)
        except (ValueError, ProcessLookupError, PermissionError):
            log.warning("removing_stale_pid_file", path=path)

    os.makedirs(PID_DIR, exist_ok=True)
    with open(path, "w") as f:
        f.write(str(os.getpid()))
    atexit.register(release_pid_lock, mode)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # Ensure atexit runs on SIGTERM
    log.info("pid_lock_acquired", mode=mode, pid=os.getpid())


def release_pid_lock(mode: str) -> None:
    path = _pid_file(mode)
    try:
        if os.path.exists(path) and int(open(path).read().strip()) == os.getpid():
            os.remove(path)
            log.info("pid_lock_released", mode=mode)
    except Exception:
        pass


# Import agent prompts
from agents.supervisor import (
    SUPERVISOR_SYSTEM_PROMPT, DAILY_IMPROVEMENT_PROMPT,
    HEALTH_CHECK_PROMPT, RISK_CHECK_PROMPT, RESEARCH_ENGINE_PROMPT,
)

# Import MCP server tools
from mcp_servers.oanda_server import TOOLS as OANDA_TOOLS
from mcp_servers.backtest_server import TOOLS as BACKTEST_TOOLS
from mcp_servers.database_server import TOOLS as DATABASE_TOOLS
from mcp_servers.portfolio_server import TOOLS as PORTFOLIO_TOOLS
from mcp_servers.telegram_server import TOOLS as TELEGRAM_TOOLS
from mcp_servers.gui_server import TOOLS as GUI_TOOLS


async def send_telegram(text: str):
    """Send notification to both Telegram and GUI."""
    from mcp_servers.telegram_server import send_message as tg_send
    from mcp_servers.gui_server import send_message as gui_send
    results = await asyncio.gather(
        tg_send(text=text, parse_mode="HTML"),
        gui_send(text=text, parse_mode="HTML"),
        return_exceptions=True,
    )
    for i, r in enumerate(results):
        if isinstance(r, Exception):
            channel = "telegram" if i == 0 else "gui"
            log.warning(f"{channel}_send_failed", error=str(r))


async def run_daily_cycle():
    """Daily portfolio management — review research, check promotions, report."""
    log.info("daily_cycle_start")
    session = get_session()

    try:
        # 1. Portfolio status
        strategies = session.query(Strategy).all()
        stage_counts = {}
        for s in strategies:
            stage_counts[s.lifecycle_stage] = stage_counts.get(s.lifecycle_stage, 0) + 1

        # 2. Today's trades
        today = datetime.now(timezone.utc).date()
        from sqlalchemy import func
        trades_today = session.query(Trade).filter(
            func.date(Trade.timestamp) == today
        ).all()
        total_pnl = sum(t.pnl or 0 for t in trades_today)
        wins = sum(1 for t in trades_today if (t.pnl or 0) > 0)
        losses = sum(1 for t in trades_today if (t.pnl or 0) < 0)

        # 3. Check promotions using fitness gates
        _check_promotions(session)

        # 4. Research progress summary
        active = [s for s in strategies if s.lifecycle_stage != "retired"]
        active.sort(key=lambda s: s.fitness_score or 0.0, reverse=True)

        research_lines = []
        for s in active[:10]:
            trend = ""
            history = s.get_fitness_history()
            if len(history) >= 2:
                delta = history[-1]["score"] - history[-2]["score"]
                trend = "^" if delta > 0.01 else "v" if delta < -0.01 else "="
            stage_label = getattr(s, "enhancement_stage", None) or "baseline"
            ver_label = getattr(s, "version", None) or "1.0.0"
            research_lines.append(
                f"  {s.name}: {s.fitness_score or 0:.3f} {trend} "
                f"[{stage_label}] v{ver_label}"
            )

        # 5. Account health
        import oandapyV20
        import oandapyV20.endpoints.accounts as accounts
        client = oandapyV20.API(
            access_token=os.getenv("OANDA_ACCESS_TOKEN"),
            environment=os.getenv("OANDA_ENVIRONMENT", "practice")
        )
        account_id = os.getenv("OANDA_ACCOUNT_ID")
        r = accounts.AccountSummary(account_id)
        client.request(r)
        acct = r.response.get("account", {})
        balance = float(acct.get("balance", 0))
        nav = float(acct.get("NAV", 0))
        drawdown = max(0, (balance - nav) / balance * 100) if balance > 0 else 0

        # 6. Send report
        summary = (
            f"<b>Daily Portfolio Report</b>\n"
            f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n\n"
            f"<b>Pipeline:</b>\n"
        )
        for stage, count in sorted(stage_counts.items()):
            summary += f"  {stage}: {count}\n"

        summary += (
            f"\n<b>Today's Trades:</b> {len(trades_today)}\n"
            f"  Wins: {wins} | Losses: {losses} | P&L: {total_pnl:+.2f}\n\n"
            f"<b>Account:</b>\n"
            f"  Balance: {balance:.2f} | NAV: {nav:.2f} | DD: {drawdown:.1f}%\n\n"
            f"<b>Top Strategies (by fitness):</b>\n"
        )
        summary += "\n".join(research_lines) if research_lines else "  None active"

        retired_today = [
            s for s in strategies
            if s.lifecycle_stage == "retired" and s.retired_at
            and s.retired_at.date() == today
        ]
        if retired_today:
            summary += "\n\n<b>Retired Today:</b>\n"
            for s in retired_today:
                summary += f"  {s.name}: {s.retired_reason}\n"

        if drawdown > 10:
            summary += f"\n\nWARNING: Drawdown at {drawdown:.1f}%"

        await send_telegram(summary)
        log.info("daily_cycle_complete", trades=len(trades_today), pnl=total_pnl)

    except Exception as e:
        log.error("daily_cycle_error", error=str(e))
        try:
            await send_telegram(f"Daily cycle ERROR: {e}")
        except Exception:
            pass
    finally:
        session.close()


async def run_health_check():
    """Run a quick health check."""
    log.info("health_check_start")
    issues = []

    try:
        # Check OANDA connectivity
        import oandapyV20
        import oandapyV20.endpoints.accounts as accounts

        client = oandapyV20.API(
            access_token=os.getenv("OANDA_ACCESS_TOKEN"),
            environment=os.getenv("OANDA_ENVIRONMENT", "practice")
        )
        account_id = os.getenv("OANDA_ACCOUNT_ID")
        r = accounts.AccountSummary(account_id)
        client.request(r)
        log.info("health_oanda_ok")
    except Exception as e:
        issues.append(f"OANDA API error: {e}")
        log.error("health_oanda_fail", error=str(e))

    # Check database
    session = None
    try:
        session = get_session()
        session.execute(Strategy.__table__.select().limit(1))
        log.info("health_db_ok")
    except Exception as e:
        issues.append(f"Database error: {e}")
        log.error("health_db_fail", error=str(e))
    finally:
        if session:
            session.close()

    if issues:
        alert = "<b>HEALTH CHECK ALERT</b>\n\n" + "\n".join(f"- {i}" for i in issues)
        await send_telegram(alert)
    else:
        log.info("health_check_ok")


async def run_risk_check():
    """Run an hourly risk spot-check."""
    log.info("risk_check_start")

    try:
        import oandapyV20
        import oandapyV20.endpoints.accounts as accounts
        import oandapyV20.endpoints.positions as positions_ep

        client = oandapyV20.API(
            access_token=os.getenv("OANDA_ACCESS_TOKEN"),
            environment=os.getenv("OANDA_ENVIRONMENT", "practice")
        )
        account_id = os.getenv("OANDA_ACCOUNT_ID")

        # Get account summary
        r = accounts.AccountSummary(account_id)
        client.request(r)
        acct = r.response.get("account", {})
        balance = float(acct.get("balance", 0))
        nav = float(acct.get("NAV", 0))
        # Approximate drawdown from unrealised P&L; true peak-based drawdown tracked in performance table
        drawdown = max(0, (balance - nav) / balance * 100) if balance > 0 else 0

        # Check positions
        r = positions_ep.OpenPositions(account_id)
        client.request(r)
        pos_list = r.response.get("positions", [])

        alerts = []

        # Drawdown check
        if drawdown > 15:
            alerts.append(f"CRITICAL: Drawdown {drawdown:.1f}% exceeds 15% limit!")
            # Create pause flag
            pause_flag = os.path.join(os.path.dirname(__file__), ".trading_paused")
            with open(pause_flag, "w") as f:
                f.write(f"auto_pause_drawdown_{drawdown:.1f}")
            log.critical("auto_pause_drawdown", drawdown=drawdown)
        elif drawdown > 10:
            alerts.append(f"WARNING: Drawdown at {drawdown:.1f}%")

        # Single pair concentration
        if pos_list:
            total_exposure = sum(
                abs(float(p["long"]["units"])) + abs(float(p["short"]["units"]))
                for p in pos_list
            )
            for p in pos_list:
                pair_exposure = abs(float(p["long"]["units"])) + abs(float(p["short"]["units"]))
                if total_exposure > 0 and pair_exposure / total_exposure > 0.5:
                    alerts.append(
                        f"WARNING: {p['instrument']} is {pair_exposure/total_exposure*100:.0f}% of exposure"
                    )

        if alerts:
            text = "<b>RISK CHECK</b>\n\n" + "\n".join(f"- {a}" for a in alerts)
            await send_telegram(text)

        log.info("risk_check_complete", drawdown=drawdown, positions=len(pos_list))

    except Exception as e:
        log.error("risk_check_error", error=str(e))


def _check_promotions(session):
    """Check strategies for promotion using composite fitness gates."""
    thresholds_path = os.path.join(os.path.dirname(__file__), "config", "thresholds.yaml")
    with open(thresholds_path) as f:
        thresholds = yaml.safe_load(f)

    strategies = session.query(Strategy).filter(
        Strategy.lifecycle_stage != "retired"
    ).all()

    for s in strategies:
        fitness = s.fitness_score or 0.0

        # Research -> Backtest (auto -- strategy has been built and baselined)
        if (s.lifecycle_stage == "research"
                and s.enhancement_stage != "baseline"
                and fitness > 0):
            s.lifecycle_stage = "backtest"
            s.promoted_at = datetime.now(timezone.utc)
            s.updated_at = datetime.now(timezone.utc)
            log.info("auto_promoted", strategy=s.name, to="backtest",
                     fitness=round(fitness, 4))

        # Backtest -> Optimise (auto)
        elif (s.lifecycle_stage == "backtest"
                and fitness > 0.4
                and (s.backtest_pf or 0) > 1.0
                and (s.backtest_sharpe or 0) > 0.3):
            s.lifecycle_stage = "optimise"
            s.promoted_at = datetime.now(timezone.utc)
            s.updated_at = datetime.now(timezone.utc)
            log.info("auto_promoted", strategy=s.name, to="optimise",
                     fitness=round(fitness, 4))

        # Optimise -> Demo Testing (requires approval request)
        elif (s.lifecycle_stage == "optimise"
                and fitness > 0.6
                and (s.backtest_wfe or 0) > 0.5
                and (s.mc_risk_of_ruin or 1.0) < 0.15
                and (s.mc_prob_profit or 0) > 0.60):
            # Create approval request instead of auto-promoting
            from db.models import ApprovalRequest
            existing = session.query(ApprovalRequest).filter_by(
                strategy_id=s.id, status="pending", action_type="promote"
            ).first()
            if not existing:
                session.add(ApprovalRequest(
                    action_type="promote",
                    strategy_id=s.id,
                    from_stage="optimise",
                    to_stage="demo_testing",
                    context_json={
                        "fitness": fitness,
                        "wfe": s.backtest_wfe,
                        "mc_ruin": s.mc_risk_of_ruin,
                        "mc_prob": s.mc_prob_profit,
                    },
                ))
                log.info("promotion_requested", strategy=s.name,
                         to="demo_testing", fitness=round(fitness, 4))

    session.commit()


async def _load_pair_data(pairs: list[str]) -> dict:
    """Load candle data from DB for given pairs."""
    import pandas as pd
    session = get_session()
    result = {}
    try:
        for pair in pairs:
            from db.models import Candle
            candles = (session.query(Candle)
                       .filter(Candle.pair == pair, Candle.granularity == "M15",
                               Candle.complete == True)
                       .order_by(Candle.timestamp)
                       .all())
            if not candles:
                continue
            data = [{
                "timestamp": c.timestamp,
                "bid_open": c.bid_open, "bid_high": c.bid_high,
                "bid_low": c.bid_low, "bid_close": c.bid_close,
                "ask_open": c.ask_open, "ask_high": c.ask_high,
                "ask_low": c.ask_low, "ask_close": c.ask_close,
                "volume": c.volume,
            } for c in candles]
            df = pd.DataFrame(data)
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df["open"] = (df["bid_open"] + df["ask_open"]) / 2
            df["high"] = (df["bid_high"] + df["ask_high"]) / 2
            df["low"] = (df["bid_low"] + df["ask_low"]) / 2
            df["close"] = (df["bid_close"] + df["ask_close"]) / 2
            result[pair] = df
            log.debug("pair_data_loaded", pair=pair, candles=len(df))
    finally:
        session.close()
    log.info("all_pair_data_loaded", pairs=len(result))
    return result


class _SystemdNotifier:
    """Thin wrapper around sdnotify, falls back to no-op."""

    def __init__(self):
        try:
            import sdnotify
            self._n = sdnotify.SystemdNotifier()
        except ImportError:
            log.warning("sdnotify_not_installed", msg="systemd watchdog disabled")
            self._n = None

    def notify(self, state: str) -> None:
        if self._n:
            self._n.notify(state)


_PARQUET_CACHE_DIR = os.path.join(os.path.dirname(__file__), ".cache", "pair_data")


def _save_pairs_to_parquet(pairs_data: dict) -> str:
    """Save pair DataFrames as parquet files for fast worker access."""
    os.makedirs(_PARQUET_CACHE_DIR, exist_ok=True)
    for pair, df in pairs_data.items():
        df.to_parquet(os.path.join(_PARQUET_CACHE_DIR, f"{pair}.parquet"))
    return _PARQUET_CACHE_DIR


def _load_pairs_from_parquet(pair_names: list[str]) -> dict:
    """Load only the pairs this strategy needs from parquet (fast)."""
    import pandas as pd
    result = {}
    for pair in pair_names:
        path = os.path.join(_PARQUET_CACHE_DIR, f"{pair}.parquet")
        if os.path.exists(path):
            result[pair] = pd.read_parquet(path)
    return result


def _init_worker():
    """Initializer for pool workers — dispose inherited connection pool and reduce logging."""
    from db import ENGINE
    ENGINE.dispose()
    # Suppress verbose backtest signal logging in workers to prevent stdout buffer deadlock
    import logging as _wlog
    _wlog.getLogger().setLevel(_wlog.WARNING)


def _run_stage_in_process(strategy_id: int, cycle: int, available_pairs: list[str]) -> dict:
    """Worker: run one enhancement stage. Reads data from parquet (no serialization overhead)."""
    # Signal to analysis modules: we're already in a worker — don't spawn sub-pools
    os.environ["_RESEARCH_WORKER"] = "1"

    from analysis.enhancement_pipeline import EnhancementPipeline
    from db import get_session
    from db.models import Strategy

    session = get_session()
    try:
        strat = session.get(Strategy, strategy_id)
        if not strat or strat.lifecycle_stage == "retired":
            return {"name": strat.name if strat else "?", "skipped": True}

        pipeline = EnhancementPipeline(session)

        should_retire, reason = pipeline.check_retirement(strat)
        if should_retire:
            pipeline.retire_strategy(strat, reason)
            return {"name": strat.name, "retired": True, "reason": reason}

        # Load only needed pairs from parquet — fast, no serialization
        strat_pairs = strat.get_pairs() or available_pairs[:4]
        pairs_to_load = [p for p in strat_pairs if p in available_pairs]
        if not pairs_to_load:
            pairs_to_load = available_pairs[:2]
        strat_data = _load_pairs_from_parquet(pairs_to_load)
        if not strat_data:
            return {"name": strat.name, "error": "no pair data available"}

        import asyncio
        fitness = asyncio.run(pipeline.run_stage(strat, cycle, strat_data))
        pipeline.update_strategy_insights(strat, fitness)

        return {
            "name": strat.name,
            "fitness": round(fitness, 4),
            "stage": strat.enhancement_stage,
            "sharpe": round(strat.backtest_sharpe or 0, 3),
        }
    except Exception as e:
        session.rollback()
        return {"name": strategy_id, "error": str(e)[:200]}
    finally:
        session.close()


def _worker_wrapper(args):
    """Wrapper for multiprocessing.Pool — catches all exceptions in the subprocess."""
    sid, cy, pairs = args
    try:
        return _run_stage_in_process(sid, cy, pairs)
    except Exception as e:
        return {"name": str(sid), "error": str(e)[:200]}


def _process_worker(conn, args):
    """Worker target for multiprocessing.Process — sends result via Pipe.

    Redirects stdout/stderr to devnull at both Python and OS fd levels
    to prevent buffer deadlock. Workers inherit the parent's stdout
    socket — if any worker generates excessive output (e.g. ensemble
    spam), it fills the socket buffer and blocks ALL workers in the batch.
    """
    import sys
    _devnull_fd = os.open(os.devnull, os.O_WRONLY)
    os.dup2(_devnull_fd, 1)  # redirect fd 1 (stdout)
    os.dup2(_devnull_fd, 2)  # redirect fd 2 (stderr)
    os.close(_devnull_fd)
    sys.stdout = open(os.devnull, "w")
    sys.stderr = open(os.devnull, "w")
    _init_worker()
    try:
        result = _worker_wrapper(args)
        conn.send(result)
    except Exception as e:
        conn.send({"error": str(e)[:200]})
    finally:
        conn.close()


async def run_research_engine():
    """Parallel research engine — uses ProcessPoolExecutor for true multi-core.

    Each cycle: load data once, fan out strategy work to worker processes.
    Workers: min(strategies_to_process, cpu_count-2).
    """
    import multiprocessing

    log.info("research_engine_start")

    try:
        from analysis.cache import invalidate_stale
    except ImportError:
        invalidate_stale = None

    # Limit to half the cores — each worker may spawn sub-processes (Monte Carlo, etc.)
    max_workers = max(1, (os.cpu_count() or 4) // 2)
    cycle = 0
    n = _SystemdNotifier()
    n.notify("READY=1")

    while True:
        cycle += 1
        try:
            n.notify("WATCHDOG=1")
            n.notify(f"STATUS=Research cycle {cycle}")
            log.info("research_cycle_start", cycle=cycle)

            session = get_session()
            try:
                # Step A: Build new strategies if fewer than 5 active
                active_count = (
                    session.query(Strategy)
                    .filter(Strategy.lifecycle_stage != "retired")
                    .count()
                )
                if active_count < 5:
                    try:
                        from agents.research_agent import build_next_strategy
                        new_strat = build_next_strategy()
                        if new_strat:
                            log.info("research_new_strategy", name=new_strat, cycle=cycle)
                            await send_telegram(f"<b>New Strategy Built</b>\nName: {new_strat}")
                    except Exception as e:
                        log.error("research_build_error", error=str(e))

                # Step B: Load data for ALL pairs the strategies need
                all_strategy_pairs = set()
                strategies = (
                    session.query(Strategy)
                    .filter(Strategy.lifecycle_stage != "retired")
                    .order_by(Strategy.fitness_score.asc().nullsfirst())
                    .all()
                )
                for strat in strategies:
                    all_strategy_pairs.update(strat.get_pairs() or [])
                all_strategy_pairs.update(["EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF",
                                           "AUD_USD", "USD_CAD", "NZD_USD"])

                log.info("loading_pair_data", pairs=len(all_strategy_pairs), cycle=cycle)
                pairs_data = await _load_pair_data(list(all_strategy_pairs))
                if not pairs_data:
                    log.warning("research_no_data")
                    await asyncio.sleep(300)
                    continue

                # Cache to parquet so workers read directly (no serialization)
                _save_pairs_to_parquet(pairs_data)
                available_pairs = list(pairs_data.keys())

                # Step C: Invalidate stale cache (separate session to avoid
                # corrupting the main session on lock contention)
                if invalidate_stale is not None:
                    from datetime import timedelta
                    cache_session = get_session()
                    try:
                        invalidate_stale(cache_session, datetime.now(timezone.utc) - timedelta(hours=6))
                    except Exception as e:
                        cache_session.rollback()
                        log.warning("cache_invalidation_failed", error=str(e)[:100])
                    finally:
                        cache_session.close()

                if not strategies:
                    log.info("research_no_active_strategies", cycle=cycle)
                    await asyncio.sleep(300)
                    continue

                # Step D: Fan out to process pool — true multi-core parallelism
                strat_ids = [(s.id, s.name) for s in strategies]
                workers = min(max_workers, len(strat_ids))
                log.info("research_batch_start", cycle=cycle,
                         strategies=len(strat_ids), workers=workers)

            finally:
                session.close()  # Close session before forking workers

            # Run strategies in subprocesses — raw Process for full lifecycle control
            completed = 0
            failed = 0
            results = []

            work_queue = list(zip(strat_ids, [(sid, cycle, available_pairs) for sid, _ in strat_ids]))
            log.info("pool_starting", cycle=cycle, items=len(work_queue), workers=workers)
            pool_start = datetime.now(timezone.utc)
            cycle_timeout = 28800  # 8 hours — param_optimize with 33 pairs takes ~2h per batch, need 3 batches

            # Process in batches of `workers` to limit concurrency
            while work_queue:
                elapsed = (datetime.now(timezone.utc) - pool_start).total_seconds()
                if elapsed > cycle_timeout:
                    for (_, sname), _ in work_queue:
                        results.append((sname, {"error": f"cycle timeout ({cycle_timeout}s)"}))
                        log.error("research_worker_timeout", strategy=sname)
                    break

                batch = work_queue[:workers]
                work_queue = work_queue[workers:]

                # Start batch of processes with result pipes
                procs = []
                for (sid, sname), item in batch:
                    parent_conn, child_conn = multiprocessing.Pipe(duplex=False)
                    p = multiprocessing.Process(
                        target=_process_worker, args=(child_conn, item),
                        daemon=True,
                    )
                    p.start()
                    child_conn.close()  # Parent only reads
                    procs.append((sname, p, parent_conn))

                # Wait for batch with timeout
                batch_deadline = min(10800, cycle_timeout - elapsed)  # match cycle timeout — all strategies run in one batch now
                batch_start = datetime.now(timezone.utc)
                while any(p.is_alive() for _, p, _ in procs):
                    batch_elapsed = (datetime.now(timezone.utc) - batch_start).total_seconds()
                    if batch_elapsed > batch_deadline:
                        for sname, p, conn in procs:
                            if p.is_alive():
                                p.kill()
                                log.warning("worker_killed", strategy=sname)
                        break
                    await asyncio.sleep(3)
                    n.notify("WATCHDOG=1")

                # Collect results
                for sname, p, conn in procs:
                    try:
                        if conn.poll(timeout=1):
                            result = conn.recv()
                            results.append((sname, result))
                        else:
                            results.append((sname, {"error": "no result (killed/crashed)"}))
                    except Exception as e:
                        results.append((sname, {"error": str(e)[:200]}))
                    finally:
                        conn.close()
                        if p.is_alive():
                            p.kill()
                        p.join(timeout=2)  # Reap zombie

            for sname, result in results:
                if isinstance(result, Exception):
                    failed += 1
                    log.error("research_worker_error", strategy=sname, error=str(result))
                elif result.get("error"):
                    failed += 1
                    log.error("research_strategy_error",
                              strategy=sname, error=result["error"])
                elif result.get("retired"):
                    log.info("research_strategy_retired",
                             strategy=sname, reason=result.get("reason", "unknown"))
                    await send_telegram(
                        f"<b>Strategy Retired</b>\n"
                        f"Name: {sname}\nReason: {result.get('reason', 'unknown')}"
                    )
                elif result.get("skipped"):
                    pass
                else:
                    completed += 1
                    log.info("research_strategy_done",
                             strategy=sname,
                             fitness=result.get("fitness", 0),
                             stage=result.get("stage", "unknown"),
                             sharpe=result.get("sharpe", 0))

            log.info("research_cycle_complete", cycle=cycle,
                     completed=completed, failed=failed, total=len(strat_ids))
            n.notify(f"STATUS=Cycle {cycle}: {completed} done, {failed} failed")

            # Check promotions
            log.info("checking_promotions", cycle=cycle)
            session = get_session()
            try:
                _check_promotions(session)
            finally:
                session.rollback()
                session.close()
            log.info("promotions_checked", cycle=cycle)

            # Resource-aware sleep between cycles
            load = os.getloadavg()[0]
            sleep_time = 60 if load < 4 else 180 if load < 8 else 300
            log.info("cycle_sleep", cycle=cycle, sleep_time=sleep_time, load=round(load, 2))
            remaining = sleep_time
            while remaining > 0:
                await asyncio.sleep(min(30, remaining))
                remaining -= 30
                n.notify("WATCHDOG=1")
            log.info("cycle_sleep_done", cycle=cycle)

        except Exception as e:
            log.error("research_engine_error", error=str(e), cycle=cycle)
            await asyncio.sleep(60)


async def main(mode: str):
    """Main entry point."""
    acquire_pid_lock(mode)
    init_db()

    if mode == "daily":
        await run_daily_cycle()
    elif mode == "health":
        await run_health_check()
    elif mode == "risk":
        await run_risk_check()
    elif mode == "research":
        await run_research_engine()
    else:
        log.error("unknown_mode", mode=mode)
        sys.exit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Trading System Supervisor")
    parser.add_argument("--mode", required=True, choices=["daily", "research", "health", "risk"])
    args = parser.parse_args()

    asyncio.run(main(args.mode))
