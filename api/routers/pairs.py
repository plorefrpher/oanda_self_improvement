"""Pairs / instrument configuration API routes."""
from __future__ import annotations

import os
import sys

import yaml
from fastapi import APIRouter, HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "config",
    "settings.yaml",
)

router = APIRouter(prefix="/api", tags=["pairs"])


@router.get("/pairs")
async def list_pairs():
    """Return the pairs configuration from settings.yaml."""
    if not os.path.exists(CONFIG_PATH):
        raise HTTPException(status_code=404, detail="settings.yaml not found")

    with open(CONFIG_PATH, "r") as f:
        cfg = yaml.safe_load(f)

    pairs = cfg.get("pairs", {})
    return {
        "majors": pairs.get("majors", []),
        "crosses": pairs.get("crosses", []),
        "metals": pairs.get("metals", []),
        "indices": pairs.get("indices", []),
        "commodities": pairs.get("commodities", []),
        "bonds": pairs.get("bonds", []),
        "universe": pairs.get("universe", []),
        "max_active": pairs.get("max_active", 0),
    }
