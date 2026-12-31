"""Value over time for the days the app wasn't opened, from Yahoo Finance's past prices."""
from __future__ import annotations

from datetime import date, timedelta

from . import db
from .classify import far_off, likely_coins, yf_setup
from .prices import _remembered_ids, pick_price, yahoo_candidates

MOST_DAYS = 366


def missed_days(today: date | None = None) -> list[str]:
    """The days between the last saved one and today. None when an account changed since, as its shares then aren't known."""
    today = today or date.today()
    with db.connect() as c:
        last = c.execute("SELECT MAX(day) AS d FROM value_history WHERE day < ?", (f"{today}",)).fetchone()["d"]
        if not last or c.execute("SELECT 1 FROM value_history WHERE day = ?", (f"{today}",)).fetchone() \
                or c.execute("SELECT 1 FROM account_updates WHERE day > ? LIMIT 1", (last,)).fetchone():
            return []
    first = date.fromisoformat(last)
    n = (today - first).days - 1
    return [f"{first + timedelta(days=i)}" for i in range(1, n + 1)] if n <= MOST_DAYS else []


def _past_closes(ids: list[str], start: str, end: str) -> dict[str, dict[str, float]]:
    """{Yahoo id: {day: close}} from `start` up to, not including, `end`."""
    yf = yf_setup()
    if yf is None:
        return {}
    try:
        data = yf.download(ids, start=start, end=end, interval="1d", progress=False, auto_adjust=False, threads=True)
        close = data["Close"]
        close = close.to_frame(ids[0]) if close.ndim == 1 else close
        return {str(k): {f"{d:%Y-%m-%d}": float(v) for d, v in s.dropna().items() if v > 0} for k, s in close.items()}
    except Exception:  # noqa: BLE001
        return {}


def fill(today: date | None = None, fetch=_past_closes) -> int:
    """Save the missed days' values, and return how many. Call it before an import, while the holdings are still those of the
    last saved day. A ticker Yahoo has no past prices for keeps its price; when it has none at all, nothing is saved."""
    days = missed_days(today)
    accounts, h = db.accounts_df(), db.holdings_df()
    if not days or accounts.empty or h.empty:
        return 0
    last = f"{date.fromisoformat(days[0]) - timedelta(days=1)}"
    remembered, likely = _remembered_ids(), likely_coins(h)
    group, saved = dict(zip(h["symbol"], h["group"])), h.groupby("symbol")["price"].median().to_dict()
    ids = {s: ([f"{s}-USD"] if s in likely else []) + ([remembered[s]] if s in remembered else yahoo_candidates(s, group.get(s))) for s in saved}
    past = fetch(sorted({i for x in ids.values() for i in x}), f"{date.fromisoformat(last) - timedelta(days=7)}",
                 f"{date.fromisoformat(days[-1]) + timedelta(days=1)}")

    def at(i: str, day: str) -> float | None:
        known = [d for d in past.get(i, {}) if d <= day]
        return past[i][max(known)] if known else None

    prices: dict[str, dict[str, float]] = {}
    for s, was in saved.items():
        then = {i: p for i in ids[s] if (p := at(i, last))}
        base = pick_price(then, ids[s], was)
        if not base or not was or far_off(base, was):
            continue
        i = next(k for k in ids[s] if then.get(k) == base)
        # Yahoo adjusts past prices for later splits, and the shares here are from before one: then only the change counts
        scale = 1.0 if 2 / 3 < base / was < 1.5 else was / base
        prices[s] = {d: at(i, d) * scale for d in days}
    if not prices:
        return 0
    for d in days:
        worth = (h["shares"] * [prices.get(s, {}).get(d, float(p or 0)) for s, p in zip(h["symbol"], h["price"].fillna(0))]).groupby(h["account_id"]).sum()
        db.save_history_day(d, [dict(id=int(a.id), name=a.name, invested=round(float(worth.get(a.id, 0.0)), 2), cash=round(float(a.cash or 0), 2))
                                for a in accounts.itertuples()])
    return len(days)
