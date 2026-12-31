"""Price refresh from Yahoo Finance (read-only quotes). Records when prices were last updated."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from . import db
import json
import math

from .classify import BUILTIN, COINS, CRYPTO, far_off, likely_coins, yahoo_ids, yf_setup


def yahoo_candidates(symbol: str, group: str | None) -> list[str]:
    """Yahoo symbols to try for one holding. Coins are SYMBOL-USD on Yahoo; a bare SOL is a stock there."""
    s = symbol.upper()
    if s in COINS:
        ids = list(COINS[s][1])
        # BTC / ETH are also fund tickers: try both and keep the quote nearest your current price.
        return ids + ([s] if BUILTIN.get(s) == CRYPTO and s in ("BTC", "ETH") else [])
    if group == CRYPTO and "-" not in s:
        return [s, f"{s}-USD"]  # a crypto fund, or a coin we don't know: try both
    return yahoo_ids(s)


def pick_price(quotes: dict[str, float], candidates: list[str], current: float | None) -> float | None:
    found = [(c, quotes[c]) for c in candidates if quotes.get(c)]
    if not found:
        return None
    if len(found) > 1 and current and current > 0:
        return min(found, key=lambda cq: abs(math.log(cq[1] / current)))[1]
    return found[0][1]


def _fetch_last_price(yf, symbol: str, live: bool = False) -> float | None:
    """Single-ticker fallback using the quote summary. With `live`, never the previous close."""
    try:
        info = yf.Ticker(symbol).info or {}
    except Exception:  # noqa: BLE001
        return None
    for k in ("regularMarketPrice", "currentPrice", "navPrice", *([] if live else ["previousClose"])):
        v = info.get(k)
        if v:
            return float(v)
    return None


def market_holidays(year: int) -> set[date]:
    """The days the US stock market is closed all day, besides weekends. (One-off closings, as for a funeral, aren't known.)"""
    def nth(month: int, weekday: int, n: int) -> date:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    a, b, c = year % 19, year // 100, year % 100  # Easter, for Good Friday
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    out = {nth(1, 0, 3), nth(2, 0, 3), date(year, f // 31, f % 31 + 1) - timedelta(days=2), nth(6, 0, 1) - timedelta(days=7), nth(9, 0, 1), nth(11, 3, 4)}
    for day in (date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 12, 25)):
        if day.weekday() == 6:
            out.add(day + timedelta(days=1))
        elif day.weekday() < 5:
            out.add(day)
        elif day.month > 1:  # on a Saturday it's the Friday before, except New Year's Day
            out.add(day - timedelta(days=1))
    return out


def market_day(now=None) -> str:
    """The last day the US market has opened on, New York time."""
    import pandas as pd
    t = now or pd.Timestamp.now("America/New_York")
    if t.hour * 60 + t.minute < 9 * 60 + 30:
        t -= pd.Timedelta(days=1)
    while t.weekday() > 4 or t.date() in market_holidays(t.year):
        t -= pd.Timedelta(days=1)
    return f"{t:%Y-%m-%d}"


def _batch_last_close(yf, symbols: list[str], today: str | None = None) -> dict[str, float]:
    """Latest daily close for many tickers in one request. Yahoo's daily prices can lack the latest day, so a ticker whose
    last one is older than the last market day gets its live quote instead, if there is one."""
    import pandas as pd
    try:
        data = yf.download(symbols, period="5d", interval="1d", progress=False, auto_adjust=False, threads=True)
    except Exception:  # noqa: BLE001
        return {}
    if data is None or data.empty or "Close" not in data:
        return {}
    close = data["Close"]
    if isinstance(close, pd.Series):
        close = close.to_frame(symbols[0])
    last = close.ffill().iloc[-1]
    out = {str(k): float(v) for k, v in last.items() if pd.notna(v) and v > 0}
    today = today or market_day()
    old = [k for k in out if not k.endswith("-USD") and f"{close[k].last_valid_index():%Y-%m-%d}" < today]
    if old:
        with ThreadPoolExecutor(8) as pool:
            out.update({k: p for k, p in zip(old, pool.map(lambda k: _fetch_last_price(yf, k, live=True), old)) if p})
    return out


def _one_by_one(yf, stop_early: bool):
    """The lookup for tickers the batch had no price for. When it had none at all, Yahoo probably can't be reached: then the
    first few decide, instead of waiting for every ticker."""
    tried, found = 0, False

    def fetch(symbol: str) -> float | None:
        nonlocal tried, found
        if stop_early and not found and tried >= 3:
            return None
        tried += 1
        price = _fetch_last_price(yf, symbol)
        found = found or bool(price)
        return price
    return fetch


def refresh_prices(fetch=None) -> dict:
    """Update every held ticker's price. Returns {'updated', 'total', 'failed', 'error', 'kept', 'coins'}.

    A quote nowhere near the saved price is probably for something else with the same ticker: then the coin SYMBOL-USD is
    tried, and if that doesn't fit either the saved price is kept (`kept`). In an account that otherwise holds only crypto
    the coin is used whenever it fits. `coins` are tickers priced as a coin that way
    whose group isn't Crypto."""
    h = db.holdings_df()
    syms = sorted(set(h["symbol"]))
    group_of = dict(zip(h["symbol"], h["group"]))
    current = h.groupby("symbol")["price"].median().to_dict()
    cands = {s: yahoo_candidates(s, group_of.get(s)) for s in syms}
    # Coins with several possible Yahoo ids (e.g. SGB) are alternatives: try them in order and stop at the
    # first that has a price, starting with the one that worked last time. Others (BTC/ETH, unknown crypto)
    # are compared, so all of their ids are fetched.
    remembered = _remembered_ids()
    likely = likely_coins(h) & set(syms)
    alt = {s for s in syms if s.upper() in COINS and s.upper() not in ("BTC", "ETH") and len(cands[s]) > 1}
    for s in alt:
        if remembered.get(s) in cands[s]:
            cands[s] = [remembered[s]] + [c for c in cands[s] if c != remembered[s]]
    all_ids = sorted({c for s, cs in cands.items() for c in (cs[:1] if s in alt else cs)} | {f"{s}-USD" for s in likely})
    quotes: dict[str, float] = {}
    if fetch is None:
        yf = yf_setup()
        if yf is None:
            return {"updated": 0, "total": len(syms), "failed": syms, "kept": [], "coins": [],
                    "error": "The Yahoo Finance library is missing. Download the full app zip again to get it."}
        quotes = _batch_last_close(yf, all_ids) if all_ids else {}
        fetch = _one_by_one(yf, stop_early=not quotes)
    prices, kept, coins = {}, [], []
    for s in syms:
        for c in cands[s]:
            if s in alt and any(quotes.get(x) for x in cands[s]):
                break
            if c not in quotes:
                p = fetch(c)
                if p:
                    quotes[c] = p
        if s in alt:
            hit = next((c for c in cands[s] if quotes.get(c)), None)
            if hit and remembered.get(s) != hit:
                remembered[s] = hit
                db.set_setting("yahoo_ids", json.dumps(remembered))
        p = pick_price(quotes, cands[s], current.get(s))
        if s.upper() not in COINS and "-" not in s and (far_off(p, current.get(s)) or s in likely):
            coin = f"{s}-USD"
            q = quotes.get(coin) or (fetch(coin) if coin not in cands[s] else None)
            if q and current.get(s) and not far_off(q, current.get(s)):
                p = q
                if group_of.get(s) != CRYPTO:
                    coins.append(s)
            elif far_off(p, current.get(s)):
                kept.append(s)
                continue
        if p:
            prices[s] = p
    db.update_prices(prices)
    if prices:
        mark_prices_updated("Yahoo Finance")
    failed = [s for s in syms if s not in prices and s not in kept]
    err = None
    if syms and not prices and not kept:
        err = "Couldn't get any prices from Yahoo Finance. Check your internet connection and try again."
    return {"updated": len(prices), "total": len(syms), "failed": failed, "error": err, "kept": kept, "coins": coins}


def _remembered_ids() -> dict[str, str]:
    """Which Yahoo id last worked for each coin that has several, e.g. {"SGB": "SGB12186-USD"}."""
    try:
        return dict(json.loads(db.get_setting("yahoo_ids", "") or "{}"))
    except (ValueError, TypeError):
        return {}


def mark_prices_updated(source: str) -> None:
    db.set_setting("prices_updated_at", datetime.now().isoformat(timespec="minutes"))
    db.set_setting("prices_source", source)


def prices_as_of(short: bool = False) -> str:
    """'Prices as of Dec 24, 11:40 PM (Yahoo Finance)'. short=True leaves out the source (see prices_source())."""
    ts = db.get_setting("prices_updated_at")
    if not ts:
        return "Prices: from your last import or manual entry"
    t = datetime.fromisoformat(ts)
    when = f"{t:%b} {t.day}, {t.hour % 12 or 12}:{t:%M} {t:%p}"  # no %-d: it fails on Windows
    return f"Prices as of {when}" if short else f"Prices as of {when} ({prices_source()})"


def prices_source() -> str:
    return db.get_setting("prices_source", "unknown") or "unknown"
