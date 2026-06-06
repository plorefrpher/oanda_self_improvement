"""Centralized structlog configuration."""
import os
import logging
from logging.handlers import RotatingFileHandler
import structlog

LOG_DIR = os.path.join(os.path.dirname(__file__), "logs")
os.makedirs(LOG_DIR, exist_ok=True)


def setup_logging(level: str = "INFO"):
    """Configure structlog with JSON output to rotating files."""
    # Guard against duplicate handlers on repeated calls
    root = logging.getLogger()
    if root.handlers:
        return

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Set up rotating file handlers
    log_configs = {
        "trades": ("trades.log", 10 * 1024 * 1024, 5),
        "errors": ("errors.log", 5 * 1024 * 1024, 5),
        "performance": ("performance.log", 10 * 1024 * 1024, 5),
        "system": ("system.log", 10 * 1024 * 1024, 5),
    }

    for name, (filename, max_bytes, backup_count) in log_configs.items():
        logger = logging.getLogger(name)
        logger.setLevel(getattr(logging, level))
        handler = RotatingFileHandler(
            os.path.join(LOG_DIR, filename),
            maxBytes=max_bytes,
            backupCount=backup_count,
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)

    # Root logger for console
    root = logging.getLogger()
    root.setLevel(getattr(logging, level))
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(message)s"))
    root.addHandler(console)


def get_logger(service: str = "trading_bot"):
    """Get a bound structlog logger for a service."""
    return structlog.get_logger(service=service)
