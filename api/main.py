"""FastAPI application for the trading system GUI."""
from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

# Ensure project root is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

from db import init_db
from api.auth import APIKeyMiddleware
from api.websocket import handle_ws, poll_account_loop, poll_notifications_loop, poll_approvals_loop
from api.process_manager import start_all, stop_all

# Import routers
from api.routers import (
    account,
    strategies,
    trades,
    research,
    risk,
    pairs,
    trading,
    services,
    logs,
    notifications,
    approvals,
    config_view,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start background polling tasks on startup."""
    init_db()

    # Start background polling for WebSocket updates
    bg_tasks = [
        asyncio.create_task(poll_account_loop()),
        asyncio.create_task(poll_notifications_loop()),
        asyncio.create_task(poll_approvals_loop()),
    ]

    # Start all trading services as managed subprocesses
    await start_all()

    yield

    # Shutdown: stop services, cancel background tasks
    await stop_all()
    for t in bg_tasks:
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Trading System GUI",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS for dev (Vite runs on :5173)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API key auth
app.add_middleware(APIKeyMiddleware)

# Register routers
app.include_router(account.router)
app.include_router(strategies.router)
app.include_router(trades.router)
app.include_router(research.router)
app.include_router(risk.router)
app.include_router(pairs.router)
app.include_router(trading.router)
app.include_router(services.router)
app.include_router(logs.router)
app.include_router(notifications.router)
app.include_router(approvals.router)
app.include_router(config_view.router)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await handle_ws(ws)


# Serve frontend static files in production
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")
