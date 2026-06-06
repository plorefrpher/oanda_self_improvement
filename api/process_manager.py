"""Unified process manager — runs all trading system components as managed subprocesses.

Instead of 7 separate systemd services, this runs each component as a subprocess
that can be individually started/stopped from the GUI. The API server (this process)
is the parent that manages all children.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timezone
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from log_setup import get_logger

log = get_logger("process_manager")

# Python executable — use the same one running this process
PYTHON = sys.executable

# Map supervisor-based services to their PID files
_SUPERVISOR_PID_FILES: dict[str, str] = {
    "research-engine": os.path.join(PROJECT_ROOT, "logs", "supervisor-research.pid"),
    "health-check": os.path.join(PROJECT_ROOT, "logs", "supervisor-health.pid"),
    "risk-check": os.path.join(PROJECT_ROOT, "logs", "supervisor-risk.pid"),
    "daily-cycle": os.path.join(PROJECT_ROOT, "logs", "supervisor-daily.pid"),
}


def _read_pid_file(path: str) -> int | None:
    """Read a PID from a file, returning None if missing or invalid."""
    try:
        return int(open(path).read().strip())
    except (FileNotFoundError, ValueError):
        return None


def _is_process_alive(pid: int) -> bool:
    """Check if a process is alive via kill(0)."""
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


class ManagedProcess:
    """A subprocess managed by the process manager."""

    def __init__(self, name: str, display: str, command: list[str],
                 restart: bool = True, scheduled: bool = False, schedule_desc: str = ""):
        self.name = name
        self.display = display
        self.command = command
        self.restart = restart  # Auto-restart on crash
        self.scheduled = scheduled  # Periodic/timer task
        self.schedule_desc = schedule_desc  # e.g. "every 5 min"
        self.process: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task | None = None
        self.started_at: datetime | None = None
        self.last_run_at: datetime | None = None
        self.stopped_intentionally = False
        self.scheduler_active = False  # Is the scheduler loop running
        self._external_pid: int | None = None  # PID of externally-started process

    @property
    def is_running(self) -> bool:
        if self.process is not None and self.process.returncode is None:
            return True
        # Check for externally-started process via PID file
        if self._external_pid is not None and _is_process_alive(self._external_pid):
            return True
        return False

    @property
    def status(self) -> str:
        if self.is_running:
            return "running"
        if self.scheduled and self.scheduler_active and not self.stopped_intentionally:
            return "scheduled"
        if self.stopped_intentionally:
            return "stopped"
        if self.process and self.process.returncode is not None:
            return "exited"
        return "stopped"

    @property
    def uptime_seconds(self) -> float | None:
        if self.started_at and self.is_running:
            return (datetime.now(timezone.utc) - self.started_at).total_seconds()
        return None

    def to_dict(self) -> dict[str, Any]:
        uptime = self.uptime_seconds
        sub_state = self.status
        # Scheduled tasks that aren't stopped show as "active" (scheduler is running)
        if self.scheduled and self.scheduler_active and not self.stopped_intentionally:
            active_state = "active"
        else:
            active_state = "active" if self.is_running else "inactive"

        result: dict[str, Any] = {
            "name": self.name,
            "display_name": self.display,
            "active_state": active_state,
            "sub_state": sub_state,
            "uptime": f"{int(uptime)}s" if uptime else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "pid": self.process.pid if (self.process and self.process.returncode is None) else (self._external_pid if self.is_running else None),
        }
        if self.scheduled:
            result["schedule"] = self.schedule_desc
            result["last_run_at"] = self.last_run_at.isoformat() if self.last_run_at else None
        return result


# ── Service definitions ─────────────────────────────────────────────────────

SERVICES: dict[str, ManagedProcess] = {
    "trading-engine": ManagedProcess(
        name="trading-engine",
        display="Trading Engine",
        command=[PYTHON, "-u", os.path.join(PROJECT_ROOT, "engine", "bot.py")],
        restart=True,
    ),
    "research-engine": ManagedProcess(
        name="research-engine",
        display="Research Engine",
        command=[PYTHON, "-u", os.path.join(PROJECT_ROOT, "supervisor.py"), "--mode", "research"],
        restart=True,
    ),
    "telegram-bot": ManagedProcess(
        name="telegram-bot",
        display="Telegram Bot",
        command=[PYTHON, "-u", os.path.join(PROJECT_ROOT, "telegram_bot", "bot.py")],
        restart=True,
    ),
    "health-check": ManagedProcess(
        name="health-check",
        display="Health Monitor",
        command=[PYTHON, "-u", os.path.join(PROJECT_ROOT, "supervisor.py"), "--mode", "health"],
        restart=False, scheduled=True, schedule_desc="every 5 min",
    ),
    "risk-check": ManagedProcess(
        name="risk-check",
        display="Risk Monitor",
        command=[PYTHON, "-u", os.path.join(PROJECT_ROOT, "supervisor.py"), "--mode", "risk"],
        restart=False, scheduled=True, schedule_desc="every 1 hour",
    ),
    "daily-cycle": ManagedProcess(
        name="daily-cycle",
        display="Daily Supervisor",
        command=[PYTHON, "-u", os.path.join(PROJECT_ROOT, "supervisor.py"), "--mode", "daily"],
        restart=False, scheduled=True, schedule_desc="daily at 22:00 UTC",
    ),
}


# ── Scheduler for periodic tasks ─────────────────────────────────────────────

_scheduler_tasks: dict[str, asyncio.Task] = {}


async def _run_periodic(name: str, interval_seconds: int):
    """Run a managed process on a schedule (for health/risk checks)."""
    svc = SERVICES[name]
    svc.scheduler_active = True
    while True:
        await asyncio.sleep(interval_seconds)
        if svc.stopped_intentionally:
            continue
        try:
            svc.last_run_at = datetime.now(timezone.utc)
            await start_service(name)
            if svc.process:
                await svc.process.wait()
                svc.process = None
        except Exception as e:
            log.warning(f"scheduled_{name}_failed", error=str(e))


async def _run_daily_at_utc(name: str, hour: int, minute: int = 0):
    """Run a managed process once daily at a specific UTC time."""
    svc = SERVICES[name]
    svc.scheduler_active = True
    while True:
        now = datetime.now(timezone.utc)
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            from datetime import timedelta
            target += timedelta(days=1)
        wait_secs = (target - now).total_seconds()
        await asyncio.sleep(wait_secs)
        if svc.stopped_intentionally:
            continue
        try:
            svc.last_run_at = datetime.now(timezone.utc)
            await start_service(name)
            if svc.process:
                await svc.process.wait()
                svc.process = None
        except Exception as e:
            log.warning(f"daily_{name}_failed", error=str(e))


# ── Core operations ──────────────────────────────────────────────────────────


async def start_service(name: str) -> dict[str, Any]:
    """Start a managed service subprocess."""
    if name not in SERVICES:
        return {"error": f"Unknown service '{name}'"}

    svc = SERVICES[name]

    if svc.is_running:
        return {"status": "already_running", "service": name}

    # Detect orphaned supervisor processes that survived an API restart
    pid_file = _SUPERVISOR_PID_FILES.get(name)
    if pid_file:
        orphan_pid = _read_pid_file(pid_file)
        if orphan_pid and _is_process_alive(orphan_pid):
            # Adopt the external process so status reporting works
            svc._external_pid = orphan_pid
            svc.started_at = svc.started_at or datetime.now(timezone.utc)
            svc.stopped_intentionally = False
            log.info("service_adopted_external", service=name, pid=orphan_pid)
            return {"status": "already_running", "service": name, "pid": orphan_pid}

    svc.stopped_intentionally = False

    try:
        svc.process = await asyncio.create_subprocess_exec(
            *svc.command,
            cwd=PROJECT_ROOT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        svc._external_pid = None  # Clear any external adoption
        svc.started_at = datetime.now(timezone.utc)
        log.info("service_started", service=name, pid=svc.process.pid)

        # For always-on services, monitor and auto-restart
        if svc.restart:
            svc.task = asyncio.create_task(_monitor_service(name))

        return {"status": "started", "service": name, "pid": svc.process.pid}
    except Exception as e:
        log.error("service_start_failed", service=name, error=str(e))
        return {"error": str(e)}


async def stop_service(name: str) -> dict[str, Any]:
    """Stop a managed service subprocess."""
    if name not in SERVICES:
        return {"error": f"Unknown service '{name}'"}

    svc = SERVICES[name]
    svc.stopped_intentionally = True

    # Handle externally-adopted process
    if svc._external_pid is not None and _is_process_alive(svc._external_pid):
        import signal
        try:
            os.kill(svc._external_pid, signal.SIGTERM)
            log.info("service_stopped_external", service=name, pid=svc._external_pid)
        except ProcessLookupError:
            pass
        svc._external_pid = None
        svc.started_at = None
        return {"status": "stopped", "service": name}

    if not svc.is_running:
        return {"status": "already_stopped", "service": name}

    try:
        svc.process.terminate()
        try:
            await asyncio.wait_for(svc.process.wait(), timeout=10)
        except asyncio.TimeoutError:
            svc.process.kill()
            await svc.process.wait()

        log.info("service_stopped", service=name)

        if svc.task and not svc.task.done():
            svc.task.cancel()
            svc.task = None

        svc.process = None
        svc.started_at = None
        return {"status": "stopped", "service": name}
    except Exception as e:
        log.error("service_stop_failed", service=name, error=str(e))
        return {"error": str(e)}


async def restart_service(name: str) -> dict[str, Any]:
    """Restart a managed service."""
    await stop_service(name)
    await asyncio.sleep(1)
    return await start_service(name)


async def _monitor_service(name: str):
    """Monitor an always-on service and restart it if it crashes."""
    svc = SERVICES[name]
    while True:
        if svc.process is None:
            return
        await svc.process.wait()
        if svc.stopped_intentionally:
            return
        log.warning("service_crashed_restarting", service=name,
                    returncode=svc.process.returncode)
        await asyncio.sleep(5)
        if svc.stopped_intentionally:
            return
        svc.process = None
        await start_service(name)
        return  # New start_service creates its own monitor task


def get_all_status() -> list[dict[str, Any]]:
    """Get status of all managed services, detecting externally-started processes."""
    _sync_external_processes()
    return [svc.to_dict() for svc in SERVICES.values()]


def _sync_external_processes():
    """Check PID files and adopt any externally-started processes."""
    for name, pid_file in _SUPERVISOR_PID_FILES.items():
        svc = SERVICES.get(name)
        if svc is None or svc.is_running:
            continue
        ext_pid = _read_pid_file(pid_file)
        if ext_pid and _is_process_alive(ext_pid):
            svc._external_pid = ext_pid
            svc.started_at = svc.started_at or datetime.now(timezone.utc)
            svc.stopped_intentionally = False
        elif svc._external_pid is not None:
            # External process has died
            svc._external_pid = None


def get_service_status(name: str) -> dict[str, Any] | None:
    """Get status of a single service."""
    if name not in SERVICES:
        return None
    _sync_external_processes()
    return SERVICES[name].to_dict()


# ── Lifecycle ────────────────────────────────────────────────────────────────


async def start_all():
    """Start all always-on services and schedule periodic tasks."""
    for name in ("trading-engine", "research-engine", "telegram-bot"):
        await start_service(name)

    _scheduler_tasks["health-check"] = asyncio.create_task(
        _run_periodic("health-check", interval_seconds=300)
    )
    _scheduler_tasks["risk-check"] = asyncio.create_task(
        _run_periodic("risk-check", interval_seconds=3600)
    )
    _scheduler_tasks["daily-cycle"] = asyncio.create_task(
        _run_daily_at_utc("daily-cycle", hour=22, minute=0)
    )

    log.info("all_services_started")


async def stop_all():
    """Stop all services and cancel schedulers."""
    for task in _scheduler_tasks.values():
        task.cancel()
    _scheduler_tasks.clear()

    for name in SERVICES:
        await stop_service(name)

    log.info("all_services_stopped")
