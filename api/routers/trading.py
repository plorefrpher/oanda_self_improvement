"""Trading control router — pause/resume trading via flag file."""

import os
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/trading", tags=["trading"])

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PAUSE_FLAG = os.path.join(PROJECT_ROOT, ".trading_paused")


class TradingStatus(BaseModel):
    is_paused: bool
    paused_since: str | None = None


def _get_trading_status() -> TradingStatus:
    if os.path.exists(PAUSE_FLAG):
        mtime = os.path.getmtime(PAUSE_FLAG)
        paused_since = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()
        return TradingStatus(is_paused=True, paused_since=paused_since)
    return TradingStatus(is_paused=False)


@router.get("/status")
async def trading_status() -> TradingStatus:
    return _get_trading_status()


@router.post("/pause")
async def pause_trading() -> TradingStatus:
    try:
        with open(PAUSE_FLAG, "w") as f:
            f.write(datetime.now(tz=timezone.utc).isoformat())
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Failed to create pause flag: {e}")
    return _get_trading_status()


@router.post("/resume")
async def resume_trading() -> TradingStatus:
    try:
        os.remove(PAUSE_FLAG)
    except FileNotFoundError:
        pass
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Failed to remove pause flag: {e}")
    return _get_trading_status()
