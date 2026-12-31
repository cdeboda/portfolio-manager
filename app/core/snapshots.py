"""Automatic backups of the database, made when the app opens and once a day (or week) while it stays open."""
from __future__ import annotations

import os
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from . import db, profiles

EVERY = {"Every day": 1, "Every week": 7}


def _prefix() -> str:
    """How this profile's automatic backups start. Profiles can share a folder without touching each other's."""
    pid = profiles.current()
    return "portfolio-auto-" if pid == profiles.MAIN else f"portfolio-{pid}-auto-"


def default_folder() -> str:
    """The backups folder beside the data folder (or inside the folder that holds the database, if it isn't named data)."""
    data = Path(db.main_path()).resolve().parent
    return str((data.parent if data.name.lower() == "data" else data) / "backups")


def settings() -> dict:
    try:
        keep = max(1, int(float(db.get_setting("backup_keep", "7") or 7)))
    except ValueError:
        keep = 7
    return {
        "enabled": db.get_setting("auto_backup", "1") == "1",
        "every": EVERY.get(db.get_setting("backup_every", "Every day"), 1),
        "keep": keep,
        "folder": (db.get_setting("backup_folder", "") or "").strip() or default_folder(),
    }


def saved(folder: str) -> list[tuple[date, Path]]:
    """This profile's automatic backups in `folder`, newest first. Only these files are ever deleted."""
    out = []
    name = re.compile(rf"^{re.escape(_prefix())}(\d{{4}}-\d{{2}}-\d{{2}})\.db$")
    try:
        for p in Path(folder).iterdir():
            m = name.match(p.name)
            if m:
                try:
                    out.append((date.fromisoformat(m.group(1)), p))
                except ValueError:
                    continue
    except OSError:
        return []
    return sorted(out, reverse=True)


def run(today: date | None = None, force: bool = False) -> dict | None:
    """Make a backup if one is due, then delete the oldest beyond the number to keep.

    Returns None when nothing was due, else {'ok', 'message'}. `force` makes one now, replacing today's."""
    cfg = settings()
    today = today or date.today()
    if not force:
        if not cfg["enabled"] or db.accounts_df().empty:  # nothing worth keeping on a new install
            return None
        have = saved(cfg["folder"])
        if have and 0 <= (today - have[0][0]).days < cfg["every"]:
            return None
    folder = Path(cfg["folder"])
    target = folder / f"{_prefix()}{today:%Y-%m-%d}.db"
    part = target.with_suffix(".tmp")
    try:
        folder.mkdir(exist_ok=True)  # not its parents: a mistyped folder should be reported, not created
        part.write_bytes(db.backup_bytes())
        os.replace(part, target)  # so a backup that was cut short never looks like a good one
    except OSError as e:
        return {"ok": False, "message": f"Couldn't save a backup in {folder}: {e.strerror or e}."}
    for _, old in saved(cfg["folder"])[cfg["keep"]:]:
        try:
            old.unlink()
        except OSError:
            pass  # in use or read-only: tried again next time
    return {"ok": True, "message": f"Saved {target.name}."}


BEFORE_UPDATE_KEEP = 5


def _dump(path: Path) -> list[str]:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
        return list(c.iterdump())


def before_update(version: str, today: date | None = None) -> list[str]:
    """Back up every profile before an update, in the app's backups folder. Returns the new files.

    A profile that hasn't changed since its newest one is skipped. The newest 5 of each are kept, and other files are
    never touched. Raises OSError or sqlite3.Error if a backup can't be made."""
    folder = Path(default_folder())
    folder.mkdir(exist_ok=True)
    made = []
    for pid in profiles.every():
        source = Path(profiles.database(pid))
        if not source.is_file():
            continue
        prefix = "portfolio-before-" if pid == profiles.MAIN else f"portfolio-{pid}-before-"
        name = re.compile(re.escape(prefix) + r"\d+\.\d+\.\d+-\d{4}-\d{2}-\d{2}(-\d+)?\.db")

        def have() -> list[Path]:
            return sorted((p for p in folder.iterdir() if name.fullmatch(p.name)), key=lambda p: p.stat().st_mtime, reverse=True)

        try:
            if have() and _dump(have()[0]) == _dump(source):
                continue
        except sqlite3.Error:
            pass  # an old backup that can't be read doesn't count
        base = f"{prefix}{version}-{today or date.today():%Y-%m-%d}"
        target, n = folder / f"{base}.db", 1
        while target.exists():
            n += 1
            target = folder / f"{base}-{n}.db"
        part = target.with_suffix(".tmp")
        part.unlink(missing_ok=True)
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as a, closing(sqlite3.connect(part)) as b:
            a.backup(b)
            if b.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("the copy is damaged")
        os.replace(part, target)
        made.append(target.name)
        for old in [p for p in have() if p != target][BEFORE_UPDATE_KEEP - 1:]:
            try:
                old.unlink()
            except OSError:
                pass  # in use: tried again next time
    return made


def conflict_copies() -> list[tuple[str, date]]:
    """Copies of this profile's database that OneDrive (or a program like it) made beside it, with the day each was last
    changed. When two computers have the app open, it saves one's version as portfolio-<computer>.db."""
    path, out = Path(db.db_path()), []
    name = re.compile(re.escape(path.stem) + r"-(?!(?:.*-)?(?:auto|before|backup)-)[a-z][^.]*\.db", re.I)
    try:
        for p in path.parent.iterdir():
            if name.fullmatch(p.name):
                out.append((p.name, date.fromtimestamp(p.stat().st_mtime)))
    except OSError:
        return []
    return sorted(out)


def before_rebuild() -> str:
    """Back up this profile before its activity is rebuilt, and return the file's name. The newest 5 of these are kept.
    Raises OSError if it can't be saved."""
    pid, folder = profiles.current(), Path(default_folder())
    folder.mkdir(exist_ok=True)
    prefix = "portfolio-before-rebuild-" if pid == profiles.MAIN else f"portfolio-{pid}-before-rebuild-"
    target = folder / f"{prefix}{datetime.now():%Y-%m-%d-%H%M%S}.db"
    part = target.with_suffix(".tmp")
    part.write_bytes(db.backup_bytes())
    os.replace(part, target)
    name = re.compile(re.escape(prefix) + r"\d{4}-\d{2}-\d{2}-\d{6}\.db")
    for old in sorted((p for p in folder.iterdir() if name.fullmatch(p.name)), reverse=True)[BEFORE_UPDATE_KEEP:]:
        try:
            old.unlink()
        except OSError:
            pass  # in use: tried again next time
    return target.name
