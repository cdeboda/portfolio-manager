"""Profiles: separate sets of accounts (yours, a parent's), each with its own database.

The first profile is the app's own database (data\\portfolio.db). Every other one has a folder beside it,
profiles\\<id>\\portfolio.db. The names, and the profile used last, are in profiles.json. Each browser tab keeps
the profile it was opened with (?profile=<id>), so a tab never saves into another tab's profile."""
from __future__ import annotations

import json
import os
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path

from . import db

MAIN = "main"
MAIN_NAME = "Me"
MAX_NAME = 40
_ID = re.compile(r"^\d+(-[a-z0-9-]+)?$")
# What a new profile can take from another one, besides its groups and combined targets
_COPIED_SETTINGS = ("drift_threshold", "min_trade", "min_holding", "default_mode", "use_internet",
                    "auto_refresh_prices")


def _data() -> Path:
    return Path(db.main_path()).resolve().parent


def _folder(pid: str) -> Path:
    return _data() / "profiles" / pid


def _read() -> dict:
    try:
        d = json.loads((_data() / "profiles.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    if not isinstance(d.get("names"), dict):
        d["names"] = {}
    return d


def _write(d: dict) -> None:
    f = _data() / "profiles.json"
    part = f.with_suffix(".tmp")
    part.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(part, f)


def every() -> dict[str, str]:
    """{id: name}, the first profile first. The folders decide which exist, so a lost profiles.json only loses names."""
    names = _read()["names"]
    out = {MAIN: str(names.get(MAIN) or MAIN_NAME)}
    try:
        found = [p.name for p in (_data() / "profiles").iterdir() if _ID.match(p.name) and (p / "portfolio.db").is_file()]
    except OSError:
        found = []
    for pid in sorted(found, key=lambda x: int(x.split("-")[0])):
        out[pid] = str(names.get(pid) or pid)
    return out


def database(pid: str) -> str:
    return db.main_path() if pid == MAIN else str(_folder(pid) / "portfolio.db")


def current() -> str:
    """This browser tab's profile. Decided once per tab: the address, else the profile used last."""
    from streamlit.runtime.scriptrunner import get_script_run_ctx
    if get_script_run_ctx(suppress_warning=True) is None:  # not in a page (tests, tools)
        return MAIN
    import streamlit as st
    pid = st.session_state.get("_profile")
    if pid is None:
        have = every()
        pid = next((p for p in (st.query_params.get("profile"), _read().get("last")) if p in have), MAIN)
        st.session_state["_profile"] = pid
    return pid


def path() -> str:
    return database(current())


def note_used(pid: str) -> None:
    """Remember the profile to open next time."""
    d = _read()
    if d.get("last", MAIN) != pid:
        d["last"] = pid
        try:
            _write(d)
        except OSError:
            pass  # only decides what opens next time


def slug(name: str) -> str:
    """A name as part of a file name: 'Mom & Dad' -> 'mom-dad'."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:30].strip("-")


def name_problem(name: str, pid: str | None = None) -> str | None:
    """Why `name` can't be used (for profile `pid`, when renaming), or None."""
    name = name.strip()
    if not name:
        return "Type a name for the profile."
    if len(name) > MAX_NAME:
        return f"Use at most {MAX_NAME} characters."
    if any(n.casefold() == name.casefold() for p, n in every().items() if p != pid):
        return f"You already have a profile named {name}."
    return None


def rename(pid: str, name: str) -> None:
    d = _read()
    d["names"][pid] = name.strip()
    _write(d)


def create(name: str, copy_from: str | None = None) -> str:
    """Make an empty profile and return its id. `copy_from` gives it that profile's groups, combined targets and
    rebalancing settings; accounts, holdings and history are never copied."""
    name = name.strip()
    problem = name_problem(name)
    if problem:
        raise ValueError(problem)
    d = _read()
    used = [int(p.split("-")[0]) for p in every() if p != MAIN]
    n = max([int(d.get("last_number") or 1), *used]) + 1  # never reused, so old backups can't be taken for a new profile's
    pid = "-".join(x for x in (str(n), slug(name)) if x)
    folder = _folder(pid)
    folder.mkdir(parents=True)
    try:
        db.init_db(database(pid))
        if copy_from:
            _copy_setup(database(copy_from), database(pid))
        d["last_number"] = n
        d["names"][pid] = name
        _write(d)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # only the folder made above
        raise
    return pid


def _copy_setup(src: str, dst: str) -> None:
    with db.connect(src) as a, db.connect(dst) as b:
        b.execute("DELETE FROM groups")
        b.executemany("INSERT INTO groups(name, preferred_symbol) VALUES (?, ?)",
                      [tuple(r) for r in a.execute("SELECT name, preferred_symbol FROM groups")])
        b.executemany("INSERT OR REPLACE INTO symbol_groups(symbol, group_name) VALUES (?, ?)",
                      [tuple(r) for r in a.execute("SELECT symbol, group_name FROM symbol_groups")])
        b.executemany("INSERT INTO targets(scope, group_name, pct) VALUES (?, ?, ?)",
                      [tuple(r) for r in a.execute("SELECT scope, group_name, pct FROM targets WHERE scope = ?", (db.COMBINED_SCOPE,))])
        b.executemany("INSERT INTO ticker_targets(scope, symbol, pct) VALUES (?, ?, ?)",
                      [tuple(r) for r in a.execute("SELECT scope, symbol, pct FROM ticker_targets WHERE scope = ?", (db.COMBINED_SCOPE,))])
        q = ",".join("?" * len(_COPIED_SETTINGS))
        b.executemany("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
                      [tuple(r) for r in a.execute(f"SELECT key, value FROM settings WHERE key IN ({q})", _COPIED_SETTINGS)])


def remove(pid: str) -> str:
    """Take a profile out of the app. Its folder is moved to profiles-removed, not deleted; returns where it is."""
    if pid == MAIN or pid not in every():
        raise ValueError("That profile can't be removed.")
    to = _data() / "profiles-removed" / f"{pid}-{datetime.now():%Y-%m-%d-%H%M%S}"
    to.parent.mkdir(exist_ok=True)
    os.rename(_folder(pid), to)
    d = _read()
    d["names"].pop(pid, None)
    if d.get("last") == pid:
        d["last"] = MAIN
    _write(d)
    return str(to)
