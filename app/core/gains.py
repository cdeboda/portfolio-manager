"""Robinhood's realized gain/loss report (an Excel file, one per account and year): fills in the realized gain of sells that are
already on the Activity tab. It never adds a sell, and never changes a gain that's there by itself: when the report has another one, the user chooses (answer()).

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
from .words import count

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
    """{'gains': [(entry id, gain)], 'had': how many have one already, 'changed': the ones of those with another gain in the report,
    'split': the sells placed as more than one order, 'left': the sells that fit no entry}."""
    with db.connect() as c:
        have = [dict(r) for r in c.execute("SELECT id, day, account_id, symbol, amount, shares, gain FROM activity "
                                           "WHERE type = 'sell' AND hidden = 0 AND account_id = ?", (int(account_id),))]

    def apart(s: dict, e: dict) -> int:
        return min(activity._days_apart(d, e["day"]) for d in s["days"])

    def fits(s: dict, e: dict) -> bool:
        if share_class(s["symbol"]) != share_class(e["symbol"]) or apart(s, e) > activity.TRADE_DAYS:
            return False
        if abs(s["amount"] - float(e["amount"])) > max(0.05, 0.005 * s["amount"]):  # fees can be counted differently
            return False
        return not e["shares"] or abs(s["shares"] - float(e["shares"])) <= 1e-4

    gains, had, left, changed, split = [], 0, [], [], []

    def take(e: dict, gain: float) -> None:
        nonlocal had
        if e["gain"] is None:
            gains.append((int(e["id"]), gain))
            return
        had += 1
        if abs(float(e["gain"]) - gain) > 0.005:
            changed.append({**{k: e[k] for k in ("id", "day", "account_id", "symbol", "amount")}, "was": float(e["gain"]), "gain": gain})

    pairs = sorted(((apart(s, e), abs(s["amount"] - float(e["amount"])), i, e["id"]) for i, s in enumerate(sells) for e in have if fits(s, e)))
    entry, used, done = {e["id"]: e for e in have}, set(), set()
    for _, _, i, eid in pairs:  # the closest ones first
        if i in done or eid in used:
            continue
        done.add(i)
        used.add(eid)
        if sells[i]["gain"] <= float(entry[eid]["amount"]):
            take(entry[eid], sells[i]["gain"])
        else:
            left.append(sells[i])
    for s in (s for i, s in enumerate(sells) if i not in done):
        orders = _orders(s, [e for e in have if e["id"] not in used], apart)
        shares = _shared_out(s["gain"], orders) if orders else []
        if not orders or any(g > float(e["amount"]) for e, g in zip(orders, shares)):
            left.append(s)
            continue
        used |= {e["id"] for e in orders}
        split.append(s)
        for e, g in zip(orders, shares):
            take(e, g)
    return {"gains": gains, "had": had, "changed": changed, "split": split, "left": sorted(left, key=lambda s: s["days"])}


def _orders(s: dict, free: list[dict], apart) -> list[dict]:
    """The entries of one day that are together this sell: the report adds up orders for the same ticker on the same day."""
    days: dict[str, list[dict]] = {}
    for e in free:
        if share_class(s["symbol"]) == share_class(e["symbol"]) and e["shares"] and apart(s, e) <= activity.TRADE_DAYS:
            days.setdefault(e["day"], []).append(e)
    for es in sorted(days.values(), key=lambda es: apart(s, es[0])):
        if (len(es) > 1 and abs(sum(float(e["shares"]) for e in es) - s["shares"]) <= 1e-4 * len(es)
                and abs(sum(float(e["amount"]) for e in es) - s["amount"]) <= max(0.05 * len(es), 0.005 * s["amount"])):
            return sorted(es, key=lambda e: e["id"])
    return []


def _shared_out(gain: float, orders: list[dict]) -> list[float]:
    """One gain over the orders it's for, by amount. An order that has its gain keeps it, and the others share the rest. When all have
    one and together they're this gain, they're right."""
    known = [e for e in orders if e["gain"] is not None]
    if len(known) == len(orders):
        if abs(sum(float(e["gain"]) for e in known) - gain) <= 0.005 * len(orders):
            return [float(e["gain"]) for e in orders]
        known = []
    rest = [e for e in orders if e not in known]
    left, total, out = round(gain - sum(float(e["gain"]) for e in known), 2), sum(float(e["amount"]) for e in rest), {}
    for e in rest[:-1]:
        out[e["id"]] = round(left * float(e["amount"]) / total, 2)
    out[rest[-1]["id"]] = round(left - sum(out.values()), 2)
    return [out.get(e["id"], e["gain"]) for e in orders]


def split_text(split: list[dict]) -> str:
    who = ", ".join(dict.fromkeys(s["symbol"] for s in split))
    return (f"{who} was sold in more than one order on a day. The report has one gain for them together, so it's shared out by amount: "
            "the total is right, but each order's part is an estimate.")


# ---------- gains that are different in a newer report ----------
def _saved(key: str) -> list[dict]:
    try:
        return list(json.loads(db.get_setting(key, "") or "[]"))
    except (ValueError, TypeError):
        return []


def _what(x: dict) -> tuple:
    return x["id"], x["day"], x["symbol"], round(float(x["amount"]), 2), round(float(x["gain"]), 2)


def changed_text(changed: list[dict]) -> str:
    return f"{count(len(changed), 'sell')} {'has' if len(changed) == 1 else 'have'} a different realized gain in the report."


def _ask(new: list[dict]) -> int:
    """Remember the sells to ask about, but not ones where the user kept theirs. Returns how many of `new` are asked."""
    kept = {_what(x) for x in _saved("gains_kept")}
    new = [x for x in new if _what(x) not in kept]
    if new:
        ids = {x["id"] for x in new}
        db.set_setting("gains_changed", json.dumps([*(x for x in _saved("gains_changed") if x["id"] not in ids), *new]))
    return len(new)


def changed() -> list[dict]:
    """The sells to ask about: id, day, account_id, symbol, amount, was, gain. Not ones that were edited or deleted since."""
    ask = _saved("gains_changed")
    if not ask:
        return []
    with db.connect() as c:
        now = {r["id"]: dict(r) for r in c.execute("SELECT id, day, account_id, symbol, amount, gain FROM activity WHERE type = 'sell' AND hidden = 0")}
    return [x for x in ask if x["id"] in now and all(now[x["id"]][k] == x[k] for k in ("day", "account_id", "symbol", "amount"))
            and now[x["id"]]["gain"] == x["was"]]


def answer(asked: list[int], use: list[int]) -> None:
    """Give the sells in `use` the report's gain, and keep the others of `asked` as they are. Undo the last import takes it back."""
    ask = [x for x in changed() if x["id"] in asked]
    take = [x for x in ask if x["id"] in use]

    def put(c, batch: str) -> None:
        for x in take:
            c.execute("UPDATE activity SET gain = ? WHERE id = ?", (x["gain"], x["id"]))
        log = [dict(id=x["id"], was={"gain": x["was"]}, now={"gain": x["gain"]}) for x in take]
        c.execute("INSERT INTO settings(key, value) VALUES (?, ?)", (f"rebuilt:{batch}", json.dumps(log)))  # as a rebuild does, for undo_import

    if take:
        activity.save_import(pd.DataFrame(), "gain changes", 0.0, f"Changed the realized gain of {count(len(take), 'sell')} to the report's.",
                             read=False, then=put)
    db.set_setting("gains_kept", json.dumps([*_saved("gains_kept"), *(x for x in ask if x["id"] not in use)][-500:]))
    db.set_setting("gains_changed", json.dumps([x for x in _saved("gains_changed") if x["id"] not in asked]))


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
        return {"file": file, "ok": False, "message": msg, "warnings": [], "added": 0, "changed": 0}
    who = dict(zip(db.accounts_df()["id"], db.accounts_df()["name"]))[acct]
    m = match(sells, acct)
    n = len(m["gains"])
    msg = f"Imported {name}: " + (f"added the realized gain to {n} sell{'s' if n > 1 else ''} in {who}" if n else f"no new realized gains for {who}")
    msg += f", {m['had']} already had one." if m["had"] else "."
    asked = _ask(m["changed"])
    if asked:
        msg += f" {count(asked, 'sell')} {'has' if asked == 1 else 'have'} a different gain in the report: choose which to keep on the [Activity tab](?go=tab-activity)."
    if m["split"] and n:
        msg += " " + split_text(m["split"])
    if n or not again:
        empty.attrs["gains"] = m["gains"]
        # read=False: it says nothing about deposits, and activity.save_import() goes by the last file that could have
        batch = activity.save_import(empty, file, mtime, msg, read=False)
        waiting = {k: v for k, v in _waiting().items() if k != file}
        if m["left"]:
            waiting[file] = batch if n else None
        db.set_setting("gains_waiting", json.dumps(waiting))
    return {"file": file, "ok": True, "message": msg, "warnings": [left_text(m["left"])] if m["left"] else [], "added": n, "changed": asked}
