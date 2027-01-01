"""Sector look-through (view only).

Stocks count 100% toward their sector. Funds are split by their own sector weights (and their
stock / bond / cash mix). Holdings grouped as Bonds, Cash Equivalents, Crypto or Commodities are
their own rows. Data comes from Yahoo Finance and is saved in the database, refreshed on demand.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd

from . import db
from .classify import is_coin, yahoo_ids, yf_setup

SECTOR_NAMES = {
    # Yahoo fund sector keys
    "technology": "Technology", "financial_services": "Financials", "healthcare": "Health Care",
    "consumer_cyclical": "Consumer Cyclical", "communication_services": "Communication Services",
    "industrials": "Industrials", "consumer_defensive": "Consumer Defensive", "energy": "Energy",
    "utilities": "Utilities", "realestate": "Real Estate", "basic_materials": "Basic Materials",
    # Yahoo stock sector names
    "Technology": "Technology", "Financial Services": "Financials", "Healthcare": "Health Care",
    "Consumer Cyclical": "Consumer Cyclical", "Communication Services": "Communication Services",
    "Industrials": "Industrials", "Consumer Defensive": "Consumer Defensive", "Energy": "Energy",
    "Utilities": "Utilities", "Real Estate": "Real Estate", "Basic Materials": "Basic Materials",
}
NON_STOCK_GROUPS = ("Bonds", "Cash Equivalents", "Crypto", "Commodities")
UNKNOWN = "Unknown"

SCHEMA = """CREATE TABLE IF NOT EXISTS sector_data (
    symbol     TEXT PRIMARY KEY,
    weights    TEXT NOT NULL,      -- JSON {bucket: fraction}; empty {} = Yahoo had nothing
    updated_at TEXT NOT NULL
)"""


def _ensure_table() -> None:
    with db.connect() as c:
        c.execute(SCHEMA)


def load_weights() -> dict[str, dict[str, float]]:
    _ensure_table()
    with db.connect() as c:
        rows = c.execute("SELECT symbol, weights FROM sector_data").fetchall()
    return {r["symbol"]: json.loads(r["weights"]) for r in rows}


def updated() -> dict[str, str]:
    """{ticker: when its sector data was saved}"""
    _ensure_table()
    with db.connect() as c:
        return {r["symbol"]: r["updated_at"] for r in c.execute("SELECT symbol, updated_at FROM sector_data")}


def last_updated(symbols: list[str]) -> str | None:
    """How old the data of these tickers is: the oldest one's date, as each is looked up on its own. None without any."""
    have = updated()
    return min((have[s] for s in symbols if s in have), default=None)


def stale(symbols: list[str], days: int, now: datetime | None = None) -> list[str]:
    """The ones of these tickers whose saved data is more than `days` days old. 0 is never."""
    have, now = updated(), now or datetime.now()
    return [s for s in symbols if days > 0 and s in have and (now - datetime.fromisoformat(have[s])).total_seconds() > days * 86400]


def save_weights(symbol: str, weights: dict[str, float]) -> None:
    _ensure_table()
    with db.connect() as c:
        c.execute(
            "INSERT INTO sector_data(symbol, weights, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(symbol) DO UPDATE SET weights = excluded.weights, updated_at = excluded.updated_at",
            (symbol, json.dumps(weights), datetime.now().isoformat(timespec="minutes")),
        )


def weights_from_yahoo(info: dict, sector_weightings: dict | None, asset_classes: dict | None) -> dict[str, float]:
    """Turn Yahoo's data for one ticker into {bucket: fraction}."""
    qt = (info.get("quoteType") or "").upper()
    if qt == "EQUITY":
        s = SECTOR_NAMES.get(info.get("sector") or "")
        return {s: 1.0} if s else {}
    out: dict[str, float] = {}
    ac = asset_classes or {}
    stock = float(ac.get("stockPosition", 1.0 if sector_weightings else 0.0) or 0.0)
    bond = float(ac.get("bondPosition", 0.0) or 0.0)
    cash = float(ac.get("cashPosition", 0.0) or 0.0)
    other = sum(float(ac.get(k, 0.0) or 0.0) for k in ("preferredPosition", "convertiblePosition", "otherPosition"))
    sw = {SECTOR_NAMES.get(k, k): float(v) for k, v in (sector_weightings or {}).items() if v}
    sw_total = sum(sw.values())
    if sw_total > 0 and stock > 0:
        for k, v in sw.items():
            out[k] = out.get(k, 0.0) + stock * v / sw_total
    elif stock > 0:
        out[UNKNOWN] = stock
    if bond > 0:
        out["Bonds"] = out.get("Bonds", 0.0) + bond
    if cash > 0:
        out["Cash Equivalents"] = out.get("Cash Equivalents", 0.0) + cash
    if other > 0:
        out["Other"] = out.get("Other", 0.0) + other
    total = sum(out.values())
    return {k: v / total for k, v in out.items()} if total > 0 else {}


def _fetch_yahoo(yf, symbol: str) -> dict[str, float] | None:
    t, info = None, {}
    for i in yahoo_ids(symbol):
        try:
            t = yf.Ticker(i)
            info = t.info or {}
        except Exception:  # noqa: BLE001
            info = {}
        if info.get("quoteType"):
            break
    if not info.get("quoteType"):  # Yahoo sent nothing useful (often rate limiting): try again later
        return None
    sw = ac = None
    if (info.get("quoteType") or "").upper() in ("ETF", "MUTUALFUND"):
        try:
            fd = t.funds_data
            sw = fd.sector_weightings
            ac = fd.asset_classes
        except Exception:  # noqa: BLE001
            return None  # fund details didn't load: don't save "no data", try again later
    return weights_from_yahoo(info, sw, ac)


def refresh(symbols: list[str], fetch=None) -> dict:
    """Fetch and save sector data. Returns {'updated', 'total', 'missing', 'error'}.

    An answer without sectors doesn't replace saved ones: the ticker keeps its data and its date, and is asked again later."""
    if fetch is None:
        yf = yf_setup()
        if yf is None:
            return {"updated": 0, "total": len(symbols), "missing": symbols,
                    "error": "The Yahoo Finance library is missing. Download the full app zip again to get it."}
        fetch = lambda s: _fetch_yahoo(yf, s)  # noqa: E731
    saved = load_weights()
    updated, missing = 0, []
    with ThreadPoolExecutor(8) as pool:  # one or two requests each: a few at a time
        found = list(pool.map(fetch, symbols))
    for s, w in zip(symbols, found):
        if w is None:  # offline / error: keep whatever was saved before
            missing.append(s)
            continue
        had = saved.get(s)
        if (not w or UNKNOWN in w) and had and UNKNOWN not in had:
            missing.append(s)
            continue
        save_weights(s, w)
        updated += 1
        if not w:
            missing.append(s)
    err = None
    if symbols and all(w is None for w in found):
        err = "Couldn't get sector data from Yahoo Finance. Check your internet connection and try again."
    return {"updated": updated, "total": len(symbols), "missing": missing, "error": err}


def looked_up(holdings: pd.DataFrame) -> list[str]:
    """The tickers whose sectors come from Yahoo: not a bond, cash, crypto or commodity holding."""
    return sorted(set(holdings.loc[~holdings["group"].isin(NON_STOCK_GROUPS) & ~holdings["symbol"].map(is_coin), "symbol"]))


def symbols_needing_data(holdings: pd.DataFrame, include_empty: bool = False) -> list[str]:
    """Tickers that need Yahoo data (see looked_up) with nothing saved yet.

    With include_empty, also tickers Yahoo had no sector data for last time (they show as Unknown).
    """
    saved = load_weights()
    return sorted(s for s in looked_up(holdings) if s not in saved or (include_empty and not saved[s]))


def exposure(holdings: pd.DataFrame, weights: dict[str, dict[str, float]]) -> pd.DataFrame:
    """One row per (Sector, Symbol) with the dollars that holding puts in that sector."""
    rows = []
    for r in holdings.itertuples():
        if r.value <= 0:
            continue
        if r.group in NON_STOCK_GROUPS:
            rows.append((r.group, r.symbol, r.value))
            continue
        if is_coin(r.symbol):  # a coin that isn't in a group yet still counts as Crypto, never Unknown
            rows.append(("Crypto", r.symbol, r.value))
            continue
        w = weights.get(r.symbol) or {UNKNOWN: 1.0}
        for sector, frac in w.items():
            rows.append((sector, r.symbol, r.value * frac))
    df = pd.DataFrame(rows, columns=["Sector", "Symbol", "Value"])
    return df.groupby(["Sector", "Symbol"], as_index=False)["Value"].sum()


def summary(expo: pd.DataFrame, top_n: int = 3) -> pd.DataFrame:
    """Sector totals, % of the total, and the biggest contributors."""
    if expo.empty:
        return pd.DataFrame(columns=["Sector", "Value", "%", "Biggest contributors"])
    total = expo["Value"].sum()

    def top(g: pd.DataFrame) -> str:
        g = g.sort_values("Value", ascending=False)
        parts = [f"{s} {_k(v)}" for s, v in zip(g["Symbol"], g["Value"])][:top_n]
        more = len(g) - top_n
        return ", ".join(parts) + (f" +{more} more" if more > 0 else "")

    out = expo.groupby("Sector").agg(Value=("Value", "sum")).reset_index()
    out["%"] = out["Value"] / total * 100
    out["Biggest contributors"] = out["Sector"].map(lambda s: top(expo[expo["Sector"] == s]))
    return out.sort_values("Value", ascending=False).reset_index(drop=True)


def _k(v: float) -> str:
    return f"${v / 1000:,.1f}k" if v >= 1000 else f"${v:,.0f}"
