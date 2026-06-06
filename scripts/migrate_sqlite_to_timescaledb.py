"""Migrate data from SQLite to TimescaleDB.

Reads all tables from the SQLite database and inserts into TimescaleDB.
Handles JSON Text -> JSONB conversion for Strategy and related models.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

from psycopg2.extras import Json
from sqlalchemy import create_engine, text, inspect
from sqlalchemy.orm import sessionmaker

# Source: SQLite
SQLITE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "trading.db")
sqlite_engine = create_engine(f"sqlite:///{SQLITE_PATH}", echo=False)
SqliteSession = sessionmaker(bind=sqlite_engine)

# Target: TimescaleDB
from db import ENGINE as pg_engine, init_db
PgSession = sessionmaker(bind=pg_engine)

# JSON columns that need conversion from Text -> native dict/list
JSON_COLUMNS = {
    "strategies": [
        "overlay_results", "pairs", "parameters", "pair_parameters",
        "pair_metrics", "pair_wfe", "pair_mc", "pair_cpcv",
        "fitness_history", "enhancements_applied", "best_session", "best_days",
    ],
    "strategy_versions": [
        "parameters", "pair_parameters", "enhancements_applied", "best_session",
    ],
    "approval_requests": ["context_json"],
    "backtest_cache": ["result_json"],
}

# Boolean columns that need conversion from int -> bool
BOOL_COLUMNS = {
    "candles": ["complete"],
    "notifications": ["read"],
}

# Tables to migrate in order (respecting FK constraints)
TABLE_ORDER = [
    "strategies",
    "trades",
    "candles",
    "performance",
    "research_queue",
    "strategy_versions",
    "backtest_cache",
    "strategy_insights",
    "notifications",
    "approval_requests",
]

BATCH_SIZE = 5000


def parse_json_safe(val):
    """Parse a JSON string, returning None if invalid."""
    if val is None:
        return None
    if isinstance(val, (dict, list)):
        return val
    try:
        return json.loads(val)
    except (json.JSONDecodeError, TypeError):
        return None


def migrate_table(table_name: str):
    """Migrate a single table from SQLite to TimescaleDB."""
    sqlite_sess = SqliteSession()
    pg_sess = PgSession()

    try:
        # Check if table exists in SQLite
        inspector = inspect(sqlite_engine)
        if table_name not in inspector.get_table_names():
            print(f"  {table_name}: SKIP (not in SQLite)")
            return

        # Get column info
        columns = [col["name"] for col in inspector.get_columns(table_name)]

        # Check if target has data already
        count = pg_sess.execute(text(f"SELECT COUNT(*) FROM {table_name}")).scalar()
        if count > 0:
            print(f"  {table_name}: SKIP ({count} rows already exist)")
            return

        # Count source rows
        src_count = sqlite_sess.execute(text(f"SELECT COUNT(*) FROM {table_name}")).scalar()
        if src_count == 0:
            print(f"  {table_name}: SKIP (empty)")
            return

        print(f"  {table_name}: migrating {src_count} rows...", end="", flush=True)

        json_cols = set(JSON_COLUMNS.get(table_name, []))
        bool_cols = set(BOOL_COLUMNS.get(table_name, []))

        # For candles, skip the 'id' column (no longer exists in PG schema)
        skip_cols = set()
        if table_name == "candles":
            skip_cols.add("id")

        effective_cols = [c for c in columns if c not in skip_cols]

        offset = 0
        total_inserted = 0

        while True:
            rows = sqlite_sess.execute(
                text(f"SELECT * FROM {table_name} LIMIT {BATCH_SIZE} OFFSET {offset}")
            ).fetchall()

            if not rows:
                break

            for row in rows:
                row_dict = dict(zip(columns, row))

                # Remove skipped columns
                for c in skip_cols:
                    row_dict.pop(c, None)

                # Convert JSON text -> Json() wrapped objects for JSONB columns
                for col in json_cols:
                    if col in row_dict:
                        parsed = parse_json_safe(row_dict[col])
                        row_dict[col] = Json(parsed) if parsed is not None else None

                # Convert int -> bool for boolean columns
                for col in bool_cols:
                    if col in row_dict:
                        row_dict[col] = bool(row_dict[col]) if row_dict[col] is not None else False

                col_names = ", ".join(row_dict.keys())
                placeholders = ", ".join(f":{k}" for k in row_dict.keys())

                try:
                    pg_sess.execute(
                        text(f"INSERT INTO {table_name} ({col_names}) VALUES ({placeholders})"),
                        row_dict,
                    )
                except Exception as e:
                    if "duplicate" in str(e).lower():
                        pg_sess.rollback()
                        continue
                    raise

            pg_sess.commit()
            total_inserted += len(rows)
            offset += BATCH_SIZE
            print(f" {total_inserted}", end="", flush=True)

        # Reset sequences for tables with auto-increment
        if table_name != "candles":
            try:
                pg_sess.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table_name}), 1))"
                ))
                pg_sess.commit()
            except Exception:
                pg_sess.rollback()

        print(f" OK ({total_inserted} rows)")

    except Exception as e:
        pg_sess.rollback()
        print(f" ERROR: {e}")
        raise
    finally:
        sqlite_sess.close()
        pg_sess.close()


def main():
    print("=== SQLite -> TimescaleDB Migration ===")
    print(f"Source: {SQLITE_PATH}")
    print(f"Target: {pg_engine.url}")
    print()

    # Ensure target tables exist
    init_db()
    print("Target tables ready.\n")

    for table in TABLE_ORDER:
        migrate_table(table)

    print("\nMigration complete!")

    # Summary
    pg_sess = PgSession()
    print("\nRow counts:")
    for table in TABLE_ORDER:
        try:
            count = pg_sess.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
            print(f"  {table}: {count:,}")
        except Exception:
            print(f"  {table}: ERROR")
    pg_sess.close()


if __name__ == "__main__":
    main()
