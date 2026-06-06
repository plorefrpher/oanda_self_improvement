"""Service management router — start/stop/restart managed subprocesses."""

from typing import Literal

from fastapi import APIRouter, HTTPException

from api.process_manager import (
    SERVICES,
    get_all_status,
    get_service_status,
    start_service,
    stop_service,
    restart_service,
)

router = APIRouter(prefix="/api/services", tags=["services"])


@router.get("")
async def list_services() -> list[dict]:
    return get_all_status()


@router.get("/{name}")
async def get_service(name: str) -> dict:
    status = get_service_status(name)
    if status is None:
        raise HTTPException(status_code=404, detail=f"Unknown service '{name}'")
    return status


@router.post("/{name}/{action}")
async def control_service(
    name: str,
    action: Literal["start", "stop", "restart", "run"],
) -> dict:
    if name not in SERVICES:
        raise HTTPException(status_code=404, detail=f"Unknown service '{name}'")

    if action == "run":
        # Manual trigger for scheduled tasks — start and let it run to completion
        result = await start_service(name)
    elif action == "start":
        result = await start_service(name)
    elif action == "stop":
        result = await stop_service(name)
    else:
        result = await restart_service(name)

    if "error" in result:
        raise HTTPException(status_code=500, detail=result["error"])

    return result
