"""Strategy framework -- base classes, concrete strategies, and registry."""
from strategies.base import BaseStrategy, Direction, Signal, HOLD_SIGNAL
from strategies.registry import StrategyRegistry, register

__all__ = [
    "BaseStrategy",
    "Direction",
    "Signal",
    "HOLD_SIGNAL",
    "StrategyRegistry",
    "register",
]
