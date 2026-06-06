"""Log viewer router — read and filter structlog JSON log files."""

import json
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/api/logs", tags=["logs"])

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ALLOWED_LOGS = {
    "engine": "logs/engine.log",
    "supervisor": "logs/supervisor.log",
    "telegram": "logs/telegram.log",
    "trades": "logs/trades.log",
    "errors": "logs/errors.log",
    "performance": "logs/performance.log",
    "system": "logs/system.log",
}


def _read_last_lines(filepath: str, n: int) -> list[str]:
    """Read the last n lines from a file efficiently."""
    try:
        with open(filepath, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            if size == 0:
                return []

            block_size = 8192
            lines: list[bytes] = []
            remaining = size

            while remaining > 0 and len(lines) <= n:
                read_size = min(block_size, remaining)
                remaining -= read_size
                f.seek(remaining)
                block = f.read(read_size)
                lines = block.splitlines() + lines

            return [line.decode("utf-8", errors="replace") for line in lines[-n:]]
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Log file not found")
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied reading log file")


@router.get("/{logfile}")
async def get_log(
    logfile: str,
    lines: int = Query(default=100, ge=1, le=5000),
    level: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    if logfile not in ALLOWED_LOGS:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown log '{logfile}'. Valid: {list(ALLOWED_LOGS.keys())}",
        )

    filepath = os.path.join(PROJECT_ROOT, ALLOWED_LOGS[logfile])
    raw_lines = _read_last_lines(filepath, lines)

    entries: list[dict[str, Any]] = []
    for raw in raw_lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            entry = {"message": raw, "level": "raw"}

        if level and entry.get("level", "").lower() != level.lower():
            continue

        entries.append(entry)

    return entries
