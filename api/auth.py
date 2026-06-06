"""Simple API-key authentication middleware."""
import os
from fastapi import Request, HTTPException
from starlette.middleware.base import BaseHTTPMiddleware


class APIKeyMiddleware(BaseHTTPMiddleware):
    """Require Bearer token matching GUI_API_KEY for all /api routes."""

    async def dispatch(self, request: Request, call_next):
        # Skip auth for static files, WebSocket, and health check
        path = request.url.path
        if not path.startswith("/api"):
            return await call_next(request)

        api_key = os.environ.get("GUI_API_KEY", "")
        if not api_key:
            # No key configured — allow all (dev mode)
            return await call_next(request)

        auth = request.headers.get("Authorization", "")
        if auth != f"Bearer {api_key}":
            raise HTTPException(status_code=401, detail="Invalid API key")

        return await call_next(request)
