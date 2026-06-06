"""Research queue API routes."""
from __future__ import annotations

import os
import sys

from fastapi import APIRouter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from mcp_servers.portfolio_server import get_research_queue, add_research_direction
from api.schemas import ResearchItemOut, AddResearchRequest

router = APIRouter(prefix="/api/research", tags=["research"])


@router.get("/queue")
async def list_research_queue():
    """Return all research directions ordered by priority."""
    result = await get_research_queue()
    return result


@router.post("/add")
async def add_research(req: AddResearchRequest):
    """Add a new research direction to the queue."""
    result = await add_research_direction(
        direction=req.direction,
        priority=req.priority,
        family=req.family,
    )
    return result
