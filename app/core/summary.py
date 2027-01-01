"""Totals for the Overview tab: what every account holds, and which accounts have drifted out of band."""
from __future__ import annotations

import math
from decimal import Decimal

import pandas as pd

from .classify import share_class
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


RANGES = {"1W": pd.DateOffset(weeks=1), "1M": pd.DateOffset(months=1), "3M": pd.DateOffset(months=3), "YTD": "year", "1Y": pd.DateOffset(years=1), "All": None}


def range_start(rng: str, today: pd.Timestamp | None = None) -> pd.Timestamp | None:
    """The first day of a range, or None for all of it. Year to date starts at the last day of the year before, whose value it's compared with."""
    today, off = today or pd.Timestamp.today().normalize(), RANGES.get(rng)
    if off is None:
        return None
    return pd.Timestamp(today.year - 1, 12, 31) if isinstance(off, str) else today - off


def days_in_range(days: list[str], rng: str, today: pd.Timestamp | None = None) -> list[str]:
    """The saved days (YYYY-MM-DD, oldest first) in a range. Year to date starts at the last one of the year before, also when
    Dec 31 itself wasn't saved, or the change before the first day saved this year would be missing."""
    first = range_start(rng, today)
    if first is None:
        return days
    start = f"{first:%Y-%m-%d}"
    if RANGES[rng] == "year":
        start = max((d for d in days if d <= start), default=start)
    return [d for d in days if d >= start]


def new_target_problem(tickers: pd.Series, targets: pd.Series, known: list[str]) -> str | None:
    """Why the ticker targets table can't be saved yet because of a row being added, or None.

    `known` are the tickers already listed. A new ticker without a target isn't kept, so saving would drop its row.
    """
    t = tickers.fillna("").astype(str).str.strip().str.upper()
    if t.eq("").any():
        return "give the new row a ticker."
    if t.duplicated().any():
        return f"{t[t.duplicated()].iloc[0]} is in the table twice. Remove one of the rows."
    cls = t.map(share_class)
    for s, c in zip(t, cls):  # BRK-B typed below BRK.B
        if s not in known and (cls == c).sum() > 1:
            other = next(x for x, k in zip(t, cls) if k == c and x != s)
            return f"{s} is already in the table as {other}. Set the target there and remove the {s} row."
    empty = t[~t.isin(known) & ~(targets.fillna(0) > 0)]
    return f"give {empty.iloc[0]} a target." if len(empty) else None


def change_text(now: float, before: float, ret: float | None = None) -> str:
    """The change from `before` to `now`, e.g. "+$120.50 (+0.1%)". No percentage when `before` is 0.

    `ret` is the return to show as the percentage, when it isn't simply the change (0.05 is 5%)."""
    ch = round(float(now) - float(before), 2)
    sign = "+" if ch > 0 else "−" if ch < 0 else ""
    if ret is not None:
        return f"{sign}${abs(ch):,.2f} ({'+' if ret > 0 else '−' if ret < 0 else ''}{_percent(abs(ret) * 100)})"
    p = abs(ch / before) * 100 if before else 0
    if 0 < p < 0.01:
        pct = " (<0.01%)"
    else:
        pct = f" ({sign}{p:.{2 if 0 < p < 0.1 else 1}f}%)" if before else ""  # a small change shows as 0.02%, not 0.0%
    return f"{sign}${abs(ch):,.2f}{pct}"


def _percent(p: float) -> str:
    return "<0.01%" if 0 < p < 0.01 else f"{p:.{2 if 0 < p < 0.1 else 1}f}%"  # a small change shows as 0.02%, not 0.0%


def chained(rets) -> float:
    """Several days' returns as one."""
    out = 1.0
    for r in rets:
        out *= 1 + r
    return out - 1


def hover_lines(s: pd.DataFrame) -> pd.DataFrame:
    """total_series data with the texts that Value over time shows for each day.

    Every day but the first shows its change from the last saved day and since the first one. The last saved day
    is named when it isn't the day before (the app only saves on days it's open). With a `ret` column (the view
    without deposits and withdrawals) the percentages are those returns.
    """
    def name(d: pd.Timestamp, year: int) -> str:
        return f"{d:%b} {d.day}" + (f", {d.year}" if d.year != year else "")

    days, totals = list(s["day"]), list(s["total"].astype(float))
    pairs = list(zip(days, days[1:]))
    rets = list(s["ret"]) if "ret" in s else None
    return s.assign(
        date=[f"{d:%b} {d.day}, {d.year}" for d in days],
        value=[f"{'−' if v < 0 else ''}${abs(v):,.2f}" for v in totals],
        label=[""] + ["From previous day" if (b - a).days == 1 else f"From {name(a, b.year)}" for a, b in pairs],
        prev=[""] + [change_text(b, a, rets and rets[i]) for i, (a, b) in enumerate(zip(totals, totals[1:]), 1)],
        since_label=[""] + [f"Since {name(days[0], days[-1].year)}"] * len(pairs),
        since=[""] + [change_text(v, totals[0], rets and chained(rets[:i + 1])) for i, v in enumerate(totals[1:], 1)])


def number_places(s: pd.DataFrame, gap: int = 36) -> tuple[list[tuple[int, int]], int]:
    """Where the three texts of hover_lines go above Value over time: (left, width) of each in pixels, and the width of all three.
    Wide enough for the longest text of any day, so they stay in place while hovering."""
    def width(label: str, value: str, size: float) -> int:
        return math.ceil(max(6.4 * s[label].str.len().max(), size * s[value].str.len().max()))

    places, at = [], 0
    for w in (width("date", "value", 10), width("label", "prev", 8.2), width("since_label", "since", 8.2)):
        places.append((at, w))
        at += w + gap
    return places, at - gap


def total_series(history: pd.DataFrame, rng: str = "All", today: pd.Timestamp | None = None,
                 account_id: int | None = None) -> pd.DataFrame:
    """Total value per day (every account, or just `account_id`), as columns day (Timestamp) and total, in the range."""
    if history is not None and account_id is not None:
        history = history[history["account_id"] == account_id]
    if history is None or not len(history):
        return pd.DataFrame({"day": pd.Series(dtype="datetime64[ns]"), "total": pd.Series(dtype=float)})
    h = history.assign(v=history["invested"].fillna(0) + history["cash"].fillna(0))
    s = h.groupby("day", as_index=False)["v"].sum().rename(columns={"v": "total"})
    s = s[s["day"].isin(days_in_range(sorted(s["day"]), rng, today))]
    return s.assign(day=pd.to_datetime(s["day"])).sort_values("day").reset_index(drop=True)


def price_text(x: float) -> str:
    """A price like "$1,234.50". Under $1 it has the decimals it needs for four digits, like "$0.004512"."""
    x = float(x)
    if not 0 < abs(x) < 1:
        return f"${x:,.2f}"
    decimals = min(3 - math.floor(math.log10(abs(x))), 12)
    whole, _, cents = f"{x:.{decimals}f}".partition(".")
    return f"${whole}.{cents.rstrip('0').ljust(2, '0')}"


PRICE_TYPED = r"^(\$?(\d[\d,]*\.?\d*|\.\d+))?$"  # what can be typed in a price shown as text


def typed_prices(edited: pd.Series, before: pd.Series, text_of=price_text) -> pd.Series:
    """The numbers in a column of price_text (or `text_of`) texts that was edited. One that still has its text from `before` (the numbers
    it was made from, with the same index) keeps its exact number, as the text can leave digits out."""
    def number(i, text) -> float | None:
        if text is None or pd.isna(text) or not str(text).strip(" $,"):
            return None
        if i in before.index and pd.notna(before[i]) and text == text_of(before[i]):
            return float(before[i])
        return float(str(text).replace("$", "").replace(",", ""))

    return pd.Series([number(i, x) for i, x in edited.items()], index=edited.index, dtype=float)


def shares_text(x: float, whole_shares: bool = False) -> str:
    """A share count with 4 decimals, or more when it has them, as a coin's can. None for a whole one with `whole_shares`."""
    if whole_shares and x == round(x):
        return f"{x:,.0f}"
    whole, _, rest = f"{x:,.10f}".partition(".")
    return f"{whole}.{rest.rstrip('0').ljust(4, '0')}"


def tiny_shares(shares: pd.Series) -> bool:
    """Whether a number column would show one of these counts like 3.9e-7."""
    x = shares.astype(float)
    return bool(((x > 0) & (x < 1e-6)).any())


def count_text(x: float) -> str:
    """A share count written out, like 0.00000039 or 12.5."""
    return f"{Decimal(f'{float(x):.12g}'):f}"


def price_width(*prices: pd.Series) -> int | None:
    """The width for a price column with long ones, like $123,456.78 or $0.00001234: a narrow window would cut them off."""
    longest = max((len(price_text(x)) for s in prices for x in s.dropna()), default=0)
    return 8 * longest + 24 if longest > 8 else None


def shares_width(shares: pd.Series) -> int | None:
    """The Shares column's width when a count is long, like 250123.4567: the table sizes a column without its one wide value, which would cut it off."""
    longest = max((len(f"{x:.12g}") for x in shares.dropna()), default=0)
    return max(100, 8 * longest + 20) if longest > 7 else None


def small_prices(holdings: pd.DataFrame) -> bool:
    """Whether a price or average cost here doesn't fit in dollars and cents, like $0.0045."""
    x = pd.concat([holdings["price"], holdings["avg_cost"]]).astype(float)
    x = x[(x > 0) & (x < 1)]
    return bool(((x * 100 - (x * 100).round()).abs() > 1e-6).any())


def combine_holdings(holdings: pd.DataFrame) -> pd.DataFrame:
    """The holdings of several accounts, one row per ticker: symbol, shares, price, avg_cost, value and accounts (their names).

    The average cost is weighted by shares, and blank when one of the accounts doesn't have it. The price is blank when one has none."""
    rows = []
    for _, g in holdings.groupby(holdings["symbol"].map(share_class), sort=False):  # BRK.B and BRK-B are one
        sym = g["symbol"].iloc[0]
        n, value = float(g["shares"].sum()), float(g["value"].fillna(0).sum())
        priced, known = (g["price"].fillna(0) > 0).all(), g["avg_cost"].notna().all()
        rows.append((sym, n, value / n if priced and n else None, float((g["shares"] * g["avg_cost"]).sum()) / n if known and n else None,
                     value, ", ".join(dict.fromkeys(g["account"]))))
    out = pd.DataFrame(rows, columns=["symbol", "shares", "price", "avg_cost", "value", "accounts"])
    return out.astype({"shares": float, "price": float, "avg_cost": float, "value": float})


def as_held(by_ticker: dict[str, float | dict], held) -> dict:
    """Amounts by ticker (activity.dividends() or sold()) under the spelling of the tickers in `held`: what BRK-B paid
    belongs to a holding written BRK.B. Two spellings add up."""
    name, out = {share_class(s): s for s in held}, {}
    for s, x in by_ticker.items():
        s = s if s in held else name.get(share_class(s), s)
        if s in out:
            x = {k: out[s][k] + v for k, v in x.items()} if isinstance(x, dict) else out[s] + x
        out[s] = x
    return out


def _return_text(gain: float, paid: float) -> str:
    def sign(x: float) -> str:
        return "+" if x > 0 else "−" if x < 0 else ""

    dollars, part = round(gain, 2), round(gain / paid, 3) if paid > 0 else 0  # the percent from the exact gain: cents are a lot of a tiny holding
    return f"{sign(dollars)}${abs(dollars):,.2f}" + (f" ({sign(part)}{abs(part):.1%})" if paid > 0 else "")


def signed(x: float) -> str:
    """A gain or loss like "+$1,234.50"."""
    return _return_text(x, 0)


def _has_return(holdings: pd.DataFrame) -> pd.Series:
    return holdings["shares"].notna() & (holdings["price"] > 0) & holdings["avg_cost"].notna()


def total_return(holdings: pd.DataFrame, dividends: dict[str, float] | None = None, sold: dict[str, dict] | None = None) -> pd.DataFrame:
    """Each holding's gain on what was paid, plus its recorded `dividends` and the realized gain of shares already sold
    (`sold`, from activity.sold()): columns gain (dollars) and pct (of what was paid, sold shares included), to sort by,
    gain_text and pct_text, like "+$1,234.50" and "+12.3%", and realized. Blank without a price or an average cost.
    A reinvested dividend is already in the average cost, so adding it here counts it once."""
    div, sold, rows = dividends or {}, sold or {}, []
    for sym, n, price, cost, ok in zip(holdings["symbol"], holdings["shares"], holdings["price"], holdings["avg_cost"], _has_return(holdings)):
        s = sold.get(sym, NOT_SOLD)
        gain, paid = (n * (price - cost) + div.get(sym, 0.0) + s["gain"], n * cost + s["cost"]) if ok else (None, 0)
        dollars, _, pct = _return_text(gain, paid).partition(" ") if ok else ("", "", "")
        rows.append((None if gain is None else round(gain, 2), gain / paid if paid > 0 else None, dollars, pct.strip("()"), s["gain"]))
    out = pd.DataFrame(rows, columns=["gain", "pct", "gain_text", "pct_text", "realized"], index=holdings.index)
    return out.astype({"gain": float, "pct": float, "realized": float})


NOT_SOLD = dict(gain=0.0, cost=0.0, unknown=0)
HOLDING_SORTS = {"Value": "value", "Symbol": "symbol", "Name": "name", "Shares": "shares", "Price": "price", "Avg cost": "avg_cost",
                 "Dividends": "dividends", "Realized": "realized", "Total return": "gain", "Return %": "pct"}


def sort_holdings(h: pd.DataFrame, by: str = "Value", largest_first: bool = True) -> pd.DataFrame:
    """Sort by one of HOLDING_SORTS. Rows without that number or name go last either way; equal ones have the biggest value first."""
    h = h.assign(_v=h["value"].fillna(0)).sort_values("_v", ascending=False, kind="stable")
    h["_v"] = h["name"].str.lower().where(h["name"] != "") if by == "Name" else h[HOLDING_SORTS[by]]
    return h.sort_values("_v", ascending=not largest_first, kind="stable", na_position="last").drop(columns="_v")


def matches_filter(text: str, *columns: pd.Series) -> pd.Series:
    """Which rows have every word of `text` somewhere in `columns` (any capitalization). All of them for an empty text."""
    words = text.lower().split()
    found = [" ".join(str(x) for x in row if x is not None and pd.notna(x)).lower() for row in zip(*columns)]
    return pd.Series([all(w in x for w in words) for x in found], index=columns[0].index, dtype=bool)


def account_return(holdings: pd.DataFrame, dividends: dict[str, float] | None = None, sold: dict[str, dict] | None = None) -> dict:
    """The account's total return: text; left_out, the tickers not in it (no price or average cost); dividends and
    realized, the parts of it that came from those; closed, the tickers in it that were sold completely; and unknown,
    the tickers with a sell that doesn't say its realized gain."""
    div, sold = dividends or {}, sold or {}
    ok = _has_return(holdings)
    h = holdings[ok]
    closed = sorted(s for s, x in sold.items() if s not in set(holdings["symbol"]) and (x["cost"] or x["gain"]))
    counted = [*h["symbol"], *closed]
    divs = sum(div.get(x, 0.0) for x in counted)
    realized = sum(sold.get(x, NOT_SOLD)["gain"] for x in counted)
    held = float((h["shares"] * h["avg_cost"]).sum())
    gain = float((h["shares"] * h["price"]).sum()) - held + divs + realized
    return dict(text=_return_text(gain, held + sum(sold.get(x, NOT_SOLD)["cost"] for x in counted)) if counted else "",
                left_out=list(holdings.loc[~ok, "symbol"]), dividends=divs, realized=realized, closed=closed,
                unknown=sorted(s for s, x in sold.items() if x["unknown"]))
