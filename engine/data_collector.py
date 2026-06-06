"""OANDA candle fetching and account data retrieval."""
from __future__ import annotations

import functools
import time
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import structlog
from oandapyV20 import API
from oandapyV20.exceptions import V20Error
from oandapyV20.contrib.factories import InstrumentsCandlesFactory
import oandapyV20.endpoints.instruments as instruments
import oandapyV20.endpoints.accounts as accounts
import oandapyV20.endpoints.trades as trades
import oandapyV20.endpoints.positions as positions

from db import get_session
from db.models import Candle

log = structlog.get_logger(__name__)

# oandapyV20 uses "practice" for demo environment
_ENV_MAP = {"demo": "practice", "practice": "practice", "live": "live"}

# Max retries on transient failures
MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 2.0


def _retry(func):
    """Decorator: retry on V20Error / connection errors with exponential backoff."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        last_exc: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                return func(*args, **kwargs)
            except V20Error as exc:
                last_exc = exc
                # Don't retry client errors (4xx) except 429 (rate limit)
                if exc.code < 500 and exc.code != 429:
                    raise
                wait = RETRY_BACKOFF_BASE ** attempt
                log.warning("oanda_api_error", code=exc.code, attempt=attempt,
                            wait=wait, msg=str(exc.msg)[:200])
                time.sleep(wait)
            except (ConnectionError, TimeoutError, OSError) as exc:
                last_exc = exc
                wait = RETRY_BACKOFF_BASE ** attempt
                log.warning("connection_error", attempt=attempt, wait=wait,
                            error=str(exc)[:200])
                time.sleep(wait)
        raise last_exc  # type: ignore[misc]

    return wrapper


class OandaDataCollector:
    """Wraps oandapyV20 for candle fetching and account queries."""

    def __init__(
        self,
        access_token: str,
        account_id: str,
        environment: str = "practice",
    ) -> None:
        env = _ENV_MAP.get(environment, "practice")
        self.client = API(
            access_token=access_token,
            environment=env,
            request_params={"timeout": 30},
        )
        self.account_id = account_id
        self._log = log.bind(account_id=account_id, environment=env)
        self._log.info("data_collector_init")

    # ------------------------------------------------------------------
    # Candle fetching
    # ------------------------------------------------------------------

    @_retry
    def fetch_candles(
        self,
        pair: str,
        granularity: str = "M15",
        from_time: str | None = None,
        count: int = 500,
    ) -> pd.DataFrame:
        """Fetch candles for a pair. Returns DataFrame with bid/ask OHLCV.

        Parameters
        ----------
        pair : instrument name, e.g. "EUR_USD"
        granularity : OANDA granularity string, e.g. "M15", "H1", "D"
        from_time : RFC-3339 datetime string, e.g. "2024-01-01T00:00:00Z"
        count : number of candles to retrieve (max 5000)
        """
        params: dict[str, Any] = {
            "granularity": granularity,
            "price": "BA",  # bid and ask
        }
        if from_time:
            # OANDA: when 'from' is specified, 'count' is optional and limits
            # the number of candles returned *after* that timestamp.
            # Do not include both without intent.
            params["from"] = from_time
            params["count"] = min(count, 5000)
        else:
            params["count"] = min(count, 5000)

        req = instruments.InstrumentsCandles(instrument=pair, params=params)
        resp = self.client.request(req)
        return self._candles_to_df(resp)

    @_retry
    def fetch_latest_candle(
        self, pair: str, granularity: str = "M15"
    ) -> pd.DataFrame:
        """Fetch the single latest *completed* candle."""
        params: dict[str, Any] = {
            "granularity": granularity,
            "price": "BA",
            "count": 2,  # get 2; the last may be incomplete
        }
        req = instruments.InstrumentsCandles(instrument=pair, params=params)
        resp = self.client.request(req)
        df = self._candles_to_df(resp)
        # Keep only completed candles, take the most recent one
        completed = df[df["complete"] == True]  # noqa: E712
        if completed.empty:
            self._log.warning("no_completed_candle", pair=pair, granularity=granularity)
            return df.tail(1)
        return completed.tail(1).reset_index(drop=True)

    def fetch_history(
        self,
        pair: str,
        granularity: str,
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        """Fetch full history with auto-pagination via InstrumentsCandlesFactory.

        Parameters
        ----------
        pair : instrument name
        granularity : OANDA granularity
        start_date : RFC-3339 start, e.g. "2024-01-01T00:00:00Z"
        end_date : RFC-3339 end (defaults to now)
        """
        params: dict[str, Any] = {
            "from": start_date,
            "granularity": granularity,
            "price": "BA",
            "count": 2500,
        }
        if end_date:
            params["to"] = end_date

        all_candles: list[dict] = []
        for req in InstrumentsCandlesFactory(instrument=pair, params=params):
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    self.client.request(req)
                    batch = req.response.get("candles", [])
                    all_candles.extend(batch)
                    break
                except (V20Error, ConnectionError, TimeoutError, OSError) as exc:
                    if attempt == MAX_RETRIES:
                        raise
                    wait = RETRY_BACKOFF_BASE ** attempt
                    self._log.warning("history_batch_retry", pair=pair,
                                      attempt=attempt, wait=wait,
                                      error=str(exc)[:200])
                    time.sleep(wait)

        if not all_candles:
            self._log.warning("no_history_candles", pair=pair,
                              start=start_date, end=end_date)
            return pd.DataFrame()

        # De-duplicate by timestamp (overlapping batches from includeFirst)
        seen: set[str] = set()
        unique_candles: list[dict] = []
        for c in all_candles:
            ts = c["time"]
            if ts not in seen:
                seen.add(ts)
                unique_candles.append(c)

        return self._candles_to_df({"candles": unique_candles})

    # ------------------------------------------------------------------
    # Database persistence
    # ------------------------------------------------------------------

    def store_candles(
        self, df: pd.DataFrame, pair: str, granularity: str
    ) -> int:
        """Save candle DataFrame to SQLite. Returns count of new rows inserted."""
        if df.empty:
            return 0

        session = get_session()
        inserted = 0
        try:
            for _, row in df.iterrows():
                ts = row["timestamp"]
                if isinstance(ts, str):
                    ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))

                # Upsert: skip if already exists
                existing = (
                    session.query(Candle)
                    .filter_by(pair=pair, granularity=granularity, timestamp=ts)
                    .first()
                )
                if existing:
                    continue

                candle = Candle(
                    pair=pair,
                    granularity=granularity,
                    timestamp=ts,
                    bid_open=float(row["bid_open"]),
                    bid_high=float(row["bid_high"]),
                    bid_low=float(row["bid_low"]),
                    bid_close=float(row["bid_close"]),
                    ask_open=float(row["ask_open"]),
                    ask_high=float(row["ask_high"]),
                    ask_low=float(row["ask_low"]),
                    ask_close=float(row["ask_close"]),
                    volume=int(row["volume"]),
                    complete=1 if row["complete"] else 0,
                )
                session.add(candle)
                inserted += 1

            session.commit()
            self._log.info("candles_stored", pair=pair, granularity=granularity,
                           inserted=inserted)
        except Exception:
            session.rollback()
            self._log.exception("candle_store_failed", pair=pair)
            raise
        finally:
            session.close()

        return inserted

    def bulk_store_candles(self, df, pair, granularity="M15"):
        """Fast bulk insert using INSERT OR IGNORE."""
        if df.empty:
            return 0
        from sqlalchemy import text
        session = get_session()
        try:
            rows = []
            for _, row in df.iterrows():
                ts = row['timestamp']
                # Convert pandas Timestamp to Python datetime for SQLite compatibility
                if hasattr(ts, 'to_pydatetime'):
                    ts = ts.to_pydatetime()
                elif isinstance(ts, str):
                    ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                rows.append({
                    'pair': pair, 'granularity': granularity,
                    'timestamp': ts,
                    'bid_open': float(row['bid_open']), 'bid_high': float(row['bid_high']),
                    'bid_low': float(row['bid_low']), 'bid_close': float(row['bid_close']),
                    'ask_open': float(row['ask_open']), 'ask_high': float(row['ask_high']),
                    'ask_low': float(row['ask_low']), 'ask_close': float(row['ask_close']),
                    'volume': int(row.get('volume', 0)), 'complete': 1,
                })
            if rows:
                try:
                    session.execute(text(
                        "INSERT OR IGNORE INTO candles (pair, granularity, timestamp, "
                        "bid_open, bid_high, bid_low, bid_close, "
                        "ask_open, ask_high, ask_low, ask_close, volume, complete) "
                        "VALUES (:pair, :granularity, :timestamp, "
                        ":bid_open, :bid_high, :bid_low, :bid_close, "
                        ":ask_open, :ask_high, :ask_low, :ask_close, :volume, :complete)"
                    ), rows)
                    session.commit()
                except Exception:
                    session.rollback()
                    self._log.exception("bulk_store_candles_failed", pair=pair)
                    raise
                return len(rows)
            return 0
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Account queries
    # ------------------------------------------------------------------

    @_retry
    def get_account_summary(self) -> dict[str, Any]:
        """Return OANDA account summary as a flat dict."""
        req = accounts.AccountSummary(self.account_id)
        resp = self.client.request(req)
        return resp.get("account", resp)

    @_retry
    def get_open_trades(self) -> list[dict[str, Any]]:
        """Return list of currently open trades."""
        req = trades.OpenTrades(self.account_id)
        resp = self.client.request(req)
        return resp.get("trades", [])

    @_retry
    def get_open_positions(self) -> list[dict[str, Any]]:
        """Return list of open positions."""
        req = positions.OpenPositions(self.account_id)
        resp = self.client.request(req)
        return resp.get("positions", [])

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _candles_to_df(resp: dict) -> pd.DataFrame:
        """Convert OANDA candles response to a DataFrame."""
        candles = resp.get("candles", [])
        if not candles:
            return pd.DataFrame()

        rows = []
        for c in candles:
            bid = c.get("bid", {})
            ask = c.get("ask", {})
            rows.append({
                "timestamp": c["time"],
                "bid_open": float(bid.get("o", 0)),
                "bid_high": float(bid.get("h", 0)),
                "bid_low": float(bid.get("l", 0)),
                "bid_close": float(bid.get("c", 0)),
                "ask_open": float(ask.get("o", 0)),
                "ask_high": float(ask.get("h", 0)),
                "ask_low": float(ask.get("l", 0)),
                "ask_close": float(ask.get("c", 0)),
                "volume": int(c.get("volume", 0)),
                "complete": c.get("complete", False),
            })

        df = pd.DataFrame(rows)
        # Parse timestamps to timezone-aware datetime
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        # Add mid-price columns for strategy convenience
        df["open"] = (df["bid_open"] + df["ask_open"]) / 2
        df["high"] = (df["bid_high"] + df["ask_high"]) / 2
        df["low"] = (df["bid_low"] + df["ask_low"]) / 2
        df["close"] = (df["bid_close"] + df["ask_close"]) / 2
        return df
