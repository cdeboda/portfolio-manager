"""Robinhood's realized gain/loss report (an Excel file, one per account and year): fills in the realized gain of sells that are
already on the Activity tab. It never adds a sell, and never changes a gain that's there.

The report has a row for every lot sold, so a sell is all the rows with its ticker and date. A "Wash Sale Adj" row is a loss that
moves to the replacement shares: it changes the gain, but its shares were counted already. The report doesn't say which account
it's for, so that comes from the last 4 digits in the file's name, or from the user (setting gains_accounts)."""
from __future__ import annotations

import io
import json
import re
import zipfile
import zlib
from datetime import date, timedelta
from xml.etree import ElementTree

import pandas as pd

from . import activity, db
from .classify import share_class
from .importer import normalize_last4

NEEDED = ("closedate", "security", "sharessold", "proceeds")
GAINS = ("stgainloss", "ltgainloss", "orgainloss")  # short term, long term, ordinary
MOST_BYTES = 50_000_000  # unpacked: a report is a few KB


# ---------- reading ----------
def _xlsx_rows(data: bytes) -> list[list[str]]:
    """The cells of every sheet, as text. Only what a report needs, so no Excel library is needed."""
    def texts(node) -> str:
        return "".join(t.text or "" for t in node.iter() if t.tag.endswith("}t"))

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MOST_BYTES:
            raise ValueError("The file is too big to be a gain/loss report.")
        names = z.namelist()
        shared = ([texts(x) for x in ElementTree.fromstring(z.read("xl/sharedStrings.xml")) if x.tag.endswith("}si")]
                  if "xl/sharedStrings.xml" in names else [])
        out = []
        for sheet in sorted(n for n in names if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)):
            for row in ElementTree.fromstring(z.read(sheet)).iter():
                if not row.tag.endswith("}row"):
                    continue
                cells: list[str] = []
                for c in row:
                    at = re.match(r"[A-Z]+", c.get("r") or "")  # not every cell says where it is: then it's the next one
                    col = len(cells)
                    if at:
                        col = 0
                        for ch in at[0]:
                            col = col * 26 + ord(ch) - 64
                        col -= 1
                    v = next((x.text or "" for x in c if x.tag.endswith("}v")), "")
                    if c.get("t") == "s" and v:
                        v = shared[int(v)]
                    elif c.get("t") == "inlineStr":
                        v = texts(c)
                    cells += [""] * (min(col, 200) - len(cells)) + [v.strip()]
                out.append(cells)
    return out


def _columns(row: list[str]) -> dict[str, int]:
    return {re.sub(r"[^a-z]", "", x.lower()): i for i, x in reversed(list(enumerate(row)))}


def _table(data: bytes) -> tuple[dict[str, int], list[list[str]]] | None:
    """(columns, the rows below them) of a report, or None when the file isn't one."""
    try:
        rows = _xlsx_rows(data)
    except (zipfile.BadZipFile, zlib.error, ElementTree.ParseError, KeyError, IndexError, ValueError, NotImplementedError, RuntimeError):
        return None
    for i, r in enumerate(rows[:25]):
        cols = _columns(r)
        if all(k in cols for k in NEEDED) and any(k in cols for k in GAINS):
            return cols, rows[i + 1:]
    return None


def is_report(data: bytes) -> bool:
    return _table(data) is not None


def _day(text: str) -> str | None:
    """Excel keeps a date as the number of days since 1899-12-30."""
    if re.fullmatch(r"\d{5}(\.\d+)?", text):
        return f"{date(1899, 12, 30) + timedelta(days=int(float(text))):%Y-%m-%d}"
    return activity._parse_day(text) if text else None


def parse(data: bytes) -> list[dict]:
    """The sells of a report: days (settled, closed), symbol, shares, amount (proceeds), gain."""
    found = _table(data)
    if not found:
        raise ValueError("It isn't Robinhood's realized gain/loss report. Other Excel files can't be read: save them as CSV.")
    cols, rows = found
    sells: dict[tuple, dict] = {}
    for raw in rows:
        r = {k: (raw[i] if i < len(raw) else "") for k, i in cols.items()}
        closed, ticker = _day(r["closedate"]), re.search(r"\(([^()]+)\)\s*$", r["security"])
        if not closed or not ticker:  # the total, or an empty row
            continue
        settled = _day(r.get("settled", "")) or closed
        symbol = ticker[1].strip().upper()
        s = sells.setdefault((settled, closed, symbol), dict(days=(settled, closed), symbol=symbol, shares=0.0, amount=0.0, gain=0.0))
        if r["proceeds"]:
            s["shares"] += abs(activity._parse_amount(r["sharessold"]) or 0)
            s["amount"] += activity._parse_amount(r["proceeds"]) or 0
        s["gain"] += sum(activity._parse_amount(r.get(k, "")) or 0 for k in GAINS)
    return [{**s, "amount": round(s["amount"], 2), "gain": round(s["gain"], 2)} for s in sells.values() if s["shares"]]


# ---------- which account ----------
def _chosen() -> dict[str, int]:
    try:
        return dict(json.loads(db.get_setting("gains_accounts", "") or "{}"))
    except (ValueError, TypeError):
        return {}


def choose_account(file: str, account_id: int) -> None:
    db.set_setting("gains_accounts", json.dumps({**_chosen(), file: int(account_id)}))


def account_for(name: str, file: str, sells: list[dict]) -> int | None:
    """The account a report is for: the one chosen for this file, else the one whose last 4 digits are in its name."""
    acc = db.accounts_df()
    picked = _chosen().get(file)
    if picked in set(acc["id"]):
        return int(picked)
    by_l4 = {normalize_last4(n): int(i) for i, n in zip(acc["id"], acc["number"]) if normalize_last4(n)}
    parts = re.findall(r"(?<!\d)\d{4}(?!\d)", name)
    years = {d[:4] for s in sells for d in s["days"]}
    ids = {by_l4[p] for p in parts if p in by_l4 and (p not in years or parts.count(p) > 1)}  # "2026-gains.xlsx": that's the year
    return ids.pop() if len(ids) == 1 else None


# ---------- matching and saving ----------
def match(sells: list[dict], account_id: int) -> dict:
    """{'gains': [(entry id, gain)], 'had': how many have one already, 'left': the sells that fit no entry}."""
    with db.connect() as c:
        have = [dict(r) for r in c.execute("SELECT id, day, symbol, amount, shares, gain FROM activity "
                                           "WHERE type = 'sell' AND hidden = 0 AND account_id = ?", (int(account_id),))]

    def apart(s: dict, e: dict) -> int:
        return min(activity._days_apart(d, e["day"]) for d in s["days"])

    def fits(s: dict, e: dict) -> bool:
        if share_class(s["symbol"]) != share_class(e["symbol"]) or apart(s, e) > activity.TRADE_DAYS:
            return False
        if abs(s["amount"] - float(e["amount"])) > max(0.05, 0.005 * s["amount"]):  # fees can be counted differently
            return False
        return not e["shares"] or abs(s["shares"] - float(e["shares"])) <= 1e-4

    gains, had, left = [], 0, []
    pairs = sorted(((apart(s, e), abs(s["amount"] - float(e["amount"])), i, e["id"]) for i, s in enumerate(sells) for e in have if fits(s, e)))
    entry, used, done = {e["id"]: e for e in have}, set(), set()
    for _, _, i, eid in pairs:  # the closest ones first
        if i in done or eid in used:
            continue
        done.add(i)
        used.add(eid)
        if entry[eid]["gain"] is not None:
            had += 1
        elif sells[i]["gain"] <= float(entry[eid]["amount"]):
            gains.append((int(eid), sells[i]["gain"]))
        else:
            left.append(sells[i])
    left += [s for i, s in enumerate(sells) if i not in done]
    return {"gains": gains, "had": had, "left": sorted(left, key=lambda s: s["days"])}


def left_text(left: list[dict]) -> str:
    """What to say about the sells that fit no entry."""
    def one(s: dict) -> str:
        d = pd.Timestamp(s["days"][0])
        return f"{s['symbol']} on {d:%b} {d.day}, {d.year}"

    more = f" and {len(left) - 6} more" if len(left) > 6 else ""
    return (f"{len(left)} sell{'s' if len(left) > 1 else ''} in the report didn't match one on the Activity tab, so nothing was filled in "
            f"for {'them' if len(left) > 1 else 'it'}: {', '.join(one(s) for s in left[:6])}{more}.")


def _waiting() -> dict[str, str | None]:
    """{file: the import that filled some of its gains, or None}, for the reports with sells that matched nothing."""
    try:
        return dict(json.loads(db.get_setting("gains_waiting", "") or "{}"))
    except (ValueError, TypeError):
        return {}


def try_again(file: str) -> bool:
    """Whether new sells are a reason to read a report again: some of its sells matched nothing, and its import wasn't undone."""
    waiting = _waiting()
    if file not in waiting:
        return False
    batch = waiting[file]
    return batch is None or bool(db.get_setting(f"gains:{batch}", ""))


def import_data(data: bytes, name: str, file: str, mtime: float, account_id: int | None = None, again: bool = False) -> dict:
    """Read a report and fill in the gains. Returns {'file', 'ok', 'message', 'warnings', 'added'}, like activity.import_data.

    `again` is for a report that was read before: only remembered when it fills in something new."""
    sells = parse(data)
    acct = account_id if account_id is not None else account_for(name, file, sells)
    empty = pd.DataFrame()
    if acct is None:
        msg = f"{name} has realized gains, but not the account they're for. Choose it in [Settings > Import](?go=settings-import)."
        activity.save_import(empty, file, mtime, msg, unknown=1, read=False)
        return {"file": file, "ok": False, "message": msg, "warnings": [], "added": 0}
    who = dict(zip(db.accounts_df()["id"], db.accounts_df()["name"]))[acct]
    m = match(sells, acct)
    n = len(m["gains"])
    msg = f"Imported {name}: " + (f"added the realized gain to {n} sell{'s' if n > 1 else ''} in {who}" if n else f"no new realized gains for {who}")
    msg += f", {m['had']} already had one." if m["had"] else "."
    if n or not again:
        empty.attrs["gains"] = m["gains"]
        # read=False: it says nothing about deposits, and activity.save_import() goes by the last file that could have
        batch = activity.save_import(empty, file, mtime, msg, read=False)
        waiting = {k: v for k, v in _waiting().items() if k != file}
        if m["left"]:
            waiting[file] = batch if n else None
        db.set_setting("gains_waiting", json.dumps(waiting))
    return {"file": file, "ok": True, "message": msg, "warnings": [left_text(m["left"])] if m["left"] else [], "added": n}
