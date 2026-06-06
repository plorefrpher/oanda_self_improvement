"""Database initialization and session management (TimescaleDB/PostgreSQL)."""
import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session
from .models import Base

# Load .env from project root
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))


def _build_database_url() -> str:
    """Build DATABASE_URL from env vars, preferring explicit URL if set."""
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    user = os.environ.get("DATABASE_USERNAME", "postgres")
    password = os.environ.get("DATABASE_PASSWORD", "")
    host = os.environ.get("DATABASE_HOST", "localhost")
    port = os.environ.get("DATABASE_PORT", "5432")
    name = os.environ.get("DATABASE_NAME", "trading")
    return f"postgresql://{user}:{password}@{host}:{port}/{name}"


DATABASE_URL = _build_database_url()

ENGINE = create_engine(
    DATABASE_URL,
    echo=False,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,  # Auto-reconnect on stale connections
    pool_reset_on_return="rollback",  # Explicit rollback when connections return to pool
    connect_args={
        # Workers hold connections for 60-90 min during baseline computation.
        # Set idle-in-transaction timeout to 3 hours to avoid premature disconnect.
        "options": "-c idle_in_transaction_session_timeout=10800000",
        # TCP keepalives prevent intermediate network devices from dropping idle connections
        "keepalives": 1,
        "keepalives_idle": 300,      # Send keepalive after 5 min idle
        "keepalives_interval": 60,   # Retry every 60 sec
        "keepalives_count": 5,       # Give up after 5 retries
    },
)


def init_db():
    """Create all tables if they don't exist, then set up TimescaleDB hypertable."""
    Base.metadata.create_all(ENGINE)

    # Convert candles to a TimescaleDB hypertable (idempotent)
    with ENGINE.connect() as conn:
        result = conn.execute(text(
            "SELECT 1 FROM timescaledb_information.hypertables "
            "WHERE hypertable_name = 'candles'"
        )).fetchone()
        if not result:
            try:
                conn.execute(text(
                    "SELECT create_hypertable('candles', 'timestamp', "
                    "migrate_data => true, if_not_exists => true)"
                ))
                conn.commit()
            except Exception:
                conn.rollback()


def get_session() -> Session:
    """Get a new database session."""
    return sessionmaker(bind=ENGINE)()
