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
