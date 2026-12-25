"""Import holdings from a CSV: shared by the Holdings tab and the watched-folder auto-import."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pandas as pd

from . import db
from .importer import parse_holdings_csv, resolve_accounts
from .prices import mark_prices_updated

DEFAULT_PATTERN = "holdings"


def data_folder() -> str:
    return str(Path(db.db_path()).resolve().parent)


def settings() -> dict:
    return {
        "enabled": db.get_setting("auto_import", "1") == "1",
        "folder": db.get_setting("watch_folder", "") or data_folder(),
        "pattern": db.get_setting("watch_pattern", DEFAULT_PATTERN) or DEFAULT_PATTERN,
    }


def source_label(row) -> str | None:
    """How the file named a row's account, e.g. 'Roth IRA (5678)', for rows kept with no account."""
    name = row.get("account")
    name = str(name).strip() if name is not None and pd.notna(name) and str(name).strip() else ""
    l4 = row.get("last_4")
    l4 = str(l4).strip() if l4 is not None and pd.notna(l4) and str(l4).strip() else ""
    return (f"{name} ({l4})" if name and l4 else name or (f"ending {l4}" if l4 else "")) or None


def apply_import(parsed: pd.DataFrame, replace: bool = True, keep_unmatched: bool = True,
                 replace_pending: bool | None = None) -> int:
    """Write parsed rows (with an account_id column) to the database. Returns the number of holdings saved.

    Rows with no account_id are kept in the no-account holding area (Settings > Accounts) when
    keep_unmatched is set. With replace=True that area is replaced, so a re-import doesn't duplicate it."""
    total = 0
    if keep_unmatched:
        un = parsed[parsed["account_id"].isna()].copy()
        un["source"] = [source_label(r) for r in un.to_dict("records")]
        rp = replace if replace_pending is None else replace_pending
        if rp or len(un):
            db.save_pending(un, replace=rp)
    for aid, part in parsed.dropna(subset=["account_id"]).groupby("account_id"):
        total += db.replace_holdings(int(aid), part) if replace else db.upsert_holdings(int(aid), part)
    grp = parsed.dropna(subset=["account_id", "group"])
    grp = grp[grp["group"].astype(str).str.len() > 0]
    if len(grp):
        existing = set(db.groups_df()["name"])
        new = sorted(set(grp["group"]) - existing)
        if new:
            g = db.groups_df()
            db.save_groups(pd.concat([g, pd.DataFrame({"name": new})], ignore_index=True))
        db.save_symbol_groups(grp[["symbol", "group"]])
    if parsed["price"].notna().any():
        mark_prices_updated("CSV import")
    return total


def newest_file(folder: str, pattern: str = DEFAULT_PATTERN) -> Path | None:
    """Newest .csv in `folder` whose name contains `pattern` (any capitalization)."""
    try:
        files = [p for p in Path(folder).iterdir()
                 if p.is_file() and p.suffix.lower() == ".csv" and pattern.lower() in p.name.lower()]
    except OSError:
        return None
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def last_import() -> dict:
    return {
        "file": db.get_setting("auto_import_file", ""),
        "mtime": float(db.get_setting("auto_import_mtime", "0") or 0),
        "at": db.get_setting("auto_import_at", ""),
        "summary": db.get_setting("auto_import_summary", ""),
    }


def check(force: bool = False) -> dict | None:
    """Import the newest matching CSV if it changed since the last auto-import.

    Returns None when there was nothing to do, else {'file', 'ok', 'message', 'warnings'}.
    Rows are matched to accounts by last 4 / name; each account in the file has its holdings replaced and
    accounts not in the file are left alone. Rows that match no account are kept in the no-account
    holding area (replacing what was held there before).
    """
    cfg = settings()
    if not cfg["enabled"] and not force:
        return None
    if not os.path.isdir(cfg["folder"]):
        return {"file": "", "ok": False, "message": f"The watched folder doesn't exist: {cfg['folder']}",
                "warnings": []} if force else None
    f = newest_file(cfg["folder"], cfg["pattern"])
    if f is None:
        return {"file": "", "ok": False, "warnings": [],
                "message": f"No CSV with \"{cfg['pattern']}\" in its name in {cfg['folder']}."} if force else None
    mtime = f.stat().st_mtime
    prev = last_import()
    if not force and prev["file"] == str(f) and abs(prev["mtime"] - mtime) < 1e-6:
        return None
    # Record the attempt first so a file that can't be read isn't retried every minute.
    db.set_setting("auto_import_file", str(f))
    db.set_setting("auto_import_mtime", repr(mtime))
    db.set_setting("auto_import_at", datetime.now().isoformat(timespec="minutes"))
    saved = datetime.fromtimestamp(mtime)
    when = f"{saved:%b} {saved.day}, {saved.hour % 12 or 12}:{saved:%M} {saved:%p}"
    try:
        parsed, warns = parse_holdings_csv(f.read_bytes())
    except Exception as e:  # noqa: BLE001
        msg = f"Couldn't read {f.name}: {e} Nothing was changed."
        db.set_setting("auto_import_summary", msg)
        return {"file": str(f), "ok": False, "message": msg, "warnings": []}
    ids, acct_warns = resolve_accounts(parsed, db.accounts_df(), default_id=None)
    parsed["account_id"] = ids
    matched = parsed.dropna(subset=["account_id"])
    held = len(parsed) - len(matched)
    n = apply_import(parsed, replace=True)
    names = dict(zip(db.accounts_df()["id"], db.accounts_df()["name"]))
    accts = ", ".join(names.get(int(i), str(i)) for i in sorted(matched["account_id"].unique()))
    msg = f"Imported {f.name} (saved {when}): " + (f"{n} holding(s) for {accts}" if len(matched) else "no rows matched an account")
    if held:
        msg += (f"; {held} row(s) with no matching account are waiting in "
                "[Settings > Accounts](?go=settings-accounts--pending)")
    msg += "."
    db.set_setting("auto_import_summary", msg)
    return {"file": str(f), "ok": bool(len(matched)), "message": msg, "warnings": warns + acct_warns}
