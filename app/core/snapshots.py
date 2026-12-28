"""Automatic backups of the database, made when the app opens and once a day (or week) while it stays open."""
from __future__ import annotations

import os
import re
from datetime import date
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
