"""Rebuild activity from a file: make the activity list match an activity CSV, after showing what would change.

plan() compares without changing anything, and apply() makes the changes as one import, so Undo the last import takes them
back. Whatever isn't certain has a choice, set to leave alone what was typed, edited or deleted by hand. Only the accounts
in the file are compared, from each one's first day in it to the file's last day."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import pandas as pd

from . import db
from .classify import share_class
from .activity import FLOWS, REPEAT_DAYS, SIGNED, TRADES, _Arrivals, _alike, _days_apart, _entry_key, _num, _text, match_accounts, same_key, save_import

MINE, FILE, BOTH = "Keep mine", "Use the file's", "Keep both"
_FIELDS = ("day", "amount", "symbol", "note", "shares", "gain")


@dataclass
class Plan:
    same: int = 0                                      # entries that already match the file
    new: list[dict] = field(default_factory=list)      # rows only the file has
    gains: list[tuple[int, float]] = field(default_factory=list)  # (entry id, realized gain) for sells that have none
    changed: list[dict] = field(default_factory=list)  # row, mine, changes {column: the file's value}, choice (the default one)
    missing: list[dict] = field(default_factory=list)  # entries the file doesn't have, each with `similar`, a new row like it or None
    hidden: list[dict] = field(default_factory=list)   # row, saved: ones in the file that were deleted or left out here
    unknown: pd.DataFrame = field(default_factory=pd.DataFrame)   # rows naming an account you don't have
    warnings: list[str] = field(default_factory=list)


def typed(entry: dict) -> bool:
    """Whether an entry was added in the app: an imported one keeps how its file had it."""
    return not entry["file_key"]


def _as_file_had_it(entry: dict) -> bool:
    return not typed(entry) and entry["file_key"] == _entry_key(entry)


def _match_key(entry: dict) -> str:
    return same_key(_entry_key(entry))


def _clean(r: dict) -> dict:
    return {"day": r["day"], "account_id": int(r["account_id"]), "type": r["type"], "amount": float(r["amount"]), "symbol": _text(r["symbol"]),
            "note": _text(r["note"]), "ref": _text(r["ref"]), "shares": _num(r["shares"]), "gain": _num(r["gain"])}


def _take(pool: dict, key, r: dict) -> dict | None:
    """Take a saved entry with this key out of the pool: with the same id if there is one, then the same gain, then none."""
    fits = [x for x in pool.get(key, []) if not x["_used"] and not (x["ref"] and r["ref"] and x["ref"] != r["ref"])]
    if not fits:
        return None
    best = min(fits, key=lambda x: (not (r["ref"] and x["ref"] == r["ref"]), x["gain"] != r["gain"], x["gain"] is not None))
    best["_used"] = True
    return best


def _by(entries: list[dict], key) -> dict:
    out: dict = {}
    for x in entries:
        k = key(x)
        if k is not None:
            out.setdefault(k, []).append(x)
    return out


def _nearest(rows: list[dict], left: list[dict]) -> list[tuple[dict, dict]]:
    """Pair rows with entries that could be the same with the date moved, the closest dates first."""
    def group(x: dict) -> tuple:
        return x["account_id"], x["type"], share_class(x["symbol"]) if x["type"] in (*TRADES, *SIGNED) else ""

    pool = _by(left, group)
    pairs = [(_days_apart(r["day"], x["day"]), i, x["id"], r, x) for i, r in enumerate(rows)
             for x in pool.get(group(r), []) if not (x["ref"] and r["ref"]) and _alike(x, r)]
    out, done = [], set()
    for _, i, _, r, x in sorted(pairs, key=lambda p: p[:3]):
        if i not in done and not x["_used"]:
            done.add(i)
            x["_used"] = True
            out.append((r, x))
    return out


def plan(parsed: pd.DataFrame) -> Plan:
    """Compare rows from activity.parse with what's saved. Changes nothing."""
    p = Plan()
    if parsed.empty:
        return p
    known, p.unknown, p.warnings = match_accounts(parsed)
    rows = [_clean(r) for r in known.astype(object).to_dict("records")]
    if not rows:
        return p
    with db.connect() as c:
        saved = [{**dict(r), "_used": False} for r in c.execute("SELECT * FROM activity ORDER BY id")]
    shown, hidden = [x for x in saved if not x["hidden"]], [x for x in saved if x["hidden"]]
    pairs: list[tuple[dict, dict]] = []

    def pair(rows: list[dict], pool: dict, key) -> list[dict]:
        left = []
        for r in rows:
            k = key(r)
            x = _take(pool, k, r) if k is not None else None
            pairs.append((r, x)) if x else left.append(r)
        return left

    def ref(x: dict):
        return (x["account_id"], x["type"], x["ref"]) if x["ref"] else None

    left = pair(rows, _by(shown, ref), ref)                 # the broker's own id
    left = pair(left, _by(shown, _match_key), _match_key)   # the same in every way that counts
    left = pair(left, _by(shown, lambda x: x["file_key"] and same_key(x["file_key"])), _match_key)  # the same when it was imported, and edited since
    near = _nearest(left, [x for x in shown if not x["_used"]])
    paired = {id(r) for r, _ in near}
    left = [r for r in left if id(r) not in paired]
    old = _by(hidden, lambda x: x["file_key"] and same_key(x["file_key"]))
    for r, mine in sorted(pairs + near, key=lambda q: q[0]["day"], reverse=True):
        at = {"note"} if _match_key(r) == _match_key(mine) else set()  # notes can be worded differently each time
        if at and r["shares"] and r["type"] in FLOWS:
            at.add("amount")  # so can what coins were worth that day
        changes = {k: r[k] for k in _FIELDS if r[k] is not None and r[k] != mine[k] and k not in at and not (k == "symbol" and share_class(r[k]) == share_class(mine[k]))}
        if set(changes) == {"gain"} and mine["gain"] is None and r["type"] == "sell":
            p.gains.append((mine["id"], r["gain"]))
            changes = {}
        if not set(changes) - {"note"}:
            p.same += 1
            continue
        before = _take(old, _match_key(r), r) if not mine["file_key"] or same_key(mine["file_key"]) != _match_key(r) else None
        answered = before is not None and before["hidden"] == 1  # "Same one, leave it out", some time ago
        by_file = _as_file_had_it(mine) and not answered and not ("gain" in changes and mine["gain"] is not None)
        p.changed.append(dict(row=r, mine=mine, changes=changes, saved=before, choice=FILE if by_file else MINE))
    for r in sorted(left, key=lambda r: r["day"], reverse=True):
        before = _take(old, _match_key(r), r)
        if before is not None and before["hidden"] == 1:
            p.hidden.append(dict(row=r, saved=before))
        else:  # (a possible repeat that waits for an answer, with nothing left that it could repeat, is new too)
            p.new.append({**r, "saved": before})
    first, last = {}, max(r["day"] for r in rows)
    for r in rows:
        first[r["account_id"]] = min(r["day"], first.get(r["account_id"], r["day"]))
    for x in sorted((x for x in shown if not x["_used"]), key=lambda x: (x["day"], x["id"]), reverse=True):
        if x["account_id"] in first and first[x["account_id"]] <= x["day"] <= last:
            like = [r for r in p.new if (r["account_id"], r["type"], share_class(r["symbol"])) == (x["account_id"], x["type"], share_class(x["symbol"]))
                    and _days_apart(r["day"], x["day"]) <= REPEAT_DAYS]
            p.missing.append({**x, "similar": min(like, key=lambda r: (_days_apart(r["day"], x["day"]), abs(r["amount"] - x["amount"])), default=None)})
    return p


def apply(p: Plan, name: str, file: str, mtime: float, choices: list[str] | None = None, remove: set[int] = frozenset(),
          restore: set[int] = frozenset()) -> str:
    """Make the changes of a plan: `choices` for p.changed in order (default: its own), the ids in p.missing to remove, and
    the places in p.hidden to bring back. All of it or nothing. Returns what was done, in words."""
    choices = [x["choice"] for x in p.changed] if choices is None else choices
    add = [r for r in p.new if r["saved"] is None]
    count = dict(added=len(p.new) + len(restore), changed=choices.count(FILE), removed=sum(x["id"] in remove for x in p.missing))
    count["added"] += choices.count(BOTH)
    frame = pd.DataFrame(add, columns=["day", "account_id", "type", "amount", "symbol", "note", "ref", "shares", "gain"], dtype=object)
    frame.attrs["gains"] = p.gains

    arrivals = _Arrivals() if FILE in choices else None

    def more(c, batch: str) -> None:
        log: list[dict] = []

        def update(entry: dict, new: dict) -> None:
            new = {k: v for k, v in new.items() if v != entry[k]}
            if new:
                c.execute(f"UPDATE activity SET {', '.join(f'{k} = ?' for k in new)} WHERE id = ?", (*new.values(), entry["id"]))
                log.append(dict(id=entry["id"], was={k: entry[k] for k in new}, now=new))

        def keep(r: dict, before: dict | None, hidden: int) -> None:
            """Save the file's own row, shown or hidden. Hidden, it keeps the file from bringing it back."""
            if before is not None:
                update(before, {"hidden": hidden, **({k: r[k] for k in _FIELDS if r[k] is not None} if not hidden else {})})
                return
            c.execute("INSERT INTO activity(day, account_id, type, amount, symbol, note, ref, batch, file_key, hidden, shares, gain) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (r["day"], r["account_id"], r["type"], r["amount"], r["symbol"], r["note"], r["ref"], batch, _entry_key(r), hidden, r["shares"], r["gain"]))

        for r in p.new:
            if r["saved"] is not None:
                keep(r, r["saved"], 0)
        for i in restore:
            keep(p.hidden[i]["row"], p.hidden[i]["saved"], 0)
        for x, choice in zip(p.changed, choices):
            mine, key = x["mine"], _match_key(x["row"])
            if choice == FILE:
                new = {**x["changes"], "file_key": mine["file_key"] or _entry_key(mine)}  # under how it was, as in replace_repeats
                new["counts_day"] = arrivals.keep(mine, {**mine, **new})
                update(mine, new)
            if choice == BOTH:
                keep(x["row"], x["saved"], 0)
            elif (not mine["file_key"] or same_key(mine["file_key"]) != key) and _match_key(mine) != key:
                keep(x["row"], x["saved"], 1)
        for x in p.missing:
            if x["id"] not in remove:
                continue
            if typed(x):  # deleted for good, as on the Activity tab, so a file that has it later can add it
                c.execute("DELETE FROM activity WHERE id = ?", (x["id"],))
                log.append(dict(id=x["id"], row={k: v for k, v in x.items() if k not in ("_used", "similar")}))
            else:
                update(x, {"hidden": 1})
        c.execute("INSERT INTO settings(key, value) VALUES (?, ?)", (f"rebuilt:{batch}", json.dumps(log)))
        c.execute("DELETE FROM settings WHERE key LIKE 'rebuilt:%' AND key NOT IN (SELECT key FROM settings WHERE key LIKE 'rebuilt:%' ORDER BY key DESC LIMIT 3)")

    done = ", ".join(f"{n} {word}" for word, n in count.items() if n)
    msg = f"Rebuilt activity from {name}: {done or 'nothing added or changed'}."
    if p.gains:
        msg += f" Added the realized gain to {len(p.gains)} sell{'s' if len(p.gains) > 1 else ''}."
    save_import(frame, file, mtime, msg, len(p.unknown), then=more)
    return msg
