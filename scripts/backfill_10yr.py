#!/usr/bin/env python3
"""Backfill 10 years of M15 candle data for all instruments in the universe.

Fetches from 2016-01-01 to 2025-09-25 (we already have 2025-09-25 to present).
Uses bulk_store_candles for speed with INSERT OR IGNORE.
"""
import os
import sys
import time
from datetime import datetime, timezone

# Ensure project root is on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

from db import init_db, get_session
from engine.data_collector import OandaDataCollector
from sqlalchemy import text

INSTRUMENTS = [
    # Majors
    "EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF", "AUD_USD", "USD_CAD", "NZD_USD",
    # Crosses
    "EUR_GBP", "EUR_JPY", "GBP_JPY", "EUR_AUD", "EUR_CAD", "EUR_NZD",
    "GBP_AUD", "GBP_CAD", "GBP_NZD", "AUD_JPY", "NZD_JPY", "CAD_JPY",
    "CHF_JPY", "AUD_NZD", "AUD_CAD",
    # Metals
    "XAU_USD", "XAG_USD",
    # Indices
    "UK100_GBP", "US30_USD", "SPX500_USD", "NAS100_USD", "DE30_EUR", "JP225_USD",
    # Commodities
    "BCO_USD", "WTICO_USD", "NATGAS_USD",
    # Bonds
    "USB10Y_USD", "UK10YB_GBP",
]

START_DATE = "2016-01-01T00:00:00Z"
END_DATE = "2025-09-25T00:00:00Z"
GRANULARITY = "M15"
# We break the 10-year range into yearly chunks to keep memory manageable
# and to store progress incrementally.
CHUNK_MONTHS = 6  # fetch 6 months at a time


def generate_date_chunks(start: str, end: str, months: int = 6):
    """Generate (start, end) RFC-3339 pairs in N-month chunks."""
    from dateutil.relativedelta import relativedelta
    s = datetime.fromisoformat(start.replace("Z", "+00:00"))
    e = datetime.fromisoformat(end.replace("Z", "+00:00"))
    chunks = []
    current = s
    while current < e:
        chunk_end = current + relativedelta(months=months)
        if chunk_end > e:
            chunk_end = e
        chunks.append((
            current.strftime("%Y-%m-%dT%H:%M:%SZ"),
            chunk_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ))
        current = chunk_end
    return chunks


def get_candle_count(pair: str, granularity: str = "M15") -> int:
    """Get current candle count for a pair."""
    session = get_session()
    try:
        result = session.execute(
            text("SELECT COUNT(*) FROM candles WHERE pair = :pair AND granularity = :gran"),
            {"pair": pair, "gran": granularity}
        ).scalar()
        return result or 0
    finally:
        session.close()


def main():
    init_db()

    access_token = os.environ.get("OANDA_ACCESS_TOKEN") or os.environ.get("OANDA_TOKEN")
    account_id = os.environ.get("OANDA_ACCOUNT_ID")
    environment = os.environ.get("OANDA_ENVIRONMENT", "practice")

    if not access_token or not account_id:
        print("ERROR: OANDA_ACCESS_TOKEN and OANDA_ACCOUNT_ID must be set in .env")
        sys.exit(1)

    collector = OandaDataCollector(access_token, account_id, environment)
    chunks = generate_date_chunks(START_DATE, END_DATE, CHUNK_MONTHS)

    print(f"Backfilling {len(INSTRUMENTS)} instruments, {len(chunks)} chunks each")
    print(f"Date range: {START_DATE} to {END_DATE}")
    print(f"Granularity: {GRANULARITY}")
    print(f"Total chunks: {len(INSTRUMENTS) * len(chunks)}")
    print("=" * 70)

    results = {}

    for i, pair in enumerate(INSTRUMENTS, 1):
        before_count = get_candle_count(pair, GRANULARITY)
        pair_inserted = 0
        pair_start = time.time()

        print(f"\n[{i}/{len(INSTRUMENTS)}] {pair} (existing: {before_count:,} candles)")

        for j, (chunk_start, chunk_end) in enumerate(chunks, 1):
            try:
                print(f"  Chunk {j}/{len(chunks)}: {chunk_start[:10]} -> {chunk_end[:10]} ... ", end="", flush=True)

                df = collector.fetch_history(pair, GRANULARITY, chunk_start, chunk_end)

                if df.empty:
                    print("no data")
                    time.sleep(0.5)
                    continue

                inserted = collector.bulk_store_candles(df, pair, GRANULARITY)
                pair_inserted += inserted
                print(f"{len(df):,} fetched, {inserted:,} stored")

                # Rate limit: 0.5s between batch requests
                time.sleep(0.5)

            except Exception as exc:
                print(f"ERROR: {exc}")
                # For non-forex instruments, data may not be available for early dates
                # Continue with next chunk
                time.sleep(1.0)
                continue

        after_count = get_candle_count(pair, GRANULARITY)
        elapsed = time.time() - pair_start
        results[pair] = after_count
        print(f"  => {pair}: {after_count:,} total candles (+{after_count - before_count:,} new) [{elapsed:.1f}s]")

    # Final report
    print("\n" + "=" * 70)
    print("FINAL CANDLE COUNTS PER INSTRUMENT")
    print("=" * 70)
    total = 0
    for pair in INSTRUMENTS:
        count = results.get(pair, get_candle_count(pair, GRANULARITY))
        total += count
        print(f"  {pair:<20s} {count:>10,}")
    print("-" * 35)
    print(f"  {'TOTAL':<20s} {total:>10,}")
    print("=" * 70)


if __name__ == "__main__":
    main()
