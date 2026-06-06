"""Configuration loading."""
import os
import yaml

_BASE = os.path.dirname(__file__)


def load_settings() -> dict:
    try:
        with open(os.path.join(_BASE, "settings.yaml")) as f:
            result = yaml.safe_load(f)
            if result is None:
                raise ValueError("settings.yaml is empty or returned None")
            return result
    except Exception as e:
        raise RuntimeError(f"Failed to load settings.yaml: {e}") from e


def load_thresholds() -> dict:
    try:
        with open(os.path.join(_BASE, "thresholds.yaml")) as f:
            result = yaml.safe_load(f)
            if result is None:
                raise ValueError("thresholds.yaml is empty or returned None")
            return result
    except Exception as e:
        raise RuntimeError(f"Failed to load thresholds.yaml: {e}") from e


SETTINGS = load_settings()
THRESHOLDS = load_thresholds()
