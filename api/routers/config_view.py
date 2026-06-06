"""Config viewer router — read-only access to YAML configuration."""
from __future__ import annotations

import os
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/config", tags=["config"])

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SETTINGS_PATH = os.path.join(PROJECT_ROOT, "config", "settings.yaml")
THRESHOLDS_PATH = os.path.join(PROJECT_ROOT, "config", "thresholds.yaml")

SENSITIVE_SUBSTRINGS = ("token", "secret", "password", "key")


def _sanitize(obj: Any) -> Any:
    """Recursively remove keys that contain sensitive substrings."""
    if isinstance(obj, dict):
        return {
            k: _sanitize(v)
            for k, v in obj.items()
            if not any(s in k.lower() for s in SENSITIVE_SUBSTRINGS)
        }
    if isinstance(obj, list):
        return [_sanitize(item) for item in obj]
    return obj


def _load_yaml(path: str) -> dict:
    """Load and parse a YAML file, raising 404 if missing."""
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail=f"Config file not found: {os.path.basename(path)}")
    with open(path, "r") as f:
        data = yaml.safe_load(f)
    return data if isinstance(data, dict) else {}


@router.get("/settings")
async def get_settings():
    """Return settings.yaml with sensitive keys removed."""
    data = _load_yaml(SETTINGS_PATH)
    return _sanitize(data)


@router.get("/thresholds")
async def get_thresholds():
    """Return thresholds.yaml as-is."""
    return _load_yaml(THRESHOLDS_PATH)
