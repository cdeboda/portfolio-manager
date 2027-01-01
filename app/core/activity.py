"""Activity: deposits, withdrawals, transfers, dividends, interest, buys, sells and fees, typed in or imported from a CSV.

Only money moved in or out (FLOWS) is left out of the graph's "without deposits and withdrawals" view; dividends and
interest are earnings, and fees a cost. Buys and sells are only a record: they never change the holdings, and a sell's
realized gain is never worked out here, as the app doesn't know which shares were sold. The app sees new money when an account is updated (an import or an edit), which can be days
after the money moved, so each flow counts from the first update that could include it: see counts_from()."""
from __future__ import annotations

import csv
import io
import json
import re
from bisect import bisect_left
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from . import db
from .classify import share_class
from .importer import is_transactions, normalize_last4, resolve_accounts, split_account
from .summary import days_in_range

TYPES = {"deposit": "Deposit", "withdrawal": "Withdrawal", "transfer_in": "Transfer in", "transfer_out": "Transfer out",
         "dividend": "Dividend", "interest": "Interest", "buy": "Buy", "sell": "Sell", "fee": "Fee"}
TRADES = ("buy", "sell")
SIGNED = ("dividend", "interest")  # can be negative, as a correction; for the others the type says which way it went
FLOWS = {"deposit": 1, "withdrawal": -1, "transfer_in": 1, "transfer_out": -1}
ON_ITS_WAY = 10   # days: how late an import can still bring money that was pending
REPEAT_DAYS = 10  # days: how far a deposit's date can move between two files, as a pending one can take a holiday week to settle
TRADE_DAYS = 5    # days: the same for a buy or sell, which settles sooner, and for a dividend, interest or a fee, which can come every week
COLUMNS = ["id", "day", "account_id", "type", "amount", "symbol", "note", "counts_day", "shares", "gain"]
TEMPLATE = ("date,account,last_4,type,symbol,shares,price,amount,realized_gain,note,id\n"
            "2026-01-05,Brokerage,1234,deposit,,,,500.00,,,\n"
            "2026-01-12,Brokerage,1234,dividend,VTI,,,12.40,,,\n"
            "2026-01-20,Brokerage,1234,transfer_out,,,,100.00,,To Roth IRA,\n"
            "2026-01-20,Roth IRA,5678,transfer_in,,,,100.00,,From Brokerage,\n"
            "2026-01-31,Roth IRA,5678,interest,,,,0.85,,,\n"
            "2026-02-03,Brokerage,1234,buy,VTI,2,300.00,600.00,,,\n"
            "2026-02-10,Brokerage,1234,sell,VTI,1,310.00,310.00,10.00,,\n"
            "2026-02-15,Brokerage,1234,fee,,,,5.00,,Subscription,\n"
            "2026-02-20,Brokerage,1234,deposit,LTC,10,80.00,,,From a hardware wallet,\n")


# ---------- reading and saving ----------
def any_entries() -> bool:
    with db.connect() as c:
        return c.execute("SELECT 1 FROM activity WHERE hidden = 0 LIMIT 1").fetchone() is not None


def entries(account_id: int | None = None) -> pd.DataFrame:
    """Saved activity, newest first, with the day each one counts from (`counts`, None while it waits)."""
    with db.connect() as c:
        df = pd.read_sql_query("SELECT * FROM activity WHERE hidden = 0" + (" AND account_id = ?" if account_id is not None else "")
                               + " ORDER BY day DESC, id DESC", c, params=() if account_id is None else (account_id,))
        updates = c.execute("SELECT account_id, day FROM account_updates ORDER BY day").fetchall()
    by_acct: dict[int, list[str]] = {}
    for r in updates:
        by_acct.setdefault(int(r["account_id"]), []).append(r["day"])
    since = db.get_setting("activity_since", "") or ""
    rows = df.to_dict("records")
    counts = [counts_from(r, by_acct.get(int(r["account_id"]), []), since) for r in rows]
    unsure: dict[tuple[int, str], list[int]] = {}
    for i, r in enumerate(rows):
        if r["type"] in FLOWS and not _text(r["counts_day"]) and counts[i] and counts[i] < since \
                and counts[i] not in by_acct.get(int(r["account_id"]), []):
            unsure.setdefault((int(r["account_id"]), counts[i]), []).append(i)
    if unsure:
        values: dict[int, list[tuple[str, float]]] = {}
        with db.connect() as c:
            for v in c.execute("SELECT account_id, day, invested + cash AS v FROM value_history ORDER BY day"):
                values.setdefault(int(v["account_id"]), []).append((v["day"], float(v["v"])))
        for (acct, day), at in unsure.items():
            net = sum(FLOWS[rows[i]["type"]] * float(rows[i]["amount"]) for i in at)
            first = next((d for d in by_acct.get(acct, []) if d >= day), None)
            for i in at:
                counts[i] = _day_it_shows(values.get(acct, []), day, net, first, since)
    df["counts"] = pd.Series(counts, index=df.index, dtype=object)
    return df


def _day_it_shows(values: list[tuple[str, float]], day: str, net: float, first: str | None, since: str) -> str:
    """For money moved before updates were recorded: the first day the account's value changed by about that much, up to
    its first recorded update (`first`). Its own date when no day fits, or the graph starts later."""
    if not values or values[0][0] >= day:
        return day
    for (_, was), (d, now) in zip(values, values[1:]):
        if d < day or (d >= since and d != first):
            continue
        near = max(abs(net) * 0.1, was * 0.01)  # room for the market's own move that day
        if near <= abs(net) / 2 and abs(now - was - net) <= near:
            return d
    return day


def counts_from(entry: dict, updates: list[str], since: str) -> str | None:
    """The day a deposit, withdrawal or transfer shows up in the account's value, or None while it waits for an update.

    That's the first update on or after its date. An entry that was missing from an earlier import covering its date
    arrived later, so it can't count before the import that had it (`seen`), unless the account's value already had the money
    then (see _Arrivals.in_time). That's for money still on its way: an
    imported entry older than that is only history being filled in, and counts from its own date. Updates weren't recorded before
    `since`, so an entry from before then doesn't wait past its own date; entries() then looks for it in the values."""
    if entry["type"] not in FLOWS:
        return entry["day"]
    if _text(entry.get("counts_day")):
        return entry["counts_day"]
    seen = _text(entry.get("seen"))
    if seen and _text(entry.get("batch")) and _days_apart(entry["day"], seen) > ON_ITS_WAY:
        seen = None
    start = max(entry["day"], seen or "")
    first = next((d for d in updates if d >= start), None)
    if start < since and (first is None or first >= since):
        return start
    return first


class _Arrivals:
    """When money showed up in the accounts, from the saved values: made before entries change, to keep their days right."""

    def __init__(self) -> None:
        now, self.updates, self.values, self.flows = entries(), {}, {}, {}
        self.since = db.get_setting("activity_since", "") or ""
        self.counts = {int(i): _text(d) for i, d in zip(now["id"], now["counts"])}
        for r in now.to_dict("records"):
            if r["type"] in FLOWS and _text(r["counts"]):
                key = int(r["account_id"]), r["counts"]
                self.flows[key] = self.flows.get(key, 0.0) + self.net(r)
        with db.connect() as c:
            for r in c.execute("SELECT account_id, day FROM account_updates ORDER BY day"):
                self.updates.setdefault(int(r["account_id"]), []).append(r["day"])
            for r in c.execute("SELECT account_id, day, invested + cash AS v FROM value_history ORDER BY day"):
                self.values.setdefault(int(r["account_id"]), []).append((r["day"], float(r["v"])))

    @staticmethod
    def net(entry: dict) -> float:
        return FLOWS[entry["type"]] * float(entry["amount"])

    def by_date(self, entry: dict) -> str | None:
        """The day an entry counts from by its date alone."""
        return counts_from({**entry, "counts_day": None}, self.updates.get(int(entry["account_id"]), []), self.since)

    def rose(self, account_id: int, day: str, net: float, mine: float = 0.0) -> bool:
        """Whether the account's value moved by about `net` on the first saved day from `day`, besides what the saved entries
        explain. `mine` is the part of those that `net` is about. False when it's too little to tell from the market."""
        values = self.values.get(int(account_id), [])
        for (_, was), (d, now) in zip(values, values[1:]):
            if d >= day:
                near = max(abs(net) * 0.1, was * 0.01)
                return near <= abs(net) / 2 and abs(now - was - (self.flows.get((int(account_id), day), 0.0) - mine) - net) <= near
        return False

    def keep(self, old: dict, new: dict) -> str | None:
        """The counts_day for a saved entry (`old`) that takes another date or amount from a file (`new`). The money came when
        it came: a file's date, often the day it settled, mustn't move it away from the day the value went up."""
        if old["type"] not in FLOWS:
            return old["counts_day"]
        chosen, was, day = _text(old["counts_day"]), self.counts.get(int(old["id"])), new["day"]
        if (chosen or was) and (chosen or was) < day and _days_apart(chosen or was, day) > REPEAT_DAYS:
            return None
        if chosen or not was or was < self.since:  # (entries() looks for older ones in the values)
            return chosen
        now, acct = self.by_date(new), int(old["account_id"])
        if now == was:
            return None
        there = self.rose(acct, was, self.net(old), mine=self.net(old))
        if now and self.rose(acct, now, self.net(new)) and not there:
            return None
        return was if was < day or there else None

    def in_time(self, rows: list[dict]) -> set[int]:
        """The places in `rows`, new ones from a file, of money that's already in the account's value on its own date. The
        others can still have been on their way then. Together first, as two can come on one day."""
        today, found, days = f"{date.today():%Y-%m-%d}", set(), {}
        for i, r in enumerate(rows):
            day = self.by_date(r) if r["type"] in FLOWS else None
            if day and day < today:
                days.setdefault((int(r["account_id"]), day), []).append(i)
        for (acct, day), at in days.items():
            sure = [i for i in at if not pd.notna(rows[i].get("repeats"))]
            if sure and self.rose(acct, day, sum(self.net(rows[i]) for i in sure)):
                found.update(sure)
                continue
            found.update([i for i in at if self.rose(acct, day, self.net(rows[i]))][:1])
        return found


def _days_apart(a: str, b: str) -> int:
    return abs((date.fromisoformat(b) - date.fromisoformat(a)).days)


def _text(v) -> str | None:
    return str(v).strip() or None if v is not None and pd.notna(v) else None


def _day(v) -> str:
    return pd.Timestamp(v).strftime("%Y-%m-%d")


def _num(v) -> float | None:
    return float(v) if v is not None and pd.notna(v) else None


def _has_shares(kind: str, symbol) -> bool:
    """Whether an entry keeps a number of shares: a buy or sell, or coins (or shares) moved in or out."""
    return kind in TRADES or (kind in FLOWS and bool(_text(symbol)))


def _key(day: str, account_id: int, kind: str, symbol, amount: float, shares=None) -> str:
    if kind in FLOWS and _text(symbol) and _num(shares):  # coins moved in or out: their price that day can differ a little between files
        return f"{day}|{int(account_id)}|{kind}|{_text(symbol).upper()}|{round(_num(shares), 8):.12g} coins"
    key = f"{day}|{int(account_id)}|{kind}|{(_text(symbol) or '').upper()}|{round(float(amount) * 100)}"
    return f"{key}|{round(_num(shares) or 0, 8):g}" if kind in TRADES else key  # partial fills can have equal amounts


def same_key(key: str) -> str:
    """A _key with one spelling for its ticker, to compare: a file can write BRK-B where an older one had BRK.B. Saved keys
    (file_key) stay as they are, so an older version of the app still knows them."""
    day, account, kind, symbol, *rest = key.split("|")
    return "|".join([day, account, kind, share_class(symbol), *rest])


def problem(e: pd.DataFrame, today: date | None = None) -> str | None:
    """Why edited rows can't be saved yet, or None."""
    today = f"{today or date.today():%Y-%m-%d}"
    for r in e.to_dict("records"):
        if pd.isna(r.get("day")):
            return "give the entry a date."
        if _day(r["day"]) > today:
            return "the date can't be in the future."
        if pd.isna(r.get("account_id")):
            return "choose an account."
        if _text(r.get("type")) not in TYPES:
            return "choose a type."
        amt = r.get("amount")
        if amt is None or pd.isna(amt) or float(amt) == 0:
            return "enter an amount."
        if float(amt) < 0 and r["type"] not in SIGNED:
            return "enter the amount without a minus sign: the type says which way the money went."
        if r["type"] in TRADES and not _text(r.get("symbol")):
            return f"give the {r['type']} a ticker."
        if (_num(r.get("shares")) or 0) < 0:
            return "enter the shares without a minus sign."
        gain = _num(r.get("gain"))
        if gain is not None and r["type"] != "sell":
            return "only a sell has a realized gain."
        if gain is not None and gain > float(amt):
            return "the realized gain can't be more than the sell's amount."
        if pd.notna(r.get("counts_day")) and _day(r["counts_day"]) < _day(r["day"]) and _days_apart(_day(r["counts_day"]), _day(r["day"])) > REPEAT_DAYS:
            return f"an entry can't count from more than {REPEAT_DAYS} days before its own date."
    return None


def save(before: pd.DataFrame, after: pd.DataFrame) -> str:
    """Write the changes between the table as shown (`before`) and as edited (`after`), both with COLUMNS."""
    old = {int(r["id"]): r for r in before.to_dict("records")}
    kept, added, changed = set(), 0, 0
    with db.connect() as c:
        for r in after.to_dict("records"):
            vals = (_day(r["day"]), int(r["account_id"]), r["type"], round(float(r["amount"]), 2),
                    (_text(r.get("symbol")) or "").upper() or None, _text(r.get("note")),
                    _num(r.get("shares")) if _has_shares(r["type"], r.get("symbol")) else None, _num(r.get("gain")) if r["type"] == "sell" else None)
            counts = _day(r["counts_day"]) if pd.notna(r.get("counts_day")) else None
            if pd.isna(r.get("id")):
                c.execute("INSERT INTO activity(day, account_id, type, amount, symbol, note, shares, gain, counts_day) VALUES (?,?,?,?,?,?,?,?,?)",
                          (*vals, counts))
                added += 1
                continue
            i = int(r["id"])
            kept.add(i)
            o = old[i]
            was = (_day(o["day"]), int(o["account_id"]), o["type"], round(float(o["amount"]), 2), _text(o["symbol"]), _text(o["note"]),
                   _num(o.get("shares")), _num(o.get("gain")))
            was_counts = _day(o["counts_day"]) if pd.notna(o["counts_day"]) else None
            if vals != was:
                c.execute("UPDATE activity SET day=?, account_id=?, type=?, amount=?, symbol=?, note=?, shares=?, gain=? WHERE id=?", (*vals, i))
            if counts != was_counts:  # chosen by hand; cleared goes back to working it out
                c.execute("UPDATE activity SET counts_day=?, seen=CASE WHEN ? IS NULL THEN NULL ELSE seen END WHERE id=?", (counts, counts, i))
            changed += vals != was or counts != was_counts
        gone = [i for i in old if i not in kept]
        for i in gone:  # an imported entry is only hidden, or the next import of the same file would bring it back
            c.execute("UPDATE activity SET hidden = 1 WHERE id = ? AND file_key IS NOT NULL", (i,))
            c.execute("DELETE FROM activity WHERE id = ? AND file_key IS NULL", (i,))
    parts = [f"{n} {word}" for n, word in ((added, "added"), (changed, "changed"), (len(gone), "deleted")) if n]
    return "Activity: " + (", ".join(parts) or "nothing changed") + "."


def add(day, account_id: int, kind: str, amount: float, symbol=None, note=None, move_cash: bool = False,
        shares: float | None = None, gain: float | None = None) -> None:
    """Add one entry. With `move_cash` the account's uninvested cash goes up or down by it, so it counts from today."""
    today = f"{date.today():%Y-%m-%d}"
    amount = round(float(amount), 2)
    if move_cash and kind in TRADES:
        raise ValueError("A buy or sell here is only a record and doesn't change your shares, so the cash can't change either. Untick the box.")
    with db.connect() as c:
        if move_cash:
            change = amount * (-1 if kind == "fee" else FLOWS.get(kind, 1))
            have = float(c.execute("SELECT cash FROM accounts WHERE id = ?", (account_id,)).fetchone()["cash"] or 0)
            if round(have + change, 2) < 0:
                raise ValueError(f"The account has only ${have:,.2f} of uninvested cash.")
            c.execute("UPDATE accounts SET cash = ? WHERE id = ?", (round(have + change, 2), account_id))
        c.execute("INSERT INTO activity(day, account_id, type, amount, symbol, note, seen, shares, gain) VALUES (?,?,?,?,?,?,?,?,?)",
                  (_day(day), account_id, kind, amount, (_text(symbol) or "").upper() or None, _text(note), today if move_cash else None,
                   shares if _has_shares(kind, symbol) else None, gain if kind == "sell" else None))


def same_entries(acts: pd.DataFrame) -> pd.DataFrame:
    """Entries that are the same as another one in every way that counts, side by side. Equal rows in one file are all kept,
    as they can be real (two equal buys on one day), so these are only shown."""
    same = acts.assign(symbol=acts["symbol"].fillna("").map(share_class), amount=acts["amount"].astype(float).round(2), shares=acts["shares"].astype(float).round(6))
    cols = ["day", "account_id", "type", "symbol", "amount", "shares"]
    same = same[same.duplicated(cols, keep=False)].sort_values([*cols, "id"], ascending=[False] + [True] * len(cols))
    return acts.loc[same.index]


def totals(df: pd.DataFrame, year: int | None) -> dict[str, float]:
    """{type: total} for one year, or all of them (None)."""
    y = df[df["day"].str.startswith(f"{year}-")] if len(df) and year else df
    return {k: float(y.loc[y["type"] == k, "amount"].sum()) for k in TYPES}


def realized(df: pd.DataFrame, year: int | None) -> tuple[float | None, int]:
    """(the realized gain of a year, or of all of them (None), or None without any; how many sells don't say theirs)"""
    s = df[(df["type"] == "sell") & df["day"].str.startswith(f"{year or ''}")] if len(df) else df
    if not len(s):
        return None, 0
    g = s["gain"].astype(float)
    return (float(g.sum()) if g.notna().any() else None), int(g.isna().sum())


def sold(*account_ids: int) -> dict[str, dict]:
    """In these accounts, {ticker: gain and cost of the sells that say their gain, and `unknown`, how many don't}"""
    out: dict[str, dict] = {}
    with db.connect() as c:
        for r in c.execute("SELECT symbol, amount, gain FROM activity WHERE hidden = 0 AND type = 'sell' AND symbol IS NOT NULL "
                           f"AND account_id IN ({', '.join('?' * len(account_ids))})", account_ids):
            x = out.setdefault(r["symbol"], dict(gain=0.0, cost=0.0, unknown=0))
            if r["gain"] is None:
                x["unknown"] += 1
            else:
                x["gain"] += r["gain"]
                x["cost"] += r["amount"] - r["gain"]
    return out


def recent_trades(days: int = 30, today: date | None = None) -> list[dict]:
    """Buys and sells of the last `days` days: account_id, type, symbol, day, gain."""
    since = f"{(today or date.today()) - timedelta(days=days):%Y-%m-%d}"
    with db.connect() as c:
        return [dict(r) for r in c.execute("SELECT account_id, type, symbol, day, gain FROM activity WHERE hidden = 0 AND type IN ('buy', 'sell') "
                                           "AND symbol IS NOT NULL AND day >= ? ORDER BY day", (since,))]


def last_year_buys(today: date | None = None) -> dict[tuple[int, str], dict]:
    """{(account id, share class): what its recorded buys say about how long the shares were held}, for tickers with a buy:
    `latest`, the newest buy of the past year (None without one), `older`, whether there's one from before it, and `paid`, whether it
    paid dividends in the past year, which can have been reinvested. A gain is long term after more than a year, so a buy of
    exactly a year ago still counts as the past year."""
    since = f"{pd.Timestamp(today or date.today()) - pd.DateOffset(years=1):%Y-%m-%d}"
    out: dict[tuple[int, str], dict] = {}
    with db.connect() as c:
        rows = c.execute("SELECT account_id, type, symbol, day FROM activity WHERE hidden = 0 AND type IN ('buy', 'dividend') "
                         "AND symbol IS NOT NULL ORDER BY day").fetchall()
    for r in rows:
        x = out.setdefault((int(r["account_id"]), share_class(r["symbol"])), dict(latest=None, older=False, paid=False))
        if r["type"] == "dividend":
            x["paid"] = x["paid"] or r["day"] >= since
        elif r["day"] >= since:
            x["latest"] = r["day"]
        else:
            x["older"] = True
    return {k: x for k, x in out.items() if x["latest"] or x["older"]}


def newer_trades(days: dict[int, str]) -> dict[int, list[dict]]:
    """{account id: its buys and sells dated after its day in `days`, oldest first}: its shares may not include them yet."""
    out: dict[int, list[dict]] = {}
    with db.connect() as c:
        for r in c.execute("SELECT account_id, type, symbol, day FROM activity WHERE hidden = 0 AND type IN ('buy', 'sell') "
                           "AND day > ? ORDER BY day, id", (min(days.values(), default="9999"),)):
            if r["day"] > days.get(r["account_id"], "9999"):
                out.setdefault(r["account_id"], []).append(dict(r))
    return out


def dividend_income(df: pd.DataFrame, by: str, year: int | None = None, today: date | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Dividends for the chart (label, amount, and paid: {ticker: amount} of that bar) and who paid them all (symbol, amount,
    share in %), biggest first.

    By "Months": the months of `year`, or the last 12 without one. By "Years": every year since the first dividend.
    Months or years without any are there too, as 0."""
    now = today or date.today()
    d = df[df["type"] == "dividend"] if len(df) else df
    if by == "Years":
        first = min([int(x[:4]) for x in d["day"]] + [now.year])
        labels = {str(y): str(y) for y in range(first, now.year + 1)}
    else:
        last = pd.Period(f"{year}-12" if year else f"{now:%Y-%m}", "M")
        labels = {str(last - i): f"{last - i:%b}" if year else f"{last - i:%b %Y}" for i in range(11, -1, -1)}
    size = len(next(iter(labels)))
    d = d[d["day"].str[:size].isin(labels)] if len(d) else d
    sums = d["amount"].astype(float).groupby(d["day"].str[:size]).sum() if len(d) else {}

    def by_ticker(d: pd.DataFrame) -> pd.Series:
        return (d["amount"].astype(float).groupby(d["symbol"].fillna("No ticker")).sum().sort_values(ascending=False, kind="stable")
                if len(d) else pd.Series(dtype=float))

    bars = pd.DataFrame({"label": list(labels.values()), "amount": [float(sums.get(k, 0.0)) for k in labels],
                         "paid": [dict(by_ticker(d[d["day"].str[:size] == k])) if len(d) else {} for k in labels]})
    payers = by_ticker(d)
    total = float(payers.sum())
    return bars, pd.DataFrame({"symbol": list(payers.index), "amount": list(payers), "share": [v / total * 100 if total else 0.0 for v in payers]})


def dividend_hover(bars: pd.DataFrame, what: str, most: int = 8) -> str:
    """The chart expression for the hover box of a dividend_income bar: its total, then each ticker, numbered by rank, with its
    amount and percent.

    Past `most` lines the smallest are added up as Other. what is "Month" or "Year". An expression, as every bar has its own
    tickers and a plain tooltip list has the same lines for all of them."""
    def money(v: float) -> str:
        return f"{'−' if v < 0 else ''}${abs(v):,.2f}"

    expr = "null"
    for label, total, paid in zip(bars["label"], bars["amount"], bars["paid"]):
        if not paid:
            continue
        lines = [(f"{n}. {name}", v) for n, (name, v) in enumerate(paid.items(), 1)]
        if len(lines) > most:
            rest = lines[most - 1:]
            lines = [*lines[:most - 1], (f"Other ({len(rest)})", sum(v for _, v in rest))]
        percents = total > 0 and min(paid.values()) >= 0  # with a correction in it they'd make no sense

        def text(v: float) -> str:
            share = v / total * 100 if percents else 0
            return money(v) + (f" ({'<1' if 0 < share < 0.5 else f'{share:.0f}'}%)" if percents else "")

        rows = {what: label, "Total": money(total), **{name: text(v) for name, v in lines}}
        expr = f"datum.label === {json.dumps(label)} ? {json.dumps(rows)} : {expr}"
    return expr


def dividends(*account_ids: int) -> dict[str, float]:
    """{ticker: dividends recorded in these accounts}"""
    with db.connect() as c:
        rows = c.execute("SELECT symbol, SUM(amount) AS total FROM activity WHERE hidden = 0 AND type = 'dividend' "
                         f"AND symbol IS NOT NULL AND account_id IN ({', '.join('?' * len(account_ids))}) GROUP BY symbol", account_ids).fetchall()
    return {r["symbol"]: float(r["total"]) for r in rows}


# ---------- money an import brought that no entry explains ----------
def _explained(acts: pd.DataFrame, account_id: int, day: str, prev: str | None) -> float:
    """What the entries say an account gained from outside its trades in the import of `day`, the first since `prev`."""
    total = 0.0
    for r in acts[acts["account_id"] == account_id].to_dict("records"):
        if r["type"] in FLOWS:
            total += FLOWS[r["type"]] * float(r["amount"]) if r["counts"] == day else 0.0
        elif r["type"] in ("dividend", "interest", "fee") and (prev or day) < r["day"] <= day:
            total += float(r["amount"]) * (-1 if r["type"] == "fee" else 1)
    return total


def unexplained(acts: pd.DataFrame | None = None) -> list[dict]:
    """Imports that put more in an account, or left less, than its trades, cash and the entries here explain: account_id, day
    and amount (negative when money went out). db._note_moved saves what each import changed. Under 1% of the account
    (or $25) is ignored, as trades are valued at the import's prices. None while the account has a repeat to answer."""
    with db.connect() as c:
        noted = [(r["key"].split(":"), json.loads(r["value"])) for r in c.execute("SELECT key, value FROM settings WHERE key LIKE 'moved:%' ORDER BY key")]
        asked = {r["account_id"] for r in c.execute("SELECT DISTINCT account_id FROM activity WHERE hidden = 2")}
    if not noted:
        return []
    acts, out = entries() if acts is None else acts, []
    for (_, acct, day), x in noted:
        acct, least = int(acct), max(0.01 * x["base"], 25.0)
        if acct in asked or abs(x["moved"]) < least:
            continue
        left = x["moved"] - (_explained(acts, acct, day, x["prev"]) - x.get("used", 0.0))
        if left * x["moved"] > 0 and abs(left) >= least:
            out.append(dict(account_id=acct, day=day, amount=round(left, 2)))
    return out


def explain(account_id: int, day: str, kind: str | None = None, amount: float = 0.0, moved_on=None) -> None:
    """Answer unexplained(): add the entry, counting from the import's day, or with no `kind` just stop asking. A later
    import that day starts from zero, and the entries that explained this one (`used`) don't count for it again."""
    if kind:
        add(moved_on or day, account_id, kind, amount)
        with db.connect() as c:
            c.execute("UPDATE activity SET counts_day = ? WHERE id = (SELECT MAX(id) FROM activity)", (day,))
    key = f"moved:{account_id}:{day}"
    x = json.loads(db.get_setting(key, "") or "{}")
    if x:
        db.set_setting(key, json.dumps({**x, "moved": 0.0, "used": round(_explained(entries(), account_id, day, x["prev"]), 2)}))


# ---------- the graph without deposits and withdrawals ----------
def series_without_flows(history: pd.DataFrame, acts: pd.DataFrame, rng: str = "All", today: pd.Timestamp | None = None,
                         account_id: int | None = None) -> pd.DataFrame:
    """Like summary.total_series, but the line only moves with investments: it ends at the last day's real value, and
    earlier days are higher by the money added since (or lower by what was taken out). When more was taken out than is
    left, it starts at the first day's real value instead (attrs["from_start"]).

    Columns day, total and ret (each day's return; the percentages chain it, so a big deposit doesn't distort them).
    An account's first value counts as money added, and its last as money taken out, unless they're at the ends."""
    if history is not None and account_id is not None:
        history = history[history["account_id"] == account_id]
    if history is None or not len(history):
        return pd.DataFrame({"day": pd.Series(dtype="datetime64[ns]"), "total": pd.Series(dtype=float), "ret": pd.Series(dtype=float)})
    v = (history.assign(v=history["invested"].fillna(0) + history["cash"].fillna(0))
         .pivot_table(index="day", columns="account_id", values="v", aggfunc="sum").sort_index().fillna(0.0))
    days = days_in_range(list(v.index), rng, today)
    if not days:
        return pd.DataFrame({"day": pd.Series(dtype="datetime64[ns]"), "total": pd.Series(dtype=float), "ret": pd.Series(dtype=float)})
    moves = acts[acts["type"].isin(list(FLOWS)) & acts["counts"].notna()] if len(acts) else acts
    moves = [(int(r["account_id"]), r["counts"], FLOWS[r["type"]] * float(r["amount"])) for r in moves.to_dict("records")]
    x = v.loc[days].to_numpy(dtype=float)
    was, now = x[:-1], x[1:]
    flow = np.zeros_like(was)
    column = {int(a): i for i, a in enumerate(v.columns)}
    for acct, day, amount in moves:
        k = bisect_left(days, day)  # the first saved day that has it
        if acct in column and 0 < k < len(days):
            flow[k - 1, column[acct]] += amount
    flow = np.where((was == 0) | (now == 0), now - was, flow).sum(axis=1)
    was, now = was.sum(axis=1), now.sum(axis=1)
    gain, base = now - was - flow, was + np.maximum(flow, 0.0)
    total = np.concatenate([[x[0].sum()], x[0].sum() + np.cumsum(gain)])
    end = float(x[-1].sum())
    # When more was taken out than is left, ending at what's left would push the earlier days to almost nothing or below it
    emptied = -float(flow.sum()) > end
    out = pd.DataFrame({"day": pd.to_datetime(days), "total": total if emptied else total + end - total[-1],
                        "ret": np.concatenate([[0.0], np.divide(gain, base, out=np.zeros_like(gain), where=base > 0)])})
    out.attrs["from_start"] = emptied
    return out


# ---------- importing ----------
_NAMES = {"date": ("date", "activitydate", "transactiondate"), "account": ("account", "accountname"),
          "last_4": ("last4", "accountnumber"), "type": ("type", "activitytype", "transactiontype"),
          "amount": ("amount",), "symbol": ("symbol", "ticker", "instrument"), "note": ("note", "notes", "description", "memo"),
          "shares": ("shares", "quantity", "qty"), "price": ("price", "pricepershare"),
          "gain": ("realizedgain", "realizedgainloss", "gain", "gainloss"),
          "ref": ("id", "transactionid", "ref", "reference")}
_KINDS = {"deposit": "deposit", "withdrawal": "withdrawal", "withdraw": "withdrawal", "transferin": "transfer_in",
          "transferout": "transfer_out", "dividend": "dividend", "dividends": "dividend", "interest": "interest",
          "buy": "buy", "bought": "buy", "sell": "sell", "sold": "sell", "fee": "fee", "fees": "fee"}


def _flat(x) -> str:
    return re.sub(r"[^a-z0-9]", "", str(x).lower())


def _header(row) -> dict[str, int]:
    flat = [_flat(x) for x in row]
    return {k: next(i for i, x in enumerate(flat) if x in names) for k, names in _NAMES.items() if any(x in names for x in flat)}


def _rows(data: bytes | str) -> list[list[str]]:
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            data = data.decode("cp1252", errors="replace")
    return [r for r in csv.reader(io.StringIO(data.lstrip("\ufeff"))) if any(str(x).strip() for x in r)]


def _missing(cols: dict) -> list[str]:
    """The required columns a header lacks. Shares and price can stand in for the amount."""
    return [k for k in ("date", "type", "amount") if k not in cols and not (k == "amount" and {"shares", "price"} <= set(cols))]


def is_activity(data: bytes | str) -> bool:
    """Whether a CSV is an activity file: it has date, type and amount (or shares and price) columns. With shares too, a type must be one of
    ours, as a holdings file can have a purchase date, a type such as Stock, and an amount."""
    rows = _rows(data)
    cols = _header(rows[0]) if rows else {}
    if _missing(cols):
        return False
    return "shares" not in cols or any(_flat(r[cols["type"]]) in _KINDS for r in rows[1:] if cols["type"] < len(r))


def parse(data: bytes | str, today: date | None = None) -> tuple[pd.DataFrame, list[str]]:
    """(rows with day, account, last_4, type, amount, symbol, note, ref, shares, gain; warnings). Rows that can't be read are left out."""
    rows = _rows(data)
    if not rows:
        raise ValueError("The CSV is empty.")
    cols = _header(rows[0])
    missing = _missing(cols)
    if any(is_transactions(r, rows[i + 1:]) for i, r in enumerate(rows[:25])) and missing:
        raise ValueError("This looks like a broker's own transaction file, which the app can't read yet. Use the columns in the "
                         "activity template (Settings > Import).")
    if missing:
        raise ValueError(f"The CSV needs a {' and a '.join(missing)} column.")
    if "account" not in cols and "last_4" not in cols:
        raise ValueError("The CSV needs an account or a last_4 column.")
    today = f"{today or date.today():%Y-%m-%d}"
    out, bad, no_gain = [], {}, {}
    for n, raw in enumerate(rows[1:], 2):
        r = {k: (raw[i].strip() if i < len(raw) else "") for k, i in cols.items()}
        why = None
        kind = _KINDS.get(_flat(r["type"]))
        if not kind:
            why = f"unknown type \"{r['type']}\""
        day = _parse_day(r["date"])
        if not why and (not day or day > today):
            why = f"date \"{r['date']}\""
        amount, shares, gain = _parse_amount(r.get("amount", "")), None, None
        if kind in TRADES or (kind in FLOWS and r.get("symbol")):  # a deposit or withdrawal of coins says how many, and may only have their price
            shares, price = (abs(x) if x else None for x in (_parse_amount(r.get(k) or "") for k in ("shares", "price")))
            if not r.get("amount") and shares and price:
                amount = round(shares * price, 2)
        if not why and not amount:
            why = f"amount \"{r.get('amount', '')}\""
        if not why and amount < 0 and kind not in SIGNED:
            if FLOWS.get(kind, -1) > 0:
                why = f"a negative {TYPES[kind].lower()}"
            amount = abs(amount)  # -100 is a common way to write a withdrawal, a buy or a fee
        if not why and kind in TRADES and not r.get("symbol"):
            why = f"a {kind} with no ticker"
        if not why and kind == "sell" and r.get("gain"):
            gain = _parse_amount(r["gain"])
            if gain is None or gain > amount:
                no_gain.setdefault(r["gain"], []).append(n)
                gain = None
        name, l4 = split_account(r.get("account")) if r.get("account") else (None, None)
        l4 = normalize_last4(r["last_4"]) if r.get("last_4") else l4
        if not why and not name and not l4:
            why = "no account"
        if why:
            bad.setdefault(why, []).append(n)
            continue
        out.append(dict(day=day, account=name, last_4=l4, type=kind, amount=round(amount, 2),
                        symbol=(r.get("symbol") or "").upper() or None, note=r.get("note") or None, ref=r.get("ref") or None, shares=shares, gain=gain))
    warns = [f"Skipped line {', '.join(map(str, ns[:8]))}{' and more' if len(ns) > 8 else ''}: {why}." for why, ns in bad.items()]
    warns += [f"Line {', '.join(map(str, ns[:8]))}{' and more' if len(ns) > 8 else ''}: the realized gain \"{g}\" can't be right, so it was left empty."
              for g, ns in no_gain.items()]
    return pd.DataFrame(out, columns=["day", "account", "last_4", "type", "amount", "symbol", "note", "ref", "shares", "gain"], dtype=object), warns


def _parse_day(text: str) -> str | None:
    """A date as YYYY-MM-DD, or None. A time after it is ignored."""
    day = re.split(r"[\s,T]", text.strip(), maxsplit=1)[0][:10]
    for f in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(day, f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_amount(text: str) -> float | None:
    s = re.sub(r"[$,\s]", "", text).replace("\u2212", "-")
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    return float(s) if re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d{1,2})?", s) else None  # 8.2e-05 is how a tiny coin amount can be written


def _alike(a: dict, b: dict) -> bool:
    """Whether two entries could be the same one with its date moved: the same account, type and amount (and ticker, for
    a dividend, buy or sell, and shares for the last two; an entry that doesn't say its shares fits any), up to REPEAT_DAYS (TRADE_DAYS) apart.
    Coins moved in or out fit by their number, or when one entry doesn't say it, by an amount within 10%."""
    if (int(a["account_id"]), a["type"]) != (int(b["account_id"]), b["type"]):
        return False
    amounts = [float(x["amount"]) for x in (a, b)]
    coins = [_num(x["shares"]) if a["type"] in FLOWS and _text(x["symbol"]) else None for x in (a, b)]
    if any(coins):
        symbols = [share_class(_text(x["symbol"])) for x in (a, b)]
        if all(symbols) and symbols[0] != symbols[1]:
            return False
        if not (abs(coins[0] - coins[1]) <= 1e-8 if all(coins) else abs(amounts[0] - amounts[1]) <= 0.1 * max(amounts)):
            return False
    elif round(amounts[0] * 100) != round(amounts[1] * 100):
        return False
    if a["type"] in SIGNED and share_class(_text(a["symbol"])) != share_class(_text(b["symbol"])):
        return False
    if a["type"] in TRADES:
        shares = [_num(x["shares"]) for x in (a, b)]
        if share_class(_text(a["symbol"])) != share_class(_text(b["symbol"])) or (all(shares) and abs(shares[0] - shares[1]) > 1e-8):
            return False
    return _days_apart(a["day"], b["day"]) <= (TRADE_DAYS if a["type"] in TRADES else REPEAT_DAYS)


def _repeats(p: pd.DataFrame, new: list, left: list[dict]) -> pd.Series:
    """For each new row, the id of a saved entry it may repeat, or None: one like it a few days apart (see _alike), as when
    a pending deposit settles or a dividend is listed by the day it was paid instead of the day it was due. `left` are saved entries this file doesn't list,
    so two that are both in the file aren't mistaken for one."""
    out = pd.Series([None] * len(new), index=new, dtype=object)
    left = [r for r in left if not r["hidden"]]
    for i in new:
        r = p.loc[i]
        most = REPEAT_DAYS if r["type"] in FLOWS else TRADE_DAYS
        twins = [x for x in left if _alike(x, r) and not (x["ref"] and r["ref"]) and _days_apart(x["day"], r["day"]) <= most]
        if twins:
            twin = min(twins, key=lambda x: _days_apart(x["day"], r["day"]))
            left.remove(twin)
            out[i] = int(twin["id"])
    return out


def match_accounts(parsed: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """Parsed rows as (the ones in your accounts, with account_id; the ones naming an account you don't have; warnings)."""
    ids, warns = resolve_accounts(parsed, db.accounts_df(), None, links=db.links())
    warns = [w for w in warns if "kept with no account" not in w]  # that's for holdings; here they're left out
    p = parsed.assign(account_id=pd.Series(list(ids), index=parsed.index, dtype=object))
    return p[p["account_id"].notna()], p[p["account_id"].isna()], warns


def match(parsed: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """Split parsed rows into (new ones, with account_id; ones naming an account you don't have; warnings).

    A row is already here when its id is, or when as many identical entries are: same day, account, type, ticker and
    amount (and shares, for a buy or sell). The note doesn't count, as it can be worded differently each time. Two equal
    rows in one file both count, and so do rows that share an id but differ in the rest (an order filled in parts).
    When a sell that's here has no realized gain and the file now does, the new rows'
    attrs["gains"] has it: [(entry id, gain)].
    The new ones have a `repeats` column: the id of the saved entry they may repeat (see _repeats), or None."""
    if parsed.empty:
        return parsed.assign(account_id=[], repeats=[]), parsed, []
    p, unknown, warns = match_accounts(parsed)
    with db.connect() as c:
        have = [dict(r) for r in c.execute("SELECT id, day, account_id, type, symbol, amount, file_key, ref, hidden, shares, gain FROM activity")]
    refs = {(int(r["account_id"]), r["ref"]) for r in have if r["ref"]}
    left: dict[str, list[dict]] = {}  # key -> the saved entries not matched yet
    for r in have:
        left.setdefault(same_key(r["file_key"] or _entry_key(r)), []).append(r)
    new, gains, seen = [], [], set()

    def here(saved: dict, r) -> None:
        if saved["type"] == "sell" and saved["gain"] is None and not saved["hidden"] and _num(r["gain"]) is not None and r["gain"] <= saved["amount"]:
            gains.append((int(saved["id"]), float(r["gain"])))

    for i, r in p.iterrows():
        if r["ref"]:
            row = (r["ref"], same_key(_entry_key(r)))
            if row in seen:  # the same row twice
                continue
            seen.add(row)
        same = left.get(same_key(_entry_key(r)), [])
        if not same and r["type"] in FLOWS and _num(r["shares"]):  # saved before 1.17.0, without its number of coins
            same = left.get(same_key(_key(r["day"], r["account_id"], r["type"], r["symbol"], r["amount"])), [])
        if r["ref"] and (int(r["account_id"]), r["ref"]) in refs:
            mine = next((x for x in same if x["ref"] == r["ref"]), None) or next((x for x in same if x["ref"]), None)
            if mine:
                same.remove(mine)
                here(mine, r)
            continue
        if r["ref"]:  # an entry saved with another id is another transaction
            mine = next((x for x in same if not x["ref"]), None)
            if mine:
                same.remove(mine)
                here(mine, r)
                continue
        elif same:
            # equal fills can have different gains: the one that has this gain is this row
            mine = next((x for x in same if x["gain"] == _num(r["gain"])), same[-1])
            same.remove(mine)
            here(mine, r)
            continue
        new.append(i)
    out = p.loc[new].assign(repeats=_repeats(p, new, [x for xs in left.values() for x in xs]))
    out.attrs["gains"] = gains
    return out, unknown, warns


def repeats() -> list[dict]:
    """Imported entries waiting for an answer: each with `like`, the saved entry it may repeat (None if that's gone), and
    `changes`, what the file has differently: {column: the file's value}. What the file leaves blank isn't a change.
    Two of them get different saved entries where there are enough, and one already replaced from the file comes last."""
    with db.connect() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM activity WHERE hidden = 2 ORDER BY day, id")]
        shown = [dict(r) for r in c.execute("SELECT * FROM activity WHERE hidden = 0")]
        answered = {r["file_key"] for r in c.execute("SELECT file_key FROM activity WHERE hidden = 1")}
    by: dict[tuple, list[dict]] = {}
    for x in shown:
        by.setdefault((x["account_id"], x["type"]), []).append(x)
    taken: set[int] = set()
    for r in rows:
        like = [x for x in by.get((r["account_id"], r["type"]), []) if _alike(x, r)]
        r["like"] = min(like, key=lambda x: (x["id"] in taken, _entry_key(x) in answered, _days_apart(x["day"], r["day"]))) if like else None
        r["changes"] = {}
        if r["like"]:
            taken.add(r["like"]["id"])
            r["changes"] = {k: r[k] for k in ("day", "amount", "symbol", "note", "shares", "gain")
                            if r[k] is not None and r[k] != r["like"][k] and not (k == "symbol" and share_class(r[k]) == share_class(r["like"][k]))}
    return rows


def _entry_key(r: dict) -> str:
    return _key(r["day"], r["account_id"], r["type"], r["symbol"], r["amount"], r["shares"])


def replace_repeats(entry_ids: list[int]) -> None:
    """The same ones, and the file is right: give the saved entries what the file has (see repeats()). The file's own entry
    stays hidden, as in answer_repeats, so neither this file nor an older one brings anything back."""
    ids, used = {int(i) for i in entry_ids}, set()
    ask = [r for r in repeats() if int(r["id"]) in ids and r["like"]]
    if not ask:
        return
    arrivals = _Arrivals()
    with db.connect() as c:
        for r in ask:
            old = r["like"]
            if old["id"] in used:  # two for one saved entry: the second still waits for its own answer
                continue
            used.add(old["id"])
            new = {**old, **r["changes"]}
            # Kept under how it was, so a later entry that's equal to the new values isn't mistaken for this one.
            new["file_key"] = old["file_key"] or _entry_key(old)
            new["counts_day"] = arrivals.keep(old, new)
            c.execute("UPDATE activity SET day=:day, amount=:amount, symbol=:symbol, note=:note, shares=:shares, gain=:gain, "
                      "file_key=:file_key, counts_day=:counts_day WHERE id=:id", new)
            changed = {k: v for k, v in new.items() if v != old.get(k)}
            undo = dict(id=old["id"], was={k: old[k] for k in changed}, now=changed)
            c.execute("UPDATE activity SET hidden = 1, undo = ? WHERE id = ?", (json.dumps(undo), r["id"]))


def answer_repeats(entry_ids: list[int], same: bool) -> None:
    """The same ones: keep the entries hidden, so the file doesn't bring them back, and give a sell's realized gain to the
    saved one if that has none. Otherwise they count like any other."""
    with db.connect() as c:
        for i in entry_ids:
            r = c.execute("SELECT * FROM activity WHERE id = ? AND hidden = 2", (int(i),)).fetchone()
            if r is None:  # answered already, in another tab
                continue
            if same and r["type"] == "sell" and r["gain"] is not None:
                like = [x for x in c.execute("SELECT * FROM activity WHERE hidden = 0 AND type = 'sell' AND gain IS NULL AND account_id = ?",
                                             (r["account_id"],)) if _alike(x, r)]
                if like:
                    twin = min(like, key=lambda x: _days_apart(x["day"], r["day"]))
                    _fill_gain(c, r["batch"], twin["id"], r["gain"])
            c.execute("UPDATE activity SET hidden = ? WHERE id = ?", (1 if same else 0, r["id"]))


def _fill_gain(c, batch: str, entry_id: int, gain: float) -> None:
    """Give a saved sell its realized gain, and remember which import it came from (setting gains:<batch>) for undo_import."""
    if not c.execute("UPDATE activity SET gain = ? WHERE id = ? AND gain IS NULL", (gain, entry_id)).rowcount:
        return
    c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (f"gains:{batch}", json.dumps([*_filled(c, batch), [entry_id, gain]])))
    c.execute("DELETE FROM settings WHERE key LIKE 'gains:%' AND key NOT IN (SELECT key FROM settings WHERE key LIKE 'gains:%' ORDER BY key DESC LIMIT 10)")


def _filled(c, batch: str) -> list[list]:
    r = c.execute("SELECT value FROM settings WHERE key = ?", (f"gains:{batch}",)).fetchone()
    return json.loads(r["value"]) if r else []


def _rebuilt(c, batch: str) -> list[dict]:
    """What a rebuild changed in saved entries (`was` and `now`) or deleted (`row`), for undo_import."""
    r = c.execute("SELECT value FROM settings WHERE key = ?", (f"rebuilt:{batch}",)).fetchone()
    return json.loads(r["value"]) if r else []


def save_import(new: pd.DataFrame, file: str, mtime: float, summary: str = "", unknown: int = 0, read: bool = True, then=None) -> str:
    """Save rows from match() as one import (which can be undone), and return the import's id. `then(connection, id)` makes
    other changes in the same go: they're all saved or none (see rebuild.py)."""
    now = datetime.now()
    batch, today = now.isoformat(timespec="microseconds"), f"{now:%Y-%m-%d}"
    rows = new.to_dict("records")
    in_time = _Arrivals().in_time(rows) if any(r["type"] in FLOWS and _days_apart(r["day"], today) <= ON_ITS_WAY for r in rows) else set()
    with db.connect() as c:
        last = c.execute("SELECT MAX(day) AS d FROM activity_imports WHERE read = 1").fetchone()["d"] or ""
        for i, r in enumerate(rows):
            c.execute("INSERT INTO activity(day, account_id, type, amount, symbol, note, ref, batch, file_key, seen, hidden, shares, gain) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (r["day"], int(r["account_id"]), r["type"], float(r["amount"]), _text(r["symbol"]), _text(r["note"]), _text(r["ref"]),
                       batch, _key(r["day"], r["account_id"], r["type"], r["symbol"], r["amount"], r.get("shares")), today if r["day"] <= last and i not in in_time else None,
                       2 if pd.notna(r.get("repeats")) else 0, _num(r.get("shares")), _num(r.get("gain"))))
        for i, g in new.attrs.get("gains", []):
            _fill_gain(c, batch, i, g)
        if then:
            then(c, batch)
        c.execute("INSERT INTO activity_imports(batch, day, file, mtime, summary, unknown, accounts, read) VALUES (?,?,?,?,?,?,?,?)",
                  (batch, today, file, mtime, summary, unknown, _accounts_now(c), int(read)))
    return batch


def _accounts_now(c) -> str:
    """Changes when an account or a remembered account name does: a file with unknown accounts is then read again."""
    a = [f"{r['id']}:{r['name']}:{r['number']}" for r in c.execute("SELECT id, name, number FROM accounts ORDER BY id")]
    return "|".join(a + [f"{r['label']}:{r['account_id']}" for r in c.execute("SELECT label, account_id FROM account_links ORDER BY label")])


def already_read(file: str, mtime: float) -> bool:
    with db.connect() as c:
        r = c.execute("SELECT unknown, accounts, mtime FROM activity_imports WHERE file = ? ORDER BY batch DESC LIMIT 1", (file,)).fetchone()
        return bool(r) and abs(r["mtime"] - mtime) <= 2.0 and (not r["unknown"] or r["accounts"] == _accounts_now(c))


def leave_file(file: str, mtime: float) -> None:
    """Remember a file as seen without reading it, so that it's read by itself only when it changes."""
    with db.connect() as c:
        now = datetime.now()
        c.execute("INSERT OR REPLACE INTO activity_imports(batch, day, file, mtime, summary, unknown, accounts, read) VALUES (?,?,?,?,?,?,?,?)",
                  (f"{now.isoformat()} {file}", f"{now:%Y-%m-%d}", file, mtime, "", 0, _accounts_now(c), 0))


def last_import() -> dict | None:
    """The latest import, with how many of its entries are still here (`entries`)."""
    with db.connect() as c:
        r = c.execute("SELECT * FROM activity_imports ORDER BY batch DESC LIMIT 1").fetchone()
        if r is None:
            return None
        added = c.execute("SELECT batch, COUNT(*) AS n FROM activity WHERE batch IS NOT NULL AND (hidden != 1 OR undo IS NOT NULL) GROUP BY batch ORDER BY batch DESC LIMIT 1").fetchone()
        gains = c.execute("SELECT MAX(substr(key, 7)) AS b FROM settings WHERE key LIKE 'gains:%'").fetchone()["b"]
        rebuilt = max((r["key"][8:] for r in c.execute("SELECT key FROM settings WHERE key LIKE 'rebuilt:%' AND value != '[]'")), default=None)
        batch = max([x for x in (added and added["batch"], gains, rebuilt) if x], default=None)
        n = (added["n"] if added and added["batch"] == batch else 0) + (len(_filled(c, batch)) + len(_rebuilt(c, batch)) if batch else 0)
    return {**dict(r), "added_batch": batch, "added": n}


def undo_import(batch: str) -> int:
    """Take out everything one import added, and put back what it replaced in saved entries (see replace_repeats), except
    what was changed again since. The same for what a rebuild changed or removed. The file isn't read again until it changes."""
    with db.connect() as c:
        for x in reversed(_rebuilt(c, batch)):
            if "row" in x:
                row = {k: v for k, v in x["row"].items() if k != "id" or not c.execute("SELECT 1 FROM activity WHERE id = ?", (v,)).fetchone()}  # its number can be taken
                c.execute(f"INSERT INTO activity({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
                continue
            saved = c.execute("SELECT * FROM activity WHERE id = ?", (x["id"],)).fetchone()
            for k, v in x["was"].items():
                if saved is not None and saved[k] == x["now"][k]:
                    c.execute(f"UPDATE activity SET {k} = ? WHERE id = ?", (v, x["id"]))
        c.execute("DELETE FROM settings WHERE key = ?", (f"rebuilt:{batch}",))
        for r in c.execute("SELECT undo FROM activity WHERE batch = ? AND undo IS NOT NULL ORDER BY id DESC", (batch,)).fetchall():
            u = json.loads(r["undo"])
            saved = c.execute("SELECT * FROM activity WHERE id = ?", (u["id"],)).fetchone()
            for k in ("day", "amount", "symbol", "note", "shares", "gain", "file_key", "counts_day"):
                if saved is not None and k in u["was"] and saved[k] == u["now"][k]:
                    c.execute(f"UPDATE activity SET {k} = ? WHERE id = ?", (u["was"][k], u["id"]))
        for i, g in _filled(c, batch):
            c.execute("UPDATE activity SET gain = NULL WHERE id = ? AND gain = ?", (i, g))
        c.execute("DELETE FROM settings WHERE key = ?", (f"gains:{batch}",))
        c.execute("UPDATE activity_imports SET read = 0 WHERE batch = ?", (batch,))
        return c.execute("DELETE FROM activity WHERE batch = ?", (batch,)).rowcount


def import_data(data: bytes, name: str, file: str, mtime: float) -> dict:
    """Read one activity file and save what's new. Returns {'file', 'ok', 'message', 'warnings', 'added'}."""
    try:
        parsed, warns = parse(data)
    except Exception as e:  # noqa: BLE001
        msg = f"Couldn't read {name}: {e} Nothing was changed."
        save_import(pd.DataFrame(), file, mtime, msg, read=False)
        return {"file": file, "ok": False, "message": msg, "warnings": [], "added": 0}
    new, unknown, more = match(parsed)
    known = len(parsed) - len(new) - len(unknown)
    msg = f"Imported {name}: " + (f"{len(new)} new activity entr{'y' if len(new) == 1 else 'ies'}" if len(new) else "no new activity")
    msg += f", {known} already here." if known else "."
    if new.attrs.get("gains"):
        msg += f" Added the realized gain to {len(new.attrs['gains'])} sell{'s' if len(new.attrs['gains']) > 1 else ''} you have."
    if len(unknown):
        who = sorted({" ".join(str(x) for x in (a, n) if x) for a, n in zip(unknown["account"], unknown["last_4"])})
        msg += (f" {len(unknown)} left out, for accounts you don't have: {', '.join(who[:5])}. Add them in "
                "[Settings > Accounts](?go=settings-accounts) and the file is read again.")
    ask = int(new["repeats"].notna().sum())
    if ask:
        msg += (f" {ask} may repeat one you have, so {'it doesn' if ask == 1 else 'they don'}'t count until you answer on the "
                "[Activity tab](?go=tab-activity).")
    save_import(new, file, mtime, msg, len(unknown))
    return {"file": file, "ok": not warns and not len(unknown) and not ask, "message": msg, "warnings": warns + more, "added": len(new)}
