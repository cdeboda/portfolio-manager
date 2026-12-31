"""SQLite storage for accounts, holdings, groups, targets and settings."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from .classify import share_class

DEFAULT_DB = Path(__file__).resolve().parent.parent / "portfolio.db"
CASH_GROUP = "Cash"  # legacy: before update #6 this group also held uninvested cash
CASH_EQUIV = "Cash Equivalents"  # optional group for cash-like funds such as SGOV
# Symbols brokers use for uninvested cash. These rows become the account's cash, not a holding.
CASH_SYMBOLS = ("CASH", "$CASH", "USD", "CASH & SWEEP", "CASH AND SWEEP", "CURRENCY")
COMBINED_SCOPE = "combined"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    number      TEXT,
    tax_type    TEXT NOT NULL CHECK (tax_type IN ('taxable', 'roth')),
    excluded    INTEGER NOT NULL DEFAULT 0,
    cash        REAL NOT NULL DEFAULT 0,
    goal_name   TEXT,
    goal_amount REAL,
    goal_date   TEXT,
    target_by   TEXT NOT NULL DEFAULT 'group',  -- 'group' or 'ticker'
    tax_deferred INTEGER NOT NULL DEFAULT 0,    -- 1: a Traditional IRA (see _tax_columns)
    whole_shares INTEGER NOT NULL DEFAULT 0     -- 1: suggested trades are in whole shares
);
CREATE TABLE IF NOT EXISTS holdings (
    id         INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    symbol     TEXT NOT NULL,
    shares     REAL NOT NULL,
    price      REAL NOT NULL,
    avg_cost   REAL,
    UNIQUE (account_id, symbol)
);
CREATE TABLE IF NOT EXISTS groups (
    name             TEXT PRIMARY KEY,
    preferred_symbol TEXT
);
CREATE TABLE IF NOT EXISTS symbol_groups (
    symbol     TEXT PRIMARY KEY,
    group_name TEXT NOT NULL REFERENCES groups(name) ON UPDATE CASCADE ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS targets (
    scope      TEXT NOT NULL,           -- 'acct:<id>' or 'combined'
    group_name TEXT NOT NULL REFERENCES groups(name) ON UPDATE CASCADE ON DELETE CASCADE,
    pct        REAL NOT NULL,
    PRIMARY KEY (scope, group_name)
);
CREATE TABLE IF NOT EXISTS ticker_targets (
    scope  TEXT NOT NULL,               -- 'acct:<id>' or 'combined'
    symbol TEXT NOT NULL,               -- a ticker, or 'Cash'
    pct    REAL NOT NULL,
    PRIMARY KEY (scope, symbol)
);
CREATE TABLE IF NOT EXISTS pending_holdings (   -- imported rows that matched no account, waiting to be assigned
    id       INTEGER PRIMARY KEY,
    symbol   TEXT NOT NULL,
    shares   REAL NOT NULL,
    price    REAL NOT NULL,
    avg_cost REAL,
    source   TEXT                          -- the account name / last 4 the file gave, if any
);
CREATE TABLE IF NOT EXISTS account_links (   -- an account name from a file -> the account its rows go to
    label      TEXT PRIMARY KEY COLLATE NOCASE,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    added      TEXT
);
CREATE TABLE IF NOT EXISTS value_history (   -- each account's value once a day, for the Overview chart
    day        TEXT NOT NULL,                 -- YYYY-MM-DD, the PC's local date
    account_id INTEGER NOT NULL,              -- no foreign key: a deleted account's past values still count
    name       TEXT,
    invested   REAL NOT NULL,
    cash       REAL NOT NULL,
    PRIMARY KEY (day, account_id)
);
CREATE TABLE IF NOT EXISTS activity (   -- money moved in or out, earnings, trades and fees (core/activity.py)
    id         INTEGER PRIMARY KEY,
    day        TEXT NOT NULL,              -- YYYY-MM-DD, when it happened
    account_id INTEGER NOT NULL,           -- no foreign key, like value_history
    type       TEXT NOT NULL,
    amount     REAL NOT NULL,              -- the type says which way the money went
    symbol     TEXT,
    note       TEXT,
    counts_day TEXT,                       -- the day it counts from in the graph, if chosen by hand
    seen       TEXT,                       -- it can't count before this day (it was missing from an earlier import)
    ref        TEXT,                       -- the broker's own id
    batch      TEXT,                       -- the import that added it
    file_key   TEXT,                       -- how the file had it, so editing it doesn't bring it back
    hidden     INTEGER NOT NULL DEFAULT 0, -- an imported entry that was deleted (2: it may repeat one and waits for an answer)
    shares     REAL,                       -- buys and sells
    gain       REAL,                       -- a sell's realized gain; empty when it isn't known
    undo       TEXT                        -- what it replaced in a saved entry (JSON) so that undoing the import can put it back
);
CREATE TABLE IF NOT EXISTS activity_imports (
    batch    TEXT PRIMARY KEY,             -- date and time
    day      TEXT NOT NULL,
    file     TEXT NOT NULL,
    mtime    REAL NOT NULL,
    summary  TEXT,
    unknown  INTEGER NOT NULL DEFAULT 0,   -- rows left out because their account doesn't exist
    accounts TEXT,
    read     INTEGER NOT NULL DEFAULT 1    -- 0 when the file couldn't be read or the import was undone
);
CREATE TABLE IF NOT EXISTS account_updates (   -- the days an account's holdings or cash were imported or edited
    account_id INTEGER NOT NULL,
    day        TEXT NOT NULL,
    PRIMARY KEY (account_id, day)
);
-- (WHERE NOT EXISTS: the conflict rule of the statement that fires a trigger would override INSERT OR IGNORE)
CREATE TRIGGER IF NOT EXISTS updated_cash AFTER UPDATE OF cash ON accounts WHEN OLD.cash IS NOT NEW.cash
    BEGIN INSERT INTO account_updates SELECT NEW.id, date('now', 'localtime') WHERE NOT EXISTS
        (SELECT 1 FROM account_updates WHERE account_id = NEW.id AND day = date('now', 'localtime')); END;
CREATE TRIGGER IF NOT EXISTS updated_holding AFTER UPDATE OF shares ON holdings
    BEGIN INSERT INTO account_updates SELECT NEW.account_id, date('now', 'localtime') WHERE NOT EXISTS
        (SELECT 1 FROM account_updates WHERE account_id = NEW.account_id AND day = date('now', 'localtime')); END;
CREATE TRIGGER IF NOT EXISTS added_holding AFTER INSERT ON holdings
    BEGIN INSERT INTO account_updates SELECT NEW.account_id, date('now', 'localtime') WHERE NOT EXISTS
        (SELECT 1 FROM account_updates WHERE account_id = NEW.account_id AND day = date('now', 'localtime')); END;
CREATE TRIGGER IF NOT EXISTS deleted_holding AFTER DELETE ON holdings
    BEGIN INSERT INTO account_updates SELECT OLD.account_id, date('now', 'localtime') WHERE NOT EXISTS
        (SELECT 1 FROM account_updates WHERE account_id = OLD.account_id AND day = date('now', 'localtime')); END;
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

DEFAULT_SETTINGS = {
    "drift_threshold": "5.0",  # percentage points
    "min_trade": "25",  # dollars
}


# How the app looks is the same in every profile, so these are kept in the first profile's database
SHARED_SETTINGS = ("theme", "theme_color", "font_size", "check_updates")
_profile_path = None  # set by the app: returns the database of the profile being used


def main_path() -> str:
    """The first profile's database."""
    return os.environ.get("PORTFOLIO_DB", str(DEFAULT_DB))


def use_profiles(path) -> None:
    global _profile_path
    _profile_path = path


def db_path() -> str:
    """The database of the profile being used."""
    return _profile_path() if _profile_path else main_path()


def _settings_path(key: str) -> str:
    return main_path() if key in SHARED_SETTINGS else db_path()


@contextmanager
def connect(path: str | None = None):
    conn = sqlite3.connect(path or db_path())
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(path: str | None = None) -> None:
    """Create tables and seed starter groups on first run. A new install starts with no accounts."""
    with connect(path) as c:
        c.executescript(SCHEMA)
        _migrate(c)
        _start_activity(c)
        _note_account_ids(c)
        _drop_orphan_targets(c)
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        if c.execute("SELECT value FROM settings WHERE key = 'accounts_checked'").fetchone() is None:
            # Getting started's "Check accounts" step: an install that already has accounts counts as checked
            has = c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] > 0
            c.execute("INSERT INTO settings(key, value) VALUES ('accounts_checked', ?)", ("1" if has else "0",))
        if c.execute("SELECT COUNT(*) FROM groups").fetchone()[0] == 0:
            c.executemany(
                "INSERT INTO groups(name, preferred_symbol) VALUES (?, ?)",
                [("US Stocks", None), ("International Stocks", None), ("Bonds", None), (CASH_EQUIV, None)],
            )
            c.executemany(
                "INSERT OR IGNORE INTO symbol_groups(symbol, group_name) VALUES (?, ?)",
                [("SGOV", CASH_EQUIV)],
            )


def _migrate(c) -> None:
    """Bring a database made by an older version up to date without touching its data."""
    cols = {r["name"] for r in c.execute("PRAGMA table_info(accounts)")}
    if "target_by" not in cols:
        c.execute("ALTER TABLE accounts ADD COLUMN target_by TEXT NOT NULL DEFAULT 'group'")
    for col in ("tax_deferred", "whole_shares"):  # new in 1.19.0
        if col not in cols:
            c.execute(f"ALTER TABLE accounts ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
    cols = {r["name"] for r in c.execute("PRAGMA table_info(activity)")}
    for col in ("shares", "gain"):  # new in 1.14.0
        if col not in cols:
            c.execute(f"ALTER TABLE activity ADD COLUMN {col} REAL")
    if "undo" not in cols:  # new in 1.19.0
        c.execute("ALTER TABLE activity ADD COLUMN undo TEXT")
    # Older versions imported a CASH row as a ticker. Move it into the account's cash (totals stay the same).
    q = ",".join("?" * len(CASH_SYMBOLS))
    for r in c.execute(
        f"SELECT account_id, SUM(shares * CASE WHEN price > 0 THEN price ELSE 1 END) AS v "
        f"FROM holdings WHERE upper(symbol) IN ({q}) GROUP BY account_id", CASH_SYMBOLS
    ).fetchall():
        c.execute("UPDATE accounts SET cash = COALESCE(cash, 0) + ? WHERE id = ?", (r["v"], r["account_id"]))
    c.execute(f"DELETE FROM holdings WHERE upper(symbol) IN ({q})", CASH_SYMBOLS)
    c.execute(f"DELETE FROM symbol_groups WHERE upper(symbol) IN ({q})", CASH_SYMBOLS)
    c.execute(f"DELETE FROM ticker_targets WHERE upper(symbol) IN ({q})", CASH_SYMBOLS)  # cash is never a target
    # Update #6: uninvested cash is no longer part of targets. Drop old Cash targets once and rename
    # the Cash group to Cash Equivalents (it now only holds cash-like funds such as SGOV).
    done = c.execute("SELECT value FROM settings WHERE key = 'cash_v2'").fetchone()
    if not done:
        c.execute("DELETE FROM ticker_targets WHERE symbol = ?", (CASH_GROUP,))
        c.execute("DELETE FROM targets WHERE group_name = ?", (CASH_GROUP,))
        has_equiv = c.execute("SELECT 1 FROM groups WHERE name = ?", (CASH_EQUIV,)).fetchone()
        if has_equiv:
            c.execute("UPDATE symbol_groups SET group_name = ? WHERE group_name = ?", (CASH_EQUIV, CASH_GROUP))
            c.execute("DELETE FROM groups WHERE name = ?", (CASH_GROUP,))
        else:
            c.execute("UPDATE groups SET name = ? WHERE name = ?", (CASH_EQUIV, CASH_GROUP))
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('cash_v2', '1')")


def _start_activity(c) -> None:
    """Once, when activity is new to this database: the past days an account was updated, as far as its cash shows."""
    if c.execute("SELECT 1 FROM settings WHERE key = 'activity_since'").fetchone():
        return
    c.execute("INSERT INTO settings(key, value) VALUES ('activity_since', date('now', 'localtime'))")
    last: dict[int, float] = {}
    for r in c.execute("SELECT day, account_id, cash FROM value_history ORDER BY day").fetchall():
        if r["account_id"] in last and abs(last[r["account_id"]] - r["cash"]) >= 0.005:
            c.execute("INSERT OR IGNORE INTO account_updates VALUES (?, ?)", (r["account_id"], r["day"]))
        last[r["account_id"]] = r["cash"]


def _note_account_ids(c) -> int:
    """Remember the highest account id ever used, and return it. SQLite would give a new account the id of a
    deleted one, and with it that account's targets and value history."""
    row = c.execute("SELECT value FROM settings WHERE key = 'last_account_id'").fetchone()
    high = int(row["value"]) if row else 0
    for sql in ("SELECT MAX(id) FROM accounts", "SELECT MAX(account_id) FROM value_history",
                "SELECT MAX(CAST(substr(scope, 6) AS INTEGER)) FROM targets WHERE scope LIKE 'acct:%'",
                "SELECT MAX(CAST(substr(scope, 6) AS INTEGER)) FROM ticker_targets WHERE scope LIKE 'acct:%'"):
        high = max(high, int(c.execute(sql).fetchone()[0] or 0))
    c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('last_account_id', ?)", (str(high),))
    return high


def _new_account_id(c) -> int:
    """The id for an account about to be added: never one that was used before."""
    new = _note_account_ids(c) + 1
    c.execute("UPDATE settings SET value = ? WHERE key = 'last_account_id'", (str(new),))
    return new


def _drop_orphan_targets(c) -> None:
    """Delete the targets of accounts that no longer exist."""
    for table in ("targets", "ticker_targets"):
        c.execute(f"DELETE FROM {table} WHERE scope LIKE 'acct:%' AND scope NOT IN (SELECT 'acct:' || id FROM accounts)")


# ---------- settings ----------

def get_setting(key: str, default: str | None = None) -> str | None:
    with connect(_settings_path(key)) as c:
        row = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value) -> None:
    with connect(_settings_path(key)) as c:
        c.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


# ---------- accounts ----------

TAX_TYPES = ("taxable", "traditional", "roth")


def _tax_columns(tax_type) -> tuple[str, int]:
    """How a tax type is saved: (tax_type, tax_deferred). The table's tax_type only allows taxable and roth, so a Traditional
    IRA is saved as roth (no tax on its trades either) with tax_deferred on. Changing that rule would mean rebuilding the table
    that every holding hangs on, and this way an older version still opens the database."""
    return ("roth", 1) if tax_type == "traditional" else (tax_type if tax_type in TAX_TYPES else "taxable", 0)


def accounts_df() -> pd.DataFrame:
    """Every account. tax_type is one of TAX_TYPES."""
    with connect() as c:
        df = pd.read_sql_query("SELECT * FROM accounts ORDER BY excluded, id", c)
    df["tax_type"] = df["tax_type"].mask((df["tax_type"] == "roth") & (df["tax_deferred"] == 1), "traditional")
    return df.drop(columns="tax_deferred")


def save_accounts(df: pd.DataFrame) -> None:
    """Upsert accounts edited in the UI. Rows without an id are inserted.

    Without goal columns in df (the Accounts table no longer shows them), existing goals are left as they are."""
    if "goal_name" not in df.columns:
        cur = accounts_df().set_index("id")[["goal_name", "goal_amount", "goal_date"]]
        df = df.join(cur, on="id") if "id" in df.columns else df.assign(goal_name=None, goal_amount=None, goal_date=None)
    with connect() as c:
        keep_ids = []
        for r in df.to_dict("records"):
            name = str(r.get("name") or "").strip()
            if not name:
                continue
            vals = (
                name,
                (str(r["number"]).strip() or None) if pd.notna(r.get("number")) else None,
                *_tax_columns(r.get("tax_type")),
                int(bool(r.get("excluded"))) if pd.notna(r.get("excluded")) else 0,
                float(r["cash"]) if pd.notna(r.get("cash")) else 0.0,
                r.get("goal_name") if pd.notna(r.get("goal_name")) else None,
                float(r["goal_amount"]) if pd.notna(r.get("goal_amount")) else None,
                str(r["goal_date"])[:10] if pd.notna(r.get("goal_date")) and r.get("goal_date") else None,
            )
            if pd.notna(r.get("id")):
                c.execute(
                    """UPDATE accounts SET name=?, number=?, tax_type=?, tax_deferred=?, excluded=?, cash=?,
                       goal_name=?, goal_amount=?, goal_date=? WHERE id=?""",
                    (*vals, int(r["id"])),
                )
                keep_ids.append(int(r["id"]))
            else:
                new_id = _new_account_id(c)
                c.execute(
                    """INSERT INTO accounts(id, name, number, tax_type, tax_deferred, excluded, cash, goal_name, goal_amount, goal_date)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (new_id, *vals),
                )
                keep_ids.append(new_id)
            if "whole_shares" in df.columns:
                whole = r.get("whole_shares")
                c.execute("UPDATE accounts SET whole_shares = ? WHERE id = ?", (int(pd.notna(whole) and bool(whole)), keep_ids[-1]))
        _note_account_ids(c)  # before deleting, so the deleted accounts' ids aren't used again
        q = ",".join("?" * len(keep_ids))
        c.execute(f"DELETE FROM accounts WHERE id NOT IN ({q})", keep_ids)
        _drop_orphan_targets(c)


def add_account(name: str, number: str | None = None, tax_type: str = "taxable") -> int:
    """Create one account and return its id."""
    with connect() as c:
        new_id = _new_account_id(c)
        c.execute("INSERT INTO accounts(id, name, number, tax_type, tax_deferred, excluded, cash) VALUES (?,?,?,?,?,0,0)",
                  (new_id, name.strip(), number or None, *_tax_columns(tax_type)))
        return new_id


def save_goals(df: pd.DataFrame) -> None:
    """Set goal name, amount and date for existing accounts (rows need an id)."""
    with connect() as c:
        for r in df.to_dict("records"):
            if pd.isna(r.get("id")):
                continue
            amt = float(r["goal_amount"]) if pd.notna(r.get("goal_amount")) else None
            name = str(r["goal_name"]).strip() if pd.notna(r.get("goal_name")) and str(r.get("goal_name")).strip() else None
            date = str(r["goal_date"])[:10] if pd.notna(r.get("goal_date")) and r.get("goal_date") else None
            c.execute("UPDATE accounts SET goal_name=?, goal_amount=?, goal_date=? WHERE id=?",
                      (name, amt if amt and amt > 0 else None, date, int(r["id"])))


def find_account(key: str) -> int | None:
    """Match an account by number (e.g. '1234') or name, case-insensitive."""
    key = str(key).strip()
    if not key:
        return None
    with connect() as c:
        row = c.execute(
            "SELECT id FROM accounts WHERE number = ? OR lower(name) = lower(?) LIMIT 1", (key, key)
        ).fetchone()
        if row:
            return row["id"]
        # also accept "...1234" style masked numbers
        digits = "".join(ch for ch in key if ch.isdigit())
        if len(digits) >= 4:
            row = c.execute("SELECT id FROM accounts WHERE number = ?", (digits[-4:],)).fetchone()
            if row:
                return row["id"]
    return None


# ---------- holdings ----------

def holdings_df(account_id: int | None = None) -> pd.DataFrame:
    sql = """SELECT h.id, h.account_id, a.name AS account, h.symbol, h.shares, h.price, h.avg_cost,
                    COALESCE(sg.group_name, 'Unassigned') AS "group"
             FROM holdings h JOIN accounts a ON a.id = h.account_id
             LEFT JOIN symbol_groups sg ON sg.symbol = h.symbol"""
    params: tuple = ()
    if account_id is not None:
        sql += " WHERE h.account_id = ?"
        params = (account_id,)
    sql += " ORDER BY a.id, h.symbol"
    with connect() as c:
        df = pd.read_sql_query(sql, c, params=params)
    df["value"] = df["shares"] * df["price"]
    return df


def _note_holdings(c, account_id: int) -> None:
    """Remember that an account's shares were imported or changed today (account_updates also counts cash)."""
    c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, date('now', 'localtime'))", (f"holdings_day:{account_id}",))


def holdings_days() -> dict[int, str]:
    """{account id: the day its shares were last imported or changed}. Until that's known, the last day anything in it was."""
    with connect() as c:
        days = {int(r["account_id"]): r["d"] for r in c.execute("SELECT account_id, MAX(day) AS d FROM account_updates GROUP BY account_id")}
        for r in c.execute("SELECT key, value FROM settings WHERE key LIKE 'holdings_day:%'"):
            days[int(r["key"].split(":")[1])] = r["value"]
    return days


def replace_holdings(account_id: int, df: pd.DataFrame, fill_missing: bool = False) -> int:
    """Replace every holding in one account with the rows in df (symbol, shares, price, avg_cost).

    CASH rows set the account's cash instead of becoming a holding. With `fill_missing` (imports), a row with
    no price or average cost keeps the one already saved for that ticker."""
    rows = _clean_holding_rows(df)
    cash = cash_total(df)
    with connect() as c:
        if fill_missing:
            rows = [_fill_from_saved(c, account_id, r) for r in rows]
        if cash is not None:
            before = c.execute("SELECT cash FROM accounts WHERE id = ?", (account_id,)).fetchone()
            cash = (cash, cash - float(before["cash"] or 0) if before else 0.0)
            c.execute("UPDATE accounts SET cash = ? WHERE id = ?", (cash[0], account_id))
        had = {r["symbol"]: r["shares"] for r in c.execute("SELECT symbol, shares FROM holdings WHERE account_id = ?", (account_id,))}
        if fill_missing or had != {r[0]: r[1] for r in rows}:  # an import, or an edit of more than prices and costs
            _note_holdings(c, account_id)
        if fill_missing:
            _note_moved(c, account_id, rows, cash)
        c.execute("DELETE FROM holdings WHERE account_id = ?", (account_id,))
        c.executemany(
            "INSERT INTO holdings(account_id, symbol, shares, price, avg_cost) VALUES (?,?,?,?,?)",
            [(account_id, *r) for r in rows],
        )
    return len(rows)


def _note_moved(c, account_id: int, rows: list[tuple], cash: tuple[float, float] | None) -> None:
    """Remember how much more (or less) an import put in an account than it had, apart from price changes, so that a missing
    deposit can be asked about (activity.unexplained). `rows` are the new holdings, not saved yet; `cash` is the new cash and
    its change, or None when the file doesn't say it. Kept in settings as moved:<account>:<day>."""
    old = {r["symbol"]: (float(r["shares"]), float(r["price"] or 0)) for r in c.execute("SELECT symbol, shares, price FROM holdings WHERE account_id = ?", (account_id,))}
    had_cash = float(c.execute("SELECT cash FROM accounts WHERE id = ?", (account_id,)).fetchone()["cash"] or 0) - (cash[1] if cash else 0.0)
    base = sum(n * p for n, p in old.values()) + had_cash
    if not old or base <= 0:  # its first holdings aren't a deposit
        return
    new, moved = {r[0]: (r[1], r[2]) for r in rows}, 0.0
    for s in {*old, *new}:
        (n0, p0), (n1, p1) = old.get(s, (0.0, 0.0)), new.get(s, (0.0, 0.0))
        if n0 and n1 and max(n0, n1) / min(n0, n1) >= 1.2 and p0 and abs(n1 * p1 / (n0 * p0) - 1) < 0.1:
            continue  # a split: more shares, worth the same
        moved += (n1 - n0) * (p1 or p0)
    if cash:
        moved += cash[1]
    else:  # it can have paid for the buys, or hold what the sells brought
        moved = max(moved - had_cash, 0.0)
    if abs(moved) < 0.005:
        return
    key = f"moved:{account_id}:{date.today():%Y-%m-%d}"
    before = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    prev = c.execute("SELECT MAX(day) AS d FROM account_updates WHERE account_id = ? AND day < date('now', 'localtime')", (account_id,)).fetchone()["d"]
    if before:
        was = json.loads(before["value"])
    else:
        was = dict(moved=0.0, base=round(base, 2), prev=prev)
    c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (key, json.dumps({**was, "moved": round(was["moved"] + moved, 2)})))
    c.execute("DELETE FROM settings WHERE key LIKE 'moved:%' AND substr(key, -10) < date('now', '-60 day')")


def _fill_from_saved(c, account_id: int, row: tuple) -> tuple:
    """Fill in a missing price or average cost from what's saved. A price can come from another account."""
    sym, shares, price, cost = row
    old = c.execute("SELECT price, avg_cost FROM holdings WHERE account_id = ? AND symbol = ?", (account_id, sym)).fetchone()
    if price <= 0:
        price = float(old["price"] or 0) if old else 0.0
        if price <= 0:
            other = c.execute("SELECT MAX(price) FROM holdings WHERE symbol = ?", (sym,)).fetchone()[0]
            price = float(other or 0)
    if cost is None and old:
        cost = old["avg_cost"]
    return sym, shares, price, cost


def upsert_holdings(account_id: int, df: pd.DataFrame, imported: bool = False) -> int:
    """Add rows to an account, or update the tickers it has. A missing price or average cost keeps the saved one. With
    `imported`, money it brought that no entry explains is asked about (see _note_moved)."""
    rows = _clean_holding_rows(df)
    cash = cash_total(df)
    with connect() as c:
        rows = [_fill_from_saved(c, account_id, r) for r in rows]
        moved = None
        if cash is not None:
            before = c.execute("SELECT cash FROM accounts WHERE id = ?", (account_id,)).fetchone()
            moved = (cash, cash - float(before["cash"] or 0) if before else 0.0)
            c.execute("UPDATE accounts SET cash = ? WHERE id = ?", (cash, account_id))
        if imported:
            listed = {r[0] for r in rows}
            others = [tuple(r) for r in c.execute("SELECT symbol, shares, price, avg_cost FROM holdings WHERE account_id = ?", (account_id,)) if r["symbol"] not in listed]
            _note_moved(c, account_id, [*rows, *others], moved)
        c.executemany(
            """INSERT INTO holdings(account_id, symbol, shares, price, avg_cost) VALUES (?,?,?,?,?)
               ON CONFLICT(account_id, symbol) DO UPDATE SET shares=excluded.shares, price=excluded.price,
               avg_cost=COALESCE(excluded.avg_cost, holdings.avg_cost)""",
            [(account_id, *r) for r in rows],
        )
        if rows:
            _note_holdings(c, account_id)
    return len(rows)


# ---- holdings with no account (from imports) ----
def pending_df() -> pd.DataFrame:
    with connect() as c:
        df = pd.read_sql_query("SELECT id, symbol, shares, price, avg_cost, source FROM pending_holdings ORDER BY id", c)
    df["value"] = df["shares"] * df["price"]
    return df


def save_pending(df: pd.DataFrame, replace: bool = True) -> int:
    """Keep imported rows that matched no account. replace=True swaps out everything held before
    (a re-import of the same file doesn't pile up duplicates). CASH rows are kept as rows here."""
    rows = []
    for r in df.to_dict("records"):
        sym = str(r.get("symbol") or "").strip().upper()
        try:
            shares = float(r.get("shares"))
        except (TypeError, ValueError):
            continue
        if not sym or sym == "NAN" or pd.isna(shares) or shares <= 0:
            continue
        try:
            price = float(r.get("price"))
        except (TypeError, ValueError):
            price = 0.0
        price = 0.0 if pd.isna(price) else price
        cost = r.get("avg_cost")
        cost = float(cost) if cost is not None and pd.notna(cost) and str(cost).strip() != "" else None
        rows.append((sym, shares, price, cost, r.get("source") or None))
    with connect() as c:
        if replace:
            c.execute("DELETE FROM pending_holdings")
        else:  # same symbol from the same source: newest wins
            c.executemany("DELETE FROM pending_holdings WHERE symbol = ? AND COALESCE(source, '') = COALESCE(?, '')",
                          [(r[0], r[4]) for r in rows])
        c.executemany("INSERT INTO pending_holdings(symbol, shares, price, avg_cost, source) VALUES (?,?,?,?,?)", rows)
    return len(rows)


def move_pending(ids: list[int], account_id: int) -> int:
    """Add held rows to an account (adds / updates those symbols; the account's other holdings stay)."""
    p = pending_df()
    p = p[p["id"].isin([int(i) for i in ids])]
    if p.empty:
        return 0
    if (p["symbol"].map(is_cash_symbol)).any():
        cash = cash_total(p)
        with connect() as c:  # held cash adds to the account's cash
            c.execute("UPDATE accounts SET cash = cash + ? WHERE id = ?", (cash or 0.0, account_id))
    n = upsert_holdings(account_id, p[~p["symbol"].map(is_cash_symbol)])
    delete_pending(list(p["id"]))
    return n


def delete_pending(ids: list[int]) -> None:
    with connect() as c:
        c.executemany("DELETE FROM pending_holdings WHERE id = ?", [(int(i),) for i in ids])


def is_cash_symbol(sym) -> bool:
    return str(sym or "").strip().upper() in CASH_SYMBOLS


def cash_total(df: pd.DataFrame) -> float | None:
    """Dollar total of CASH rows (shares x price, price 1 if blank). None when there are no CASH rows."""
    if "symbol" not in df or df.empty:
        return None
    rows = df[df["symbol"].map(is_cash_symbol)]
    if rows.empty:
        return None
    total = 0.0
    for r in rows.to_dict("records"):
        try:
            qty = float(r.get("shares"))
        except (TypeError, ValueError):
            continue
        try:
            price = float(r.get("price"))
        except (TypeError, ValueError):
            price = 1.0
        if pd.isna(qty):
            continue
        total += qty * (price if price and not pd.isna(price) and price > 0 else 1.0)
    return round(total, 2)


def saved_spelling(symbols: pd.Series) -> pd.Series:
    """Tickers from a file as they're already written here: BRK-B becomes BRK.B when that's the one with holdings, targets or
    a group. Otherwise the same shares would lose their target and group whenever a file writes them differently."""
    with connect() as c:
        known = {r[0] for r in c.execute("SELECT symbol FROM holdings UNION SELECT symbol FROM ticker_targets UNION SELECT symbol FROM symbol_groups")}
    by_class = {share_class(s): s for s in sorted(known)}
    return symbols.map(lambda s: s if s in known or not isinstance(s, str) else by_class.get(share_class(s), s))


def _clean_holding_rows(df: pd.DataFrame) -> list[tuple]:
    out: dict[str, tuple] = {}
    for r in df.to_dict("records"):
        sym = str(r.get("symbol") or "").strip().upper()
        if not sym or sym == "NAN" or sym in CASH_SYMBOLS:
            continue
        try:
            shares = float(r.get("shares"))
        except (TypeError, ValueError):
            continue
        try:
            price = float(r.get("price"))
        except (TypeError, ValueError):
            price = 0.0  # unknown price: value shows as $0 until it is filled in
        if pd.isna(price):
            price = 0.0
        if pd.isna(shares) or shares <= 0:
            continue
        cost = r.get("avg_cost")
        cost = float(cost) if cost is not None and pd.notna(cost) and str(cost).strip() != "" else None
        out[sym] = (sym, shares, price, cost)  # last row for a symbol wins
    return list(out.values())


def update_prices(prices: dict[str, float]) -> None:
    with connect() as c:
        c.executemany("UPDATE holdings SET price = ? WHERE symbol = ?", [(p, s) for s, p in prices.items()])


# ---------- groups ----------

def groups_df() -> pd.DataFrame:
    with connect() as c:
        return pd.read_sql_query("SELECT name, preferred_symbol FROM groups ORDER BY name", c)


def save_groups(df: pd.DataFrame) -> None:
    """Make the groups match `df` (name, preferred_symbol). Groups that aren't in it are deleted.

    With an `old_name` column (each row's name before editing), a changed name renames the group, so its tickers
    and targets stay with it. Without one, a new name is a new group."""
    with connect() as c:
        names = []
        if "old_name" in df.columns:
            _rename_groups(c, df)
        for r in df.to_dict("records"):
            name = str(r.get("name") or "").strip()
            if not name or name == "nan":
                continue
            pref = r.get("preferred_symbol")
            pref = str(pref).strip().upper() if pref is not None and pd.notna(pref) and str(pref).strip() else None
            c.execute(
                "INSERT INTO groups(name, preferred_symbol) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET preferred_symbol = excluded.preferred_symbol",
                (name, pref),
            )
            names.append(name)
        if names:
            q = ",".join("?" * len(names))
            c.execute(f"DELETE FROM groups WHERE name NOT IN ({q})", names)
        else:
            c.execute("DELETE FROM groups")


def _rename_groups(c, df: pd.DataFrame) -> None:
    moves = {}
    for r in df.to_dict("records"):
        old, new = r.get("old_name"), r.get("name")
        if isinstance(old, str) and isinstance(new, str) and new.strip():
            moves[old] = new.strip()
    for r in c.execute("SELECT name FROM groups").fetchall():  # deleted rows first: their names can be used again
        if r["name"] not in moves:
            c.execute("DELETE FROM groups WHERE name = ?", (r["name"],))
    moves = {o: n for o, n in moves.items() if o != n}
    for i, old in enumerate(moves):  # by way of temporary names, so two groups can swap names
        c.execute("UPDATE groups SET name = ? WHERE name = ?", (f"\x00{i}", old))
    for i, new in enumerate(moves.values()):
        c.execute("UPDATE groups SET name = ? WHERE name = ?", (new, f"\x00{i}"))


def symbol_groups_df() -> pd.DataFrame:
    """Every symbol held anywhere, with its group (blank if unassigned)."""
    with connect() as c:
        return pd.read_sql_query(
            """SELECT s.symbol, sg.group_name AS "group"
               FROM (SELECT DISTINCT symbol FROM holdings UNION SELECT symbol FROM symbol_groups) s
               LEFT JOIN symbol_groups sg ON sg.symbol = s.symbol ORDER BY s.symbol""",
            c,
        )


def save_symbol_groups(df: pd.DataFrame, removed=()) -> None:
    """Set each ticker's group. Tickers in `removed` lose theirs."""
    with connect() as c:
        c.executemany("DELETE FROM symbol_groups WHERE symbol = ?", [(str(s),) for s in removed])
        for r in df.to_dict("records"):
            sym = str(r.get("symbol") or "").strip().upper()
            grp = r.get("group")
            if not sym or sym in CASH_SYMBOLS:
                continue
            if grp is None or pd.isna(grp) or not str(grp).strip():
                c.execute("DELETE FROM symbol_groups WHERE symbol = ?", (sym,))
            else:
                c.execute(
                    "INSERT INTO symbol_groups(symbol, group_name) VALUES (?, ?) "
                    "ON CONFLICT(symbol) DO UPDATE SET group_name = excluded.group_name",
                    (sym, str(grp)),
                )


# ---------- targets ----------

def get_targets(scope: str) -> dict[str, float]:
    with connect() as c:
        rows = c.execute("SELECT group_name, pct FROM targets WHERE scope = ?", (scope,)).fetchall()
    return {r["group_name"]: r["pct"] for r in rows}


def save_targets(scope: str, targets: dict[str, float]) -> None:
    with connect() as c:
        c.execute("DELETE FROM targets WHERE scope = ?", (scope,))
        c.executemany(
            "INSERT INTO targets(scope, group_name, pct) VALUES (?, ?, ?)",
            [(scope, g, float(p)) for g, p in targets.items() if p and float(p) > 0],
        )


def account_scope(account_id: int) -> str:
    return f"acct:{int(account_id)}"


def set_target_by(account_id: int, target_by: str) -> None:
    with connect() as c:
        c.execute("UPDATE accounts SET target_by = ? WHERE id = ?",
                  ("ticker" if target_by == "ticker" else "group", int(account_id)))


def get_ticker_targets(scope: str) -> dict[str, float]:
    with connect() as c:
        rows = c.execute("SELECT symbol, pct FROM ticker_targets WHERE scope = ?", (scope,)).fetchall()
    return {r["symbol"]: r["pct"] for r in rows}


def save_ticker_targets(scope: str, targets: dict[str, float]) -> None:
    with connect() as c:
        c.execute("DELETE FROM ticker_targets WHERE scope = ?", (scope,))
        rows = {}
        for sym, p in targets.items():
            sym = str(sym or "").strip()
            if not sym or p is None or pd.isna(p) or float(p) <= 0:
                continue
            sym = sym.upper()
            if sym in CASH_SYMBOLS:  # uninvested cash is never a target
                continue
            rows[sym] = rows.get(sym, 0.0) + float(p)
        c.executemany("INSERT INTO ticker_targets(scope, symbol, pct) VALUES (?, ?, ?)",
                      [(scope, k, v) for k, v in rows.items()])


def backup_bytes() -> bytes:
    """A consistent copy of the database file."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "backup.db")
        src = sqlite3.connect(db_path())
        dst = sqlite3.connect(out)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        with open(out, "rb") as fh:
            return fh.read()


def restore_from_bytes(data: bytes) -> str:
    """Replace the database with a backup. The current one is kept next to it as
    portfolio-before-restore-<date>-<time>.db (the newest 5 are kept).

    Raises ValueError if `data` isn't a backup from this app.
    """
    import tempfile
    if not data.startswith(b"SQLite format 3\x00"):
        raise ValueError("That file isn't a backup from this app.")
    with tempfile.TemporaryDirectory() as d:
        tmp = os.path.join(d, "restore.db")
        with open(tmp, "wb") as fh:
            fh.write(data)
        c = sqlite3.connect(tmp)
        try:
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            whole = c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        except sqlite3.DatabaseError:
            whole = False
        finally:
            c.close()
        if not whole:
            raise ValueError("That backup is damaged, so nothing was changed. Try another one.")
        if not {"accounts", "holdings", "settings"} <= tables:
            raise ValueError("That file isn't a backup from this app.")
        path = db_path()
        folder = Path(path).resolve().parent
        stem = f"portfolio-before-restore-{datetime.now():%Y-%m-%d-%H%M%S}"
        keep, n = folder / f"{stem}.db", 1
        while keep.exists():  # never write over an earlier copy
            n += 1
            keep = folder / f"{stem}-{n}.db"
        with open(keep, "wb") as fh:
            fh.write(backup_bytes())
        src = sqlite3.connect(tmp)
        dst = sqlite3.connect(path)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
    init_db()  # bring an older backup up to date
    copies = sorted(folder.glob("portfolio-before-restore-????-??-??-??????*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in copies[5:]:
        old.unlink(missing_ok=True)
    return str(keep)


# ---- value history (Overview chart) ----
def history_df() -> pd.DataFrame:
    with connect() as c:
        return pd.read_sql_query("SELECT * FROM value_history ORDER BY day, account_id", c)


def save_history_day(day: str, rows: list[dict]) -> None:
    """Make `rows` the values for `day`: the day's latest values win, and accounts gone since are dropped from it."""
    with connect() as c:
        c.execute("DELETE FROM value_history WHERE day = ?", (day,))
        c.executemany("INSERT INTO value_history(day, account_id, name, invested, cash) VALUES (?, ?, ?, ?, ?)",
                      [(day, r["id"], r["name"], r["invested"], r["cash"]) for r in rows])


# ---- remembered account names from files ----
def links() -> dict[str, int]:
    """Account names from files (lower case) -> the account their rows go to."""
    with connect() as c:
        rows = c.execute("SELECT l.label, l.account_id FROM account_links l JOIN accounts a ON a.id = l.account_id").fetchall()
    return {str(r["label"]).strip().lower(): int(r["account_id"]) for r in rows}


def links_df() -> pd.DataFrame:
    with connect() as c:
        return pd.read_sql_query(
            "SELECT l.label, a.name AS account, l.added FROM account_links l JOIN accounts a ON a.id = l.account_id "
            "ORDER BY lower(l.label)", c)


def delete_links(labels: list[str]) -> None:
    with connect() as c:
        c.executemany("DELETE FROM account_links WHERE label = ?", [(str(x),) for x in labels])


def combine_rows(df: pd.DataFrame) -> pd.DataFrame:
    """One row per symbol: the same ticker from two places adds up (price kept, average cost weighted)."""
    if df.empty or not df["symbol"].duplicated().any():
        return df
    cash = df["symbol"].map(is_cash_symbol)
    if cash.any():  # cash rows stay as they are: cash_total adds them up by value
        return pd.concat([combine_rows(df[~cash]), df[cash]], ignore_index=True)
    out = []
    for sym, g in df.groupby("symbol", sort=False):
        shares = pd.to_numeric(g["shares"], errors="coerce").fillna(0)
        r = g.iloc[0].to_dict()
        r["shares"] = float(shares.sum())
        if "avg_cost" in g:
            cost = pd.to_numeric(g["avg_cost"], errors="coerce")
            ok = cost.notna() & (shares > 0)
            r["avg_cost"] = float((cost[ok] * shares[ok]).sum() / shares[ok].sum()) if ok.all() and shares[ok].sum() else None
        out.append(r)
    return pd.DataFrame(out)


def apply_pending_plan(dest: dict[int, int | str], new_accounts: dict[str, dict], remember: dict[str, str | int],
                       today: str, add_to_existing: dict[int, bool] | bool | None = None) -> dict:
    """Sort held rows in one go. dest: pending row id -> account id, a key of new_accounts, or "delete".
    new_accounts: key -> {name, number, tax_type}. remember: file label -> account id or new_accounts key.
    Creates the accounts, moves the rows (same ticker sent twice to one account adds up), deletes rows marked
    delete and remembers the labels, all in one transaction: if anything fails, nothing changes."""
    p = pending_df().set_index("id")
    made, moved, deleted = {}, 0, 0
    fresh = last_import_accounts()
    with connect() as c:
        for key, a in new_accounts.items():
            if not any(v == key for v in dest.values()):
                continue
            made[key] = _new_account_id(c)
            c.execute("INSERT INTO accounts(id, name, number, tax_type, tax_deferred, excluded, cash) VALUES (?,?,?,?,?,0,0)",
                      (made[key], a["name"].strip(), a.get("number") or None,
                       *_tax_columns(a.get("tax_type"))))
        by_acct: dict[int, list[int]] = {}
        for rid, d in dest.items():
            if rid not in p.index:
                continue
            if d == "delete":
                c.execute("DELETE FROM pending_holdings WHERE id = ?", (int(rid),))
                deleted += 1
                continue
            aid = made.get(d) if isinstance(d, str) else int(d)
            if aid is not None:
                by_acct.setdefault(aid, []).append(rid)
        for aid, ids in by_acct.items():
            part = p.loc[ids].reset_index()
            add = (add_to_existing.get(aid, aid in fresh) if isinstance(add_to_existing, dict)
                   else aid in fresh if add_to_existing is None else bool(add_to_existing))
            cash_rows = part["symbol"].map(is_cash_symbol)
            if cash_rows.any():
                c.execute("UPDATE accounts SET cash = cash + ? WHERE id = ?" if add else
                          "UPDATE accounts SET cash = ? WHERE id = ?", (cash_total(part) or 0.0, aid))
            rows = [_fill_from_saved(c, aid, r) if r[2] <= 0 else r
                    for r in _clean_holding_rows(combine_rows(part[~cash_rows]))]
            if add:  # a ticker the account already holds: the shares add up, average cost weighted
                sql = """INSERT INTO holdings(account_id, symbol, shares, price, avg_cost) VALUES (?,?,?,?,?)
                   ON CONFLICT(account_id, symbol) DO UPDATE SET shares = holdings.shares + excluded.shares,
                   price = excluded.price,
                   avg_cost = CASE WHEN excluded.avg_cost IS NULL THEN holdings.avg_cost
                                   WHEN holdings.avg_cost IS NULL THEN excluded.avg_cost
                                   ELSE (holdings.avg_cost * holdings.shares + excluded.avg_cost * excluded.shares)
                                        / (holdings.shares + excluded.shares) END"""
            else:
                sql = """INSERT INTO holdings(account_id, symbol, shares, price, avg_cost) VALUES (?,?,?,?,?)
                   ON CONFLICT(account_id, symbol) DO UPDATE SET shares=excluded.shares, price=excluded.price,
                   avg_cost=COALESCE(excluded.avg_cost, holdings.avg_cost)"""
            c.executemany(sql, [(aid, *r) for r in rows])
            if rows:
                _note_holdings(c, aid)
            moved += len(ids)
            c.executemany("DELETE FROM pending_holdings WHERE id = ?", [(int(i),) for i in ids])
        if by_acct:  # these accounts now hold rows from the latest import too
            ids_ = sorted(fresh | set(by_acct))
            c.execute("INSERT INTO settings(key, value) VALUES ('last_import_accounts', ?) "
                      "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (",".join(map(str, ids_)),))
        for label, d in remember.items():
            aid = made.get(d) if isinstance(d, str) else int(d)
            if aid is not None and str(label).strip():
                c.execute("INSERT INTO account_links(label, account_id, added) VALUES (?,?,?) "
                          "ON CONFLICT(label) DO UPDATE SET account_id = excluded.account_id, added = excluded.added",
                          (str(label).strip(), aid, today))
    return {"created": [new_accounts[k]["name"].strip() for k in made], "moved": moved, "deleted": deleted}


def last_import_accounts() -> set[int]:
    """Accounts that got rows from the latest import (or from sorting its waiting rows since)."""
    v = get_setting("last_import_accounts", "") or ""
    return {int(x) for x in v.split(",") if x.strip().isdigit()}


def set_last_import_accounts(ids) -> None:
    set_setting("last_import_accounts", ",".join(str(int(i)) for i in sorted(set(ids))))


def pending_overlap(dest: dict[int, int | str]) -> dict[int, list[str]]:
    """Existing accounts that already hold a ticker (or cash) the plan sends them: account id -> tickers."""
    p = pending_df().set_index("id")
    h = holdings_df()
    cash = dict(zip(accounts_df()["id"], accounts_df()["cash"]))
    out = {}
    for rid, d in dest.items():
        if isinstance(d, str) or rid not in p.index:
            continue
        sym = str(p.loc[rid, "symbol"])
        has = (float(cash.get(int(d)) or 0) > 0 if is_cash_symbol(sym)
               else ((h["account_id"] == int(d)) & (h["symbol"] == sym)).any())
        name = "Cash" if is_cash_symbol(sym) else sym
        if has and name not in out.setdefault(int(d), []):
            out[int(d)].append(name)
    return {a: t for a, t in out.items() if t}

