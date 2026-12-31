"""Value over time for the days the app wasn't opened, from Yahoo Finance's past prices."""
from __future__ import annotations

import json
from datetime import date, timedelta

from . import db
from .classify import far_off, likely_coins, yf_setup
from .prices import _remembered_ids, pick_price, yahoo_candidates

MOST_DAYS = 366
TRIES = 3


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


def waiting() -> list[dict]:
    """Missed days that couldn't be filled in yet, with the holdings as they were then: Yahoo sometimes leaves a ticker out."""
    try:
        return list(json.loads(db.get_setting("missed_days", "") or "[]"))
    except (ValueError, TypeError):
        return []


def _as_they_are(days: list[str]) -> dict | None:
    """The missed days with today's holdings, which are still those of the last saved day."""
    accounts, h = db.accounts_df(), db.holdings_df()
    if not days or accounts.empty or h.empty:
        return None
    remembered, likely = _remembered_ids(), likely_coins(h)
    group, saved = dict(zip(h["symbol"], h["group"])), h.groupby("symbol")["price"].median().dropna()
    return dict(days=days, tries=0,
                tickers={s: [float(p), ([f"{s}-USD"] if s in likely else []) + ([remembered[s]] if s in remembered else yahoo_candidates(s, group.get(s)))]
                         for s, p in saved.items() if p > 0},
                holdings=[[int(a), s, float(n), float(p) if p > 0 else 0.0] for a, s, n, p in zip(h["account_id"], h["symbol"], h["shares"], h["price"])],
                accounts=[[int(a.id), a.name, float(a.cash or 0)] for a in accounts.itertuples()])


def fill(today: date | None = None, fetch=_past_closes) -> int:
    """Save the missed days' values, and return how many. Call it before an import, while the holdings are still those of the
    last saved day. When a ticker gets no past prices, the days wait and are tried again at the next start; after TRIES
    of them it keeps its price, as Yahoo may not have it at all."""
    new, left, n = _as_they_are(missed_days(today)), [], 0
    gaps = waiting()
    if new and all(g["days"] != new["days"] for g in gaps):
        gaps.append(new)
    oldest = f"{(today or date.today()) - timedelta(days=MOST_DAYS)}"
    for g in gaps:
        done = _fill_gap(g, fetch)
        n += done
        if not done and g["days"][0] >= oldest:
            left.append(g)
    db.set_setting("missed_days", json.dumps(left[-5:]) if left else "")
    return n


def _fill_gap(gap: dict, fetch) -> int:
    days, tickers = gap["days"], gap["tickers"]
    last = f"{date.fromisoformat(days[0]) - timedelta(days=1)}"
    start, end = f"{date.fromisoformat(last) - timedelta(days=7)}", f"{date.fromisoformat(days[-1]) + timedelta(days=1)}"
    past = fetch(sorted({i for _, ids in tickers.values() for i in ids}), start, end)

    def at(i: str, day: str) -> float | None:
        known = [d for d in past.get(i, {}) if d <= day]
        return past[i][max(known)] if known else None

    def lacking() -> list[str]:
        return [s for s, (_, ids) in tickers.items() if not any(at(i, last) for i in ids)]

    if past:
        for s in lacking():  # ask again, one at a time
            for i in tickers[s][1]:
                past.update({k: v for k, v in fetch([i], start, end).items() if v})
    if len(lacking()) == len(tickers):  # no answer at all, such as without internet
        return 0
    if lacking():
        gap["tries"] += 1
        if gap["tries"] < TRIES:
            return 0

    prices: dict[str, dict[str, float]] = {}
    for s, (was, ids) in tickers.items():
        then = {i: p for i in ids if (p := at(i, last))}
        base = pick_price(then, ids, was)
        if not base or far_off(base, was):
            continue
        i = next(k for k in ids if then.get(k) == base)
        # Yahoo adjusts past prices for later splits, and the shares here are from before one: then only the change counts
        scale = 1.0 if 2 / 3 < base / was < 1.5 else was / base
        prices[s] = {d: at(i, d) * scale for d in days}
    saved = set(db.history_df()["day"].astype(str).str[:10])
    for d in [d for d in days if d not in saved]:
        worth: dict[int, float] = {}
        for a, s, shares, price in gap["holdings"]:
            worth[a] = worth.get(a, 0.0) + shares * prices.get(s, {}).get(d, price)
        db.save_history_day(d, [dict(id=a, name=name, invested=round(worth.get(a, 0.0), 2), cash=round(cash, 2)) for a, name, cash in gap["accounts"]])
    return len(days)
