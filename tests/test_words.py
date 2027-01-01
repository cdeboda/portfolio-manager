"""Wording and date ranges."""
import pandas as pd

from core import summary
from core.words import count


def test_one_or_more():
    assert [count(n, "ticker") for n in (0, 1, 2)] == ["0 tickers", "1 ticker", "2 tickers"]


def test_year_to_date_starts_at_the_last_day_of_the_year_before():
    start = lambda rng, day: summary.range_start(rng, pd.Timestamp(day))
    assert start("YTD", "2026-07-15") == start("YTD", "2026-01-01") == pd.Timestamp("2025-12-31")
    assert start("YTD", "2027-12-31") == pd.Timestamp("2026-12-31")
    assert start("1Y", "2026-07-15") == pd.Timestamp("2025-07-15") and start("All", "2026-07-15") is None
    assert list(summary.RANGES) == ["1W", "1M", "3M", "YTD", "1Y", "All"]
