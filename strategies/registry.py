"""Strategy registry -- discovery, registration, and DB loading."""
from __future__ import annotations

import importlib
import pkgutil
from typing import TYPE_CHECKING

import structlog

from strategies.base import BaseStrategy

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

log = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Global registry
# ---------------------------------------------------------------------------
_REGISTRY: dict[str, type[BaseStrategy]] = {}


def register(cls: type[BaseStrategy]) -> type[BaseStrategy]:
    """Class decorator that registers a strategy in the global registry.

    Usage::

        @register
        class MyStrategy(BaseStrategy):
            name = "my_strategy"
            ...
    """
    if not issubclass(cls, BaseStrategy):
        raise TypeError(f"{cls!r} is not a BaseStrategy subclass")
    key = cls.name
    if key in _REGISTRY:
        log.warning("strategy_overwrite", name=key, old=_REGISTRY[key], new=cls)
    _REGISTRY[key] = cls
    log.debug("strategy_registered", name=key, family=cls.family)
    return cls


class StrategyRegistry:
    """Facade for discovering, retrieving, and instantiating strategies."""

    def __init__(self) -> None:
        _ensure_discovered()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    @staticmethod
    def get_strategy(name: str, **kwargs) -> BaseStrategy:
        """Return a fresh instance of the named strategy."""
        _ensure_discovered()
        cls = _REGISTRY.get(name)
        if cls is None:
            raise KeyError(
                f"Unknown strategy {name!r}. "
                f"Available: {list(_REGISTRY.keys())}"
            )
        return cls(**kwargs)

    @staticmethod
    def list_strategies() -> list[str]:
        """Return names of all registered strategies."""
        _ensure_discovered()
        return sorted(_REGISTRY.keys())

    @staticmethod
    def list_strategy_classes() -> dict[str, type[BaseStrategy]]:
        """Return the full name -> class mapping."""
        _ensure_discovered()
        return dict(_REGISTRY)

    @staticmethod
    def load_from_db(session: "Session") -> list[BaseStrategy]:
        """Load strategies that exist in the DB ``strategies`` table and
        instantiate them with their persisted parameters and pairs.

        Strategies whose name is not in the registry are skipped with a
        warning.
        """
        from db.models import Strategy as StrategyModel  # noqa: WPS433

        _ensure_discovered()
        instances: list[BaseStrategy] = []
        rows = session.query(StrategyModel).all()
        for row in rows:
            cls = _REGISTRY.get(row.name)
            if cls is None:
                log.warning("db_strategy_not_in_registry", name=row.name)
                continue
            params = row.get_parameters()
            pairs = row.get_pairs()
            inst = cls(parameters=params or None, pairs=pairs or None)
            inst.pair_params = row.get_all_pair_parameters()
            instances.append(inst)
            log.info(
                "strategy_loaded_from_db",
                name=row.name,
                lifecycle=row.lifecycle_stage,
                pairs=pairs,
            )
        return instances


# ---------------------------------------------------------------------------
# Auto-discovery
# ---------------------------------------------------------------------------
_discovered = False


def _ensure_discovered() -> None:
    """Import all modules in the ``strategies`` package so that ``@register``
    decorators execute and populate ``_REGISTRY``."""
    global _discovered
    if _discovered:
        return
    import strategies  # noqa: WPS433

    for _importer, modname, _ispkg in pkgutil.iter_modules(strategies.__path__):
        if modname.startswith("_") or modname in ("base", "registry"):
            continue
        try:
            importlib.import_module(f"strategies.{modname}")
            log.debug("strategy_module_imported", module=modname)
        except Exception:
            log.error("strategy_module_import_failed", module=modname, exc_info=True)
    _discovered = True
