"""Import holdings from a CSV: shared by the Holdings tab and the watched-folder auto-import."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from . import activity, db, gains, profiles
from .importer import normalize_last4, parse_holdings_csv, resolve_accounts, source_label  # noqa: F401
from .prices import mark_prices_updated
from .words import count

DEFAULT_PATTERN = "holdings"
ACTIVITY_PATTERN = "activity"
IN_USE = "%s can't be opened right now. Another program may be using it, such as Excel or OneDrive. Try again in a minute."


def data_folder() -> str:
    return str(Path(db.db_path()).resolve().parent)


def imports_folder() -> str:
    """Where CSVs go unless another folder is chosen. Files right in the data folder (the old place) are read too."""
    return str(Path(data_folder()) / "imports")


def settings() -> dict:
    """`folder` is the one to show and save files in; `folders` are all the ones watched."""
    return _settings(db.get_setting, data_folder())


def _settings(get, data: str) -> dict:
    custom = (get("watch_folder", "") or "").strip()
    imports = str(Path(data) / "imports")
    return {
        "enabled": get("auto_import", "1") == "1",
        "pattern": get("watch_pattern", DEFAULT_PATTERN) or DEFAULT_PATTERN,
        "activity_enabled": get("activity_import", "1") == "1",
        "activity_pattern": get("activity_pattern", ACTIVITY_PATTERN) or ACTIVITY_PATTERN,
        "custom": bool(custom),
        "folder": custom or imports,
        "folders": [custom] if custom else [imports, data],
    }


def guess_tax_type(name: str | None) -> str:
    """Roth or Traditional IRA if the account's name says so, otherwise Taxable (the user checks it in Settings > Accounts)."""
    s = str(name or "").lower()
    if "roth" in s or re.search(r"\b(hsa|health savings|529|coverdell)\b", s):  # also no tax on their trades, nor on what's taken out for their purpose
        return "roth"
    return "traditional" if re.search(r"\b(traditional|rollover|ira|401\s?\(?[ak]\b|403\s?\(?b\b|457\s?\(?b\b)", s) else "taxable"


def label_parts(label) -> tuple[str | None, str | None]:
    """Undo source_label: 'Roth IRA (5678)' -> ('Roth IRA', '5678'), 'ending 5678' -> (None, '5678')."""
    if label is None or (isinstance(label, float) and pd.isna(label)) or not str(label).strip():
        return None, None
    s = str(label).strip()
    m = re.match(r"^(.*) \((\d{4})\)$", s)
    if m:
        return m.group(1).strip() or None, m.group(2)
    m = re.match(r"^ending (\d{4})$", s)
    if m:
        return None, m.group(1)
    return s, None


def row_key(name, l4) -> tuple[str | None, str | None]:
    """A row's (account name, last 4), cleaned the same way everywhere: the key that ties rows to a new account."""
    name = str(name).strip() if name is not None and pd.notna(name) and str(name).strip() else None
    l4 = normalize_last4(l4) if l4 is not None and pd.notna(l4) and str(l4).strip() else None
    return name, l4


def new_accounts(pairs) -> pd.DataFrame:
    """Accounts to create for (name, last 4) pairs that match no account: name, number, tax_type, key.

    Pairs with neither, or whose name or last 4 already belong to an account (a mismatch the user
    should sort out by hand), are left out. A pair with only a last 4 is named "Account 1234"."""
    acc = db.accounts_df()
    names = {str(n).strip().lower() for n in acc["name"]}
    numbered = {str(n).strip().lower() for n, num in zip(acc["name"], acc["number"]) if normalize_last4(num)}
    l4s = {normalize_last4(n) for n in acc["number"]} - {None}
    out, seen = [], set()
    pairs = [row_key(n, l) for n, l in pairs]
    # A name used with more than one last 4 (two "Individual" accounts): every one gets its last 4 in the
    # name, so the bare name matches none of them and the last 4 decides.
    shared = {n.lower() for n in {p[0] for p in pairs if p[0]}
              if len({l for m, l in pairs if m and m.lower() == n.lower() and l}) > 1}
    for name, l4 in pairs:
        if not name and not l4:
            continue
        if name and not l4 and fold_key((name, l4), pairs) != (name, l4):
            continue  # "Individual" beside one "Individual (1111)": the same account
        if l4 and l4 in l4s:
            continue
        if name and name.lower() in names and not (l4 and name.lower() in numbered):
            continue  # matches that account by name (a name-only account, or a row with no last 4)
        key = (name, l4)
        if key in seen:
            continue
        seen.add(key)
        label = name or f"Account {l4}"
        if name and l4 and (name.lower() in shared or name.lower() in names):
            label = f"{name} {l4}"
        out.append({"name": label, "number": l4, "tax_type": guess_tax_type(name), "key": key})
    return pd.DataFrame(out, columns=["name", "number", "tax_type", "key"])


def fold_key(key, keys) -> tuple:
    """A name-only key ('Individual', None) belongs with the one key that has that name and a last 4, if
    exactly one does; any other key is returned as it is."""
    name, l4 = key
    if not name or l4:
        return key
    same = {k for k in keys if k[0] and k[1] and k[0].lower() == name.lower()}
    return next(iter(same)) if len(same) == 1 else key


def create_accounts(new: pd.DataFrame) -> list[str]:
    """Create the accounts listed by new_accounts (as edited). Returns their names."""
    return list(create_accounts_by_key(new).values())


def create_accounts_by_key(new: pd.DataFrame) -> dict:
    """Create the accounts listed by new_accounts (as edited). Returns {key: name} for the ones made."""
    made = {}
    taken = {str(n).strip().lower() for n in db.accounts_df()["name"]}
    for r in new.to_dict("records"):
        name = str(r.get("name") or "").strip()
        if not name or name.lower() in taken:
            continue
        db.add_account(name, r.get("number") or None, r.get("tax_type") or "taxable")
        taken.add(name.lower())
        made[r.get("key")] = name
    return made


def assign_new_accounts(rows: pd.DataFrame, made: dict) -> pd.Series:
    """account_id for rows whose (account, last 4) key belongs to an account just created (by key, so a
    name edited before creating still gets its rows); other rows keep their account_id."""
    ids = dict(zip(db.accounts_df()["name"], db.accounts_df()["id"]))
    by_key = {k: int(ids[n]) for k, n in made.items() if n in ids}
    keys = [row_key(a, b) for a, b in zip(rows["account"], rows["last_4"])]
    keys = [fold_key(k, list(by_key)) if k not in by_key else k for k in keys]
    return pd.Series([by_key.get(k, cur) for k, cur in zip(keys, rows["account_id"])], index=rows.index, dtype=object)


def accounts_from_file(parsed: pd.DataFrame) -> list[str]:
    """First import on a new install (no accounts yet): create one account per account named in the file."""
    if len(db.accounts_df()):
        return []
    new = new_accounts(zip(parsed["account"], parsed["last_4"]))
    made = create_accounts(new) if len(new) else []
    if made:
        db.set_setting("accounts_checked", "0")  # Getting started asks you to check the guessed types
    return made


def apply_import(parsed: pd.DataFrame, replace: bool = True, keep_unmatched: bool = True,
                 replace_pending: bool | None = None) -> int:
    """Write parsed rows (with an account_id column) to the database. Returns the number of holdings saved.

    Rows with no account_id are kept in the no-account holding area (Settings > Accounts) when
    keep_unmatched is set. With replace=True that area is replaced, so a re-import doesn't duplicate it.
    Either all of it is saved or, if something fails, none."""
    total = 0
    with db.transaction():
        parsed = parsed.assign(symbol=db.saved_spelling(parsed["symbol"]))
        if keep_unmatched:
            un = parsed[parsed["account_id"].isna()].copy()
            un["source"] = [source_label(r) for r in un.to_dict("records")]
            rp = replace if replace_pending is None else replace_pending
            if rp or len(un):
                db.save_pending(un, replace=rp)
        db.set_last_import_accounts(parsed["account_id"].dropna())  # even none: sorting waiting rows defaults from it
        for aid, part in parsed.dropna(subset=["account_id"]).groupby("account_id"):
            part = db.combine_rows(part)  # two names in the file linked to one account: the same ticker adds up
            total += db.replace_holdings(int(aid), part, fill_missing=True) if replace else db.upsert_holdings(int(aid), part, imported=True)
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


def matching_files(folders: list[str], pattern: str) -> list[Path]:
    """Every .csv in `folders` whose name contains `pattern` (any capitalization), newest first."""
    found = []
    for folder in folders:
        try:
            found += [(p.stat().st_mtime, p) for p in Path(folder).iterdir()
                      if p.is_file() and p.suffix.lower() == ".csv" and pattern.lower() in p.name.lower()]
        except OSError:
            continue
    return [p for _, p in sorted(found, key=lambda x: x[0], reverse=True)]


_report_seen: dict[tuple, bool] = {}  # (path, modified, size) -> whether an Excel file is a report, so others aren't read every minute


def gain_reports(folders: list[str]) -> list[Path]:
    """Every Robinhood realized gain/loss report in `folders`, whatever its name, newest first."""
    found = []
    for folder in folders:
        try:
            files = [p for p in Path(folder).iterdir() if p.suffix.lower() == ".xlsx" and not p.name.startswith("~$")]
        except OSError:
            continue
        for p in files:
            try:
                s = p.stat()
                k = (str(p), s.st_mtime, s.st_size)
                if k not in _report_seen:
                    _report_seen[k] = s.st_size < 5_000_000 and gains.is_report(p.read_bytes())
            except OSError:  # open in Excel, or still being copied: tried again in a minute
                continue
            if _report_seen[k]:
                found.append((s.st_mtime, p))
    return [p for _, p in sorted(found, key=lambda x: x[0], reverse=True)]


def activity_files(cfg: dict) -> list[Path]:
    """What the activity import reads: activity CSVs and gain/loss reports, newest first."""
    def when(f: Path) -> float:
        try:
            return f.stat().st_mtime
        except OSError:
            return 0.0

    return sorted([*matching_files(cfg["folders"], cfg["activity_pattern"]), *gain_reports(cfg["folders"])], key=when, reverse=True)


def reports_without_account(cfg: dict) -> list[Path]:
    """The gain/loss reports whose account isn't known: the user has to say."""
    out = []
    for f in gain_reports(cfg["folders"]):
        try:
            if gains.account_for(f.name, file_key(f), gains.parse(f.read_bytes())) is None:
                out.append(f)
        except (OSError, ValueError):
            continue
    return out


def import_report_for(f: Path, account_id: int) -> dict:
    """The user said which account a report is for: remember it and read the report."""
    try:
        data, mtime = f.read_bytes(), f.stat().st_mtime
    except OSError:
        return {"file": str(f), "ok": False, "warnings": [], "message": IN_USE % f.name}
    gains.choose_account(file_key(f), account_id)
    return gains.import_data(data, f.name, file_key(f), mtime)


def newest_holdings(cfg: dict) -> Path | None:
    """The newest holdings file. An activity file with "holdings" in its name isn't one."""
    for p in matching_files(cfg["folders"], cfg["pattern"]):
        if cfg["activity_pattern"].lower() in p.name.lower():
            try:
                if activity.is_activity(p.read_bytes()):
                    continue
            except OSError:
                continue
        return p
    return None


def last_import() -> dict:
    return {
        "file": db.get_setting("auto_import_file", ""),
        "mtime": float(db.get_setting("auto_import_mtime", "0") or 0),
        "at": db.get_setting("auto_import_at", ""),
        "summary": db.get_setting("auto_import_summary", ""),
    }


def file_key(f: Path) -> str:
    """How an imported file is remembered: just its name when it's in the app's own folders, so moving or renaming
    the app's folder (or moving the file from data to imports) doesn't import the same file again."""
    try:
        if f.resolve().parent in (Path(data_folder()).resolve(), Path(imports_folder()).resolve()):
            return f.name
    except OSError:
        pass
    return str(f)


def same_file(prev: dict, f: Path, mtime: float) -> bool:
    """Was this file (with this modified time) the last one imported? Also true for an older full-path
    record of the same file name in the data folder. 2 s of slack: copying to another drive can round times."""
    if abs(prev["mtime"] - mtime) > 2.0:
        return False
    key = file_key(f)
    if prev["file"] in (key, str(f)):
        return True
    return key == f.name and Path(prev["file"]).name == f.name


def also_watched_by(f: Path, kind: str = "holdings") -> str | None:
    """The name of another profile whose automatic import would take this file too, or None. A profile's own data
    folder is always its own, so there it's the other profile that has to choose another folder."""
    on, pattern = ("enabled", "pattern") if kind == "holdings" else ("activity_enabled", "activity_pattern")
    try:
        here = f.resolve().parent
        if here in (Path(data_folder()).resolve(), Path(imports_folder()).resolve()):
            return None
        for pid, name in profiles.every().items():
            if pid == profiles.current():
                continue
            path = profiles.database(pid)
            with db.connect(path) as c:
                saved = {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM settings")}
            cfg = _settings(saved.get, str(Path(path).resolve().parent))
            if cfg[on] and here in [Path(x).resolve() for x in cfg["folders"]] and cfg[pattern].lower() in f.name.lower():
                return name
    except OSError:
        pass
    return None


def _shared(f: Path, kind: str, force: bool) -> dict | None:
    """Refuse a file another profile watches too: {} to stay quiet (said before), a report, or None when it's fine."""
    other = also_watched_by(f, kind)
    if not other:
        return None
    key = "auto_import_shared" if kind == "holdings" else "activity_import_shared"
    if not force and db.get_setting(key, "") == str(f):
        return {}
    db.set_setting(key, str(f))
    return {"file": str(f), "ok": False, "warnings": [],
            "message": f"{f.name} wasn't imported, because the profile {other} watches the same folder for the same files. "
                       "Give each profile its own folder in [Settings > Import](?go=settings-import)."}


def _make_folder(cfg: dict) -> None:
    if not cfg["custom"]:
        try:
            Path(cfg["folder"]).mkdir(exist_ok=True)
        except OSError:
            pass  # the data folder is watched too


def check_all() -> dict | None:
    """Both automatic imports, holdings first (they can create the accounts), as one report."""
    found = [r for r in (check(), check_activity()) if r]
    if found:  # after both, as the activity file can have the deposit
        names = dict(zip(db.accounts_df()["id"], db.accounts_df()["name"]))
        today = f"{date.today():%Y-%m-%d}"
        who = list(dict.fromkeys(names[u["account_id"]] for u in activity.unexplained() if u["day"] == today and u["account_id"] in names))
        if who:
            found[0]["warnings"] = [*found[0]["warnings"], f"{', '.join(who)}: this import has money added or taken out that isn't on the Activity tab. "
                                    "Was it a deposit or withdrawal? Answer on the [Activity tab](?go=tab-activity)."]
    if len(found) < 2:
        return found[0] if found else None
    return {"file": found[0]["file"], "ok": all(r["ok"] for r in found), "message": "  \n".join(r["message"] for r in found),
            "warnings": [w for r in found for w in r["warnings"]]}


def leave_current_files() -> bool:
    """After a restore: don't import the files that are in the folder now, as they would replace what was just restored.
    They're read again when they change, or with Import now. Returns whether there were any."""
    cfg, left = settings(), False
    files = [("holdings", f) for f in [newest_holdings(cfg)] if f and cfg["enabled"]]
    if cfg["activity_enabled"]:
        files += [("activity", f) for f in activity_files(cfg)]
    for kind, f in files:
        try:
            mtime, key = f.stat().st_mtime, file_key(f)
        except OSError:
            continue
        if kind == "holdings" and not same_file(last_import(), f, mtime):
            db.set_setting("auto_import_file", key)
            db.set_setting("auto_import_mtime", repr(mtime))
            left = True
        elif kind == "activity" and not activity.already_read(key, mtime):
            activity.leave_file(key, mtime)
            left = True
    return left


def check_activity(force: bool = False) -> dict | None:
    """Import every activity CSV that is new or changed, oldest first, then the gain/loss reports, which need the sells to be
    there. Unlike holdings, each one only adds.

    Returns None when there was nothing to say. With `force` the newest file is read again even if it hasn't changed."""
    cfg = settings()
    if not cfg["activity_enabled"] and not force:
        return None
    _make_folder(cfg)
    files = activity_files(cfg)
    if not files:
        return {"file": "", "ok": False, "warnings": [],
                "message": f"No CSV with \"{cfg['activity_pattern']}\" in its name, and no realized gain/loss report, in {cfg['folder']}."} if force else None
    done, added = [], False
    is_csv = lambda f: f.suffix.lower() == ".csv"  # noqa: E731
    for f in sorted(reversed(files), key=lambda f: not is_csv(f)):
        try:
            mtime, key = f.stat().st_mtime, file_key(f)
            again = activity.already_read(key, mtime) and not (force and f == files[0])
            if again and (is_csv(f) or not added or not gains.try_again(key)):
                continue
            data = f.read_bytes()
        except OSError:  # moved or still being written: tried again in a minute
            if force and f == files[0]:
                done.append({"file": str(f), "ok": False, "warnings": [], "message": IN_USE % f.name})
            continue
        if not is_csv(f):
            r = gains.import_data(data, f.name, key, mtime, again=again)
            if r["added"] or not again and (force or r["warnings"] or r["changed"] or not r["ok"]):
                done.append(r)
            continue
        if cfg["pattern"].lower() in f.name.lower() and not activity.is_activity(data):
            continue  # a holdings file with "activity" in its name
        no = _shared(f, "activity", force)
        if no is not None:
            done += [no] if no else []
            continue
        r = activity.import_data(data, f.name, key, mtime)
        added = added or r["added"] > 0
        if force or r["added"] or not r["ok"]:
            done.append(r)
    if not done:
        return None
    return {"file": done[-1]["file"], "ok": all(r["ok"] for r in done), "message": "  \n".join(r["message"] for r in done),
            "warnings": [w for r in done for w in r["warnings"]]}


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
    _make_folder(cfg)
    if not any(os.path.isdir(x) for x in cfg["folders"]):
        return {"file": "", "ok": False, "message": f"The watched folder doesn't exist: {cfg['folder']}",
                "warnings": []} if force else None
    f = newest_holdings(cfg)
    if f is None:
        return {"file": "", "ok": False, "warnings": [],
                "message": f"No CSV with \"{cfg['pattern']}\" in its name in {cfg['folder']}."} if force else None
    no = _shared(f, "holdings", force)
    if no is not None:  # it could be the other person's file
        return no or None
    try:
        mtime = f.stat().st_mtime
        if not force and same_file(last_import(), f, mtime):
            return None
        data = f.read_bytes()
    except OSError:  # in use, as by OneDrive, or just moved: tried again in a minute
        return {"file": str(f), "ok": False, "warnings": [], "message": IN_USE % f.name} if force else None

    def record() -> None:
        db.set_setting("auto_import_file", file_key(f))
        db.set_setting("auto_import_mtime", repr(mtime))
        db.set_setting("auto_import_at", datetime.now().isoformat(timespec="minutes"))

    try:
        parsed, warns = parse_holdings_csv(data)
    except Exception as e:  # noqa: BLE001
        record()  # so a file that can't be read isn't tried again every minute
        msg = f"Couldn't read {f.name}: {e} Nothing was changed."
        db.set_setting("auto_import_summary", msg)
        return {"file": str(f), "ok": False, "message": msg, "warnings": []}
    try:
        with db.transaction():
            record()
            return _save_file(f, mtime, parsed, warns)
    except sqlite3.OperationalError as e:  # such as a database that's in use: not recorded, so it's tried again in a minute
        return {"file": str(f), "ok": False, "warnings": [],
                "message": f"{f.name} couldn't be saved ({e}). Nothing was changed, and the app tries again in a minute."}
    except Exception:
        record()  # it would fail every time
        raise


def _save_file(f: Path, mtime: float, parsed: pd.DataFrame, warns: list[str]) -> dict:
    """The part of check() that changes the database: import the rows and say what was done."""
    saved = datetime.fromtimestamp(mtime)
    when = f"{saved:%b} {saved.day}, {saved.hour % 12 or 12}:{saved:%M} {saved:%p}"
    created = accounts_from_file(parsed)
    ids, acct_warns = resolve_accounts(parsed, db.accounts_df(), default_id=None, links=db.links())
    parsed["account_id"] = ids
    matched = parsed.dropna(subset=["account_id"])
    held = len(parsed) - len(matched)
    n = apply_import(parsed, replace=True)
    names = dict(zip(db.accounts_df()["id"], db.accounts_df()["name"]))
    accts = ", ".join(names.get(int(i), str(i)) for i in sorted(matched["account_id"].unique()))
    msg = f"Imported {f.name} (saved {when}): " + (f"{count(n, 'holding')} for {accts}" if len(matched) else "no rows matched an account")
    if held:
        msg += (f"; {count(held, 'row')} with no matching account {'is' if held == 1 else 'are'} waiting in "
                "[Settings > Accounts](?go=settings-accounts--pending)")
    msg += "."
    if created:
        msg += (f" Created {count(len(created), 'account')} from the file: {', '.join(created)}. Check each one's type "
                "(Taxable, Traditional IRA or Roth) in [Settings > Accounts](?go=settings-accounts).")
    db.set_setting("auto_import_summary", msg)
    gone = _left_out(f, {int(i) for i in matched["account_id"].unique()}, names)
    return {"file": str(f), "ok": bool(len(matched)), "message": msg, "warnings": gone + warns + acct_warns}


def _left_out(f: Path, now: set[int], names: dict) -> list[str]:
    """A warning when accounts that were in this file last time aren't any more: they keep their old holdings."""
    try:
        before = dict(json.loads(db.get_setting("import_accounts", "") or "{}"))
    except (ValueError, TypeError):
        before = {}
    gone = [names[i] for i in before.get(f.name, []) if i not in now and i in names]
    if now:
        before[f.name] = sorted(now)
        db.set_setting("import_accounts", json.dumps(before))
    if not gone:
        return []
    it = "it keeps the holdings and cash it" if len(gone) == 1 else "they keep the holdings and cash they"
    return [f"{', '.join(gone)} {'was' if len(gone) == 1 else 'were'} in {f.name} last time but not in this one, so {it} had."]


def pending_key(row) -> str:
    """Identifies a held row by what it is, not only its id (ids are reused once rows are deleted),
    so a choice made for it can't stick to a different holding after an import replaces the rows."""
    return f"{row.get('id')}|{row.get('source') or ''}|{row.get('symbol')}|{row.get('shares')}"


RESERVED = ("Leave waiting", "Delete", "Mixed")


def new_account_problems(new: dict, existing_names) -> list[str]:
    """What's wrong with the accounts about to be created: blank names, a name used twice or taken."""
    taken = {str(n).strip().lower() for n in existing_names}
    names = [str(a.get("name") or "").strip() for a in new.values()]
    out = []
    if any(not n for n in names):
        out.append("Give every new account a name.")
    low = [n.lower() for n in names if n]
    twice = sorted({n for n in names if n and low.count(n.lower()) > 1})
    if twice:
        out.append("Two new accounts can't both be named " + ", ".join(twice) + ".")
    clash = sorted({n for n in names if n and n.lower() in taken})
    if clash:
        out.append("You already have an account named " + ", ".join(clash) + ". Pick it under Goes to instead.")
    bad = sorted({n for n in names if n.lower() in {r.lower() for r in RESERVED}})
    if bad:
        out.append(", ".join(bad) + " can't be an account name here. Choose another name.")
    return out

