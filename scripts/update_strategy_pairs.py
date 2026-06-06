#!/usr/bin/env python3
"""Update strategy pairs in the database to include relevant new cross pairs.

- Trend-following strategies: add EUR_JPY, GBP_JPY, AUD_JPY (good trending pairs)
- Mean-reversion strategies: add EUR_GBP, AUD_NZD (good ranging pairs)
- Breakout strategies: add GBP_JPY, EUR_JPY (volatile breakout pairs)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

from db import get_session, init_db
from db.models import Strategy

# Map strategy family -> new pairs to add
FAMILY_NEW_PAIRS: dict[str, list[str]] = {
    "trend_following": ["EUR_JPY", "GBP_JPY", "AUD_JPY"],
    "mean_reversion": ["EUR_GBP", "AUD_NZD"],
    "breakout": ["GBP_JPY", "EUR_JPY"],
}


def main():
    init_db()
    session = get_session()

    try:
        strategies = session.query(Strategy).all()
        if not strategies:
            print("No strategies found in database.")
            return

        print(f"Found {len(strategies)} strategies in database.\n")

        for strat in strategies:
            family = strat.family
            new_pairs_for_family = FAMILY_NEW_PAIRS.get(family, [])
            if not new_pairs_for_family:
                print(f"  [{strat.name}] family='{family}' -- no new pairs to add")
                continue

            current_pairs = strat.get_pairs()
            added = []
            for p in new_pairs_for_family:
                if p not in current_pairs:
                    current_pairs.append(p)
                    added.append(p)

            if added:
                strat.set_pairs(current_pairs)
                print(f"  [{strat.name}] family='{family}' -- added: {added}")
                print(f"    Full pairs list: {current_pairs}")
            else:
                print(f"  [{strat.name}] family='{family}' -- already has all cross pairs")

        session.commit()
        print("\nStrategy pairs updated successfully.")

    except Exception as e:
        session.rollback()
        print(f"ERROR: {e}")
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
