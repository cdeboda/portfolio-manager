"""Totals for the Overview tab: what every account holds, and which accounts have drifted out of band."""
from __future__ import annotations

import math

import pandas as pd

from .rebalance import allocation_table


def _num(x) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(x) else x


def account_summary(accounts: pd.DataFrame, holdings: pd.DataFrame) -> dict:
    """Every account (rebalanced or not): value = holdings + uninvested cash, and its share of the total.

    Holdings without a price count as 0. Returns {"rows": [...], "total", "cash", "invested"}; rows are
    sorted by value, largest first (ties by name).
    """
    rows = []
    for a in accounts.itertuples():
        h = holdings[holdings["account_id"] == a.id] if len(holdings) else holdings
        invested = sum(_num(v) for v in h["value"]) if len(h) else 0.0
        cash = _num(getattr(a, "cash", 0))
        rows.append(dict(id=int(a.id), name=str(a.name), excluded=bool(a.excluded), invested=invested, cash=cash,
                         value=invested + cash, symbols=list(dict.fromkeys(h["symbol"])) if len(h) else []))
    total = sum(r["value"] for r in rows)
    cash = sum(r["cash"] for r in rows)
    for r in rows:
        r["pct"] = r["value"] / total * 100 if total > 0 else 0.0
    rows.sort(key=lambda r: (-r["value"], r["name"].lower()))
    return dict(rows=rows, total=total, cash=cash, invested=total - cash)


def out_of_band_accounts(items, threshold: float) -> list[str]:
    """Names of accounts with targets where any line is out of band. `items` is (name, current, targets)."""
    out = []
    for name, cur, tg in items:
        if not tg or cur is None or float(cur.sum()) <= 0:
            continue
        if bool(allocation_table(cur, tg, threshold)["Out of band"].any()):
            out.append(name)
    return out


def goal_state(gp: dict, goal_date, today: pd.Timestamp | None = None) -> str:
    """Which note a savings goal gets: monthly, reached, due_this_month, passed or no_date."""
    today = today or pd.Timestamp.today().normalize()
    if gp.get("per_month"):
        return "monthly"
    if gp.get("remaining") == 0:
        return "reached"
    has_date = goal_date is not None and not pd.isna(goal_date) and bool(str(goal_date).strip())
    if has_date and gp.get("months_left") is not None:
        return "passed" if pd.Timestamp(goal_date) < today else "due_this_month"
    return "no_date"


def snapshot_rows(summ: dict) -> list[dict]:
    """The rows to save for today from account_summary(): every account, rounded to the cent."""
    return [dict(id=r["id"], name=r["name"], invested=round(r["invested"], 2), cash=round(r["cash"], 2))
            for r in summ["rows"]]


def history_changed(saved_today: pd.DataFrame, rows: list[dict]) -> bool:
    """True when today's saved rows differ from `rows` (so a rerun with nothing new writes nothing)."""
    have = {(int(r.account_id), round(float(r.invested), 2), round(float(r.cash), 2)) for r in saved_today.itertuples()}
    want = {(r["id"], r["invested"], r["cash"]) for r in rows}
    return have != want


RANGES = {"1W": pd.DateOffset(weeks=1), "1M": pd.DateOffset(months=1), "3M": pd.DateOffset(months=3), "1Y": pd.DateOffset(years=1), "All": None}


def change_text(now: float, before: float) -> str:
    """The change from `before` to `now`, e.g. "+$120.50 (+0.1%)". No percentage when `before` is 0."""
    ch = round(float(now) - float(before), 2)
    sign = "+" if ch > 0 else "−" if ch < 0 else ""
    p = abs(ch / before) * 100 if before else 0
    pct = f" ({sign}{p:.{2 if 0 < p < 0.1 else 1}f}%)" if before else ""  # a small change shows as 0.02%, not 0.0%
    return f"{sign}${abs(ch):,.2f}{pct}"


def total_series(history: pd.DataFrame, rng: str = "All", today: pd.Timestamp | None = None,
                 account_id: int | None = None) -> pd.DataFrame:
    """Total value per day (every account, or just `account_id`), as columns day (Timestamp) and total, in the range."""
    if history is not None and account_id is not None:
        history = history[history["account_id"] == account_id]
    if history is None or not len(history):
        return pd.DataFrame({"day": pd.Series(dtype="datetime64[ns]"), "total": pd.Series(dtype=float)})
    h = history.assign(v=history["invested"].fillna(0) + history["cash"].fillna(0))
    s = h.groupby("day", as_index=False)["v"].sum().rename(columns={"v": "total"})
    s["day"] = pd.to_datetime(s["day"])
    off = RANGES.get(rng)
    if off is not None:
        today = today or pd.Timestamp.today().normalize()
        s = s[s["day"] >= today - off]
    return s.sort_values("day").reset_index(drop=True)
