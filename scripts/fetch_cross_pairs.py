#!/usr/bin/env python3
"""Fetch 6 months of M15 historical data for new cross pairs.

Connects to OANDA live API, checks which pairs already have data in the DB,
and fetches missing history for the new cross pairs added to the universe.
"""
from __future__ import annotations

import os
import sys

# Ensure project root is on the path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

from db import get_session, init_db
from db.models import Candle
from engine.data_collector import OandaDataCollector
from config import SETTINGS

# Date range: 6 months back from 2026-03-26
START_DATE = "2025-09-26T00:00:00Z"
END_DATE = "2026-03-26T00:00:00Z"
GRANULARITY = "M15"


def pairs_with_data(session) -> set[str]:
    """Return set of pairs that already have candle data in the DB."""
    rows = (
        session.query(Candle.pair)
        .filter(Candle.granularity == GRANULARITY)
        .distinct()
        .all()
    )
    return {r[0] for r in rows}


def main():
    init_db()

    access_token = os.environ.get("OANDA_ACCESS_TOKEN", "")
    account_id = os.environ.get("OANDA_ACCOUNT_ID", "")
    environment = os.environ.get("OANDA_ENVIRONMENT", "live")

    if not access_token or not account_id:
        print("ERROR: OANDA_ACCESS_TOKEN and OANDA_ACCOUNT_ID must be set in .env")
        sys.exit(1)

    collector = OandaDataCollector(
        access_token=access_token,
        account_id=account_id,
        environment=environment,
    )

    universe = SETTINGS["pairs"]["universe"]
    session = get_session()

    try:
        existing = pairs_with_data(session)
        print(f"Pairs already in DB: {sorted(existing)}")
        print(f"Full universe: {len(universe)} pairs")

        new_pairs = [p for p in universe if p not in existing]
        if not new_pairs:
            print("All pairs already have data in the database. Nothing to fetch.")
            return

        print(f"\nNew pairs to fetch: {new_pairs}")
        print(f"Date range: {START_DATE} to {END_DATE}")
        print(f"Granularity: {GRANULARITY}\n")

        results = {}
        for pair in new_pairs:
            print(f"Fetching {pair}...", end=" ", flush=True)
            try:
                df = collector.fetch_history(
                    pair=pair,
                    granularity=GRANULARITY,
                    start_date=START_DATE,
                    end_date=END_DATE,
                )
                if df.empty:
                    print(f"WARNING: No data returned for {pair}")
                    results[pair] = 0
                    continue

                inserted = collector.store_candles(df, pair, GRANULARITY)
                results[pair] = len(df)
                print(f"OK - {len(df)} candles fetched, {inserted} new rows inserted")
            except Exception as e:
                print(f"ERROR: {e}")
                results[pair] = 0

        print("\n" + "=" * 60)
        print("SUMMARY")
        print("=" * 60)
        total = 0
        for pair, count in results.items():
            status = "OK" if count > 0 else "FAILED"
            print(f"  {pair:12s}: {count:6d} candles  [{status}]")
            total += count
        print(f"\n  Total candles fetched: {total}")
        print(f"  Pairs processed: {len(results)}")

    finally:
        session.close()


if __name__ == "__main__":
    main()
