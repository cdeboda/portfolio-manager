"""The name of each ticker, for the Holdings tab: from the built-in lists, or looked up once on Yahoo Finance and saved
(setting "ticker_names")."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd

from . import db
from .classify import COINS, CRYPTO, NAMES, _quote, _yahoo_info, far_off, likely_coins

RETRY_DAYS = 30  # when Yahoo has no name for a ticker


def built_in(symbol: str, price: float | None) -> str | None:
    s = symbol.upper()
    if s in ("BTC", "ETH") and price and price > 500:  # also the tickers of two Grayscale funds, which cost far less
        return COINS[s][0]
    return NAMES.get(s)


def _saved() -> dict[str, list]:
    try:
        d = json.loads(db.get_setting("ticker_names", "") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _tickers(holdings: pd.DataFrame) -> dict[str, tuple[str, float | None, bool]]:
    """{ticker: (key it's saved under, saved price, held as crypto)}. A ticker moved into or out of Crypto gets another
    key, so it's looked up again: AMP is a stock and a coin."""
    likely, prices = likely_coins(holdings), holdings.groupby("symbol")["price"].median().to_dict()
    out = {}
    for s, g in zip(holdings["symbol"], holdings["group"]):
        crypto = g == CRYPTO or s.upper() in likely
        out[s] = (f"{s.upper()}*" if crypto else s.upper(), prices.get(s), crypto)
    return out


def names(holdings: pd.DataFrame) -> dict[str, str]:
    """{ticker: name}, "" when it isn't known. `holdings` are every account's, from db.holdings_df()."""
    saved = _saved()
    return {s: built_in(s, price) or (saved.get(key) or [""])[0] for s, (key, price, _) in _tickers(holdings).items()}


def missing(holdings: pd.DataFrame, account_id: int | None = None, today: date | None = None) -> list[str]:
    """Tickers to look up (in one account, or all): no name yet, and not tried in the last RETRY_DAYS."""
    here = set(holdings["symbol"] if account_id is None else holdings.loc[holdings["account_id"] == account_id, "symbol"])
    saved, since = _saved(), f"{(today or date.today()) - timedelta(days=RETRY_DAYS)}"
    return sorted(s for s, (key, price, _) in _tickers(holdings).items() if s in here and not built_in(s, price)
                  and not (key in saved and (saved[key][0] or saved[key][1] > since)))


def _clean(info: dict | None) -> str:
    name = str((info or {}).get("longName") or (info or {}).get("shortName") or "").strip()
    return re.sub(r"\s+USD$", "", name) if str((info or {}).get("quoteType")).upper() == "CRYPTOCURRENCY" else name


def _look_up(symbol: str, price: float | None, crypto: bool, fetch) -> str | None:
    """The name, "" when Yahoo has none that fits, or None when it couldn't be reached."""
    ids = [f"{symbol}-USD", symbol] if crypto and "-" not in symbol else [symbol]  # a coin, or else a crypto fund
    reached = False
    for i in ids:
        info = fetch(i)
        reached = reached or bool(info)
        if _clean(info) and not far_off(_quote(info), price):
            return _clean(info)
    return "" if reached else None


def look_up(holdings: pd.DataFrame, symbols: list[str], fetch=_yahoo_info, today: date | None = None) -> int:
    """Look up and save the names of `symbols`. Returns how many were found."""
    known = _tickers(holdings)
    if not symbols:
        return 0
    with ThreadPoolExecutor(8) as pool:  # one request each: a few at a time, so 30 tickers take seconds
        found = list(pool.map(lambda s: _look_up(s, known[s][1], known[s][2], fetch), symbols))
    new = {known[s][0]: [n, f"{today or date.today()}"] for s, n in zip(symbols, found) if n is not None}
    if new:
        db.set_setting("ticker_names", json.dumps({**_saved(), **new}))
    return sum(bool(n) for n in found)
